#!/usr/bin/env python3
"""
Web UI for the email sender.
"""

import asyncio
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from types import SimpleNamespace
from datetime import date, datetime, timedelta

import requests
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request

from ai_generator import generate_email_content
from database import SessionLocal, init_db
from email_sender import send_batch
from models import (
    AutoEmailConfig,
    EmailLog,
    FetchSchedule,
    GithubFetchState,
    SmtpConfig,
    User,
)

load_dotenv()

app = Flask(__name__)

SMTP_HOST = os.getenv("SMTP_HOST", "email-smtp.us-east-1.amazonaws.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USERNAME", "")
SMTP_PASS = os.getenv("SMTP_PASSWORD", "")
SENDER = os.getenv("SENDER_EMAIL", "")
REPLY_TO = os.getenv("REPLY_TO", "")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
APP_BASE_URL = os.getenv("APP_BASE_URL", "http://localhost:5000")

# Only store GitHub users whose public email is from these domains (and .edu)
# For API-side filter: GitHub in:email qualifier (single domain per search)
EMAIL_DOMAIN_API_QUERY: dict[str, str] = {
    "gmail": "gmail.com",
    "yahoo": "yahoo.com",
    "outlook": "outlook.com",
    "hotmail": "hotmail.com",
    "icloud": "icloud.com",
    # "all" and "edu" → no in:email (filter in app only)
}
ALLOWED_EMAIL_DOMAINS = frozenset({
    "gmail.com", "googlemail.com",
    "outlook.com", "hotmail.com", "live.com", "live.co.uk", "hotmail.co.uk", "msn.com",
    "yahoo.com", "yahoo.co.uk", "yahoo.co.jp", "yahoo.fr", "yahoo.de", "yahoo.com.tw",
    "icloud.com", "me.com", "mac.com",
})


def _is_allowed_email(email: str) -> bool:
    """True if email is from Gmail, Outlook, Hotmail, Yahoo, iCloud, or .edu."""
    if not email or "@" not in email:
        return False
    domain = email.strip().lower().split("@")[-1]
    if domain in ALLOWED_EMAIL_DOMAINS:
        return True
    if domain.endswith(".edu"):
        return True
    return False


def _rate_limit_retry_seconds(resp: requests.Response) -> int:
    """Parse GitHub rate limit: Retry-After (seconds) or X-RateLimit-Reset (Unix). Default 1 hour."""
    retry = resp.headers.get("Retry-After")
    if retry and retry.isdigit():
        return max(60, int(retry))
    reset = resp.headers.get("X-RateLimit-Reset")
    if reset and reset.isdigit():
        wait = int(reset) - int(time.time())
        return max(60, min(wait, 3600))  # cap at 1 hour
    return 3600


def _is_probably_business(name: str | None, login: str | None, email: str | None) -> bool:
    """
    Heuristic filter: try to skip obvious companies/brands.
    This is not perfect but removes most 'Inc', 'LLC', 'Studio', etc.
    """
    text_parts: list[str] = []
    for v in (name, login, email):
        if v:
            text_parts.append(v.lower())
    blob = " ".join(text_parts)
    if not blob:
        return False

    business_keywords = [
        # Generic company forms
        " inc", " llc", "l.l.c", " ltd", " co.", "company", "corp", "corporation",
        " gmbh", " srl", " oy ", " pty ", " plc", " sp. z o.o", " bv ", " nv ",
        # Agencies / studios / consultancies
        "studio", "studios", "agency", "agencies", "creative", "digital", "interactive",
        "consulting", "consultants", "consultancy", "partners", "associates",
        # Restaurants / hospitality / retail
        "restaurant", "restaurants", "cafe", "coffee", "bistro", "bakery",
        "bar ", "hotel", "hostel", "resort", "catering", "pizzeria",
        "shop", "store", "market", "boutique",
        # Tech / SaaS / services
        "solutions", "technologies", "technology", " tech ", "labs", "systems",
        "software", "services", "cloud", "devops", "security", "analytics",
        # Misc business-y words
        "enterprise", "enterprises", "holdings", "ventures", "capital",
        "corporate", "global", "worldwide", "media", "production",
    ]
    for kw in business_keywords:
        if kw in blob:
            return True

    # Email local-part patterns like support@, sales@, info@, contact@ strongly suggest org mailbox
    if email and "@" in email:
        local = email.split("@", 1)[0].lower()
        org_locals = [
            "support", "sales", "info", "hello", "contact", "admin", "office",
            "jobs", "careers", "hr", "team", "marketing", "billing",
        ]
        if any(local.startswith(p) or local == p for p in org_locals):
            return True

    # If the "name" looks like a URL or has no space at all, keep it (could be a handle)
    # We only aggressively drop when we see clear business words above.
    return False


def parse_recipients(text: str) -> list[dict]:
    """Parse 'email, Name' or 'email' lines into list of dicts."""
    recipients = []
    for line in text.strip().splitlines():
        line = line.strip()
        if not line:
            continue
        if "," in line:
            parts = line.split(",", 1)
            email = parts[0].strip()
            name = parts[1].strip() or None
        else:
            email = line.strip()
            name = None
        if email and "@" in email:
            recipients.append({"email": email, "name": name})
    return recipients


def fetch_and_store_github_users(
    country: str,
    state: str | None,
    joined_range: str,
    per_page: int = 50,
    email_domain: str = "",
) -> dict:
    """Fetch ONE page of GitHub users and upsert into DB.

    Page index is managed per (country, state, joined_range, email_domain) in the DB.
    When email_domain is gmail/yahoo/outlook/hotmail/icloud, the API query uses
    in:email so GitHub returns only users whose public email contains that domain.
    """
    headers: dict[str, str] = {"Accept": "application/vnd.github+json"}
    if GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"

    now = datetime.utcnow()
    ranges_days: dict[str, int] = {
        "1m": 30,
        "6m": 180,
        "1y": 365,
        "3y": 365 * 3,
        "5y": 365 * 5,
        "8y": 365 * 8,
    }
    days = ranges_days.get(joined_range, 365)
    since = now - timedelta(days=days)
    created_q = since.strftime("%Y-%m-%d")

    location_parts: list[str] = []
    if state:
        location_parts.append(state)
    if country:
        location_parts.append(country)
    location = ", ".join(location_parts)

    q_parts: list[str] = []
    if location:
        q_parts.append(f'location:"{location}"')
    q_parts.append(f"created:>={created_q}")
    # API-side filter: restrict to users whose public email contains this domain
    domain_key = (email_domain or "").strip().lower()
    if domain_key and domain_key in EMAIL_DOMAIN_API_QUERY:
        q_parts.append(f'{EMAIL_DOMAIN_API_QUERY[domain_key]} in:email')
    q = " ".join(q_parts)

    db = SessionLocal()
    inserted = 0  # new rows
    updated = 0   # existing rows
    touched = 0
    page_used = 1
    try:
        # Look up or create fetch state for this filter combination (including email_domain)
        domain_state = domain_key if domain_key else ""
        fetch_state = (
            db.query(GithubFetchState)
            .filter(
                GithubFetchState.country == country,
                GithubFetchState.state.is_(state),
                GithubFetchState.joined_range == joined_range,
                GithubFetchState.email_domain == domain_state,
            )
            .first()
        )
        if fetch_state is None:
            fetch_state = GithubFetchState(
                country=country,
                state=state,
                joined_range=joined_range,
                email_domain=domain_state,
                last_page=0,
            )
            db.add(fetch_state)
            db.flush()

        page_used = (fetch_state.last_page or 0) + 1

        resp = requests.get(
            "https://api.github.com/search/users",
            params={"q": q, "per_page": per_page, "page": page_used},
            headers=headers,
            timeout=20,
        )
        if resp.status_code in (403, 429):
            return {
                "ok": False,
                "rate_limited": True,
                "retry_after_seconds": _rate_limit_retry_seconds(resp),
                "error": f"GitHub rate limit: {resp.status_code}",
            }
        if resp.status_code != 200:
            return {
                "ok": False,
                "error": f"GitHub search failed: {resp.status_code} {resp.text}",
            }
        data = resp.json()
        items = data.get("items", [])

        for item in items:
            login = item.get("login")
            if not login:
                continue

            u_resp = requests.get(
                f"https://api.github.com/users/{login}",
                headers=headers,
                timeout=20,
            )
            if u_resp.status_code in (403, 429):
                db.rollback()
                return {
                    "ok": False,
                    "rate_limited": True,
                    "retry_after_seconds": _rate_limit_retry_seconds(u_resp),
                    "error": "GitHub rate limit (user detail)",
                }
            if u_resp.status_code != 200:
                continue
            u = u_resp.json()
            name = u.get("name") or None
            email = (u.get("email") or "").strip()
            loc = u.get("location") or ""

            # Only store users with allowed email domains (Gmail, Outlook, Hotmail, Yahoo, iCloud, .edu)
            if not email or not _is_allowed_email(email):
                continue

            # Skip obvious businesses / brands (Inc, LLC, Studio, Restaurant, Agency, etc.)
            if _is_probably_business(name, login, email):
                continue

            existing = db.query(User).filter_by(github_login=login).first()
            if existing:
                if name:
                    existing.name = name
                existing.email = email
                if loc:
                    existing.tags = loc
                updated += 1
            else:
                db.add(
                    User(
                        github_login=login,
                        name=name,
                        email=email,
                        tags=loc,
                    )
                )
                inserted += 1

            touched += 1

        # Advance page when we got results (so we don't get stuck if this page had no allowed emails)
        if items:
            fetch_state.last_page = page_used

        db.commit()
    finally:
        db.close()

    return {
        "ok": True,
        "inserted": inserted,
        "updated": updated,
        "touched": touched,
        "country": country,
        "state": state,
        "joined_range": joined_range,
        "page": page_used,
        "per_page": per_page,
    }


def _run_background_fetcher() -> None:
    """Loop: fetch next page for each active schedule; on rate limit sleep then resume."""
    delay_between_fetches = int(os.getenv("FETCH_DELAY_SECONDS", "3"))
    while True:
        try:
            db = SessionLocal()
            try:
                jobs = (
                    db.query(FetchSchedule)
                    .filter(FetchSchedule.is_active.is_(True))
                    .all()
                )
            finally:
                db.close()
            if not jobs:
                time.sleep(30)
                continue
            for job in jobs:
                result = fetch_and_store_github_users(
                    country=job.country,
                    state=job.state,
                    joined_range=job.joined_range,
                    per_page=job.per_page,
                    email_domain=job.email_domain or "",
                )
                if result.get("rate_limited"):
                    wait = result.get("retry_after_seconds", 3600)
                    print(f"[Background] Rate limited; sleeping {wait}s then resuming.")
                    time.sleep(wait)
                    continue
                if result.get("ok"):
                    print(
                        f"[Background] {job.country}/{job.joined_range} page {result.get('page')}: "
                        f"inserted {result.get('inserted')}, updated {result.get('updated')}"
                    )
                time.sleep(delay_between_fetches)
        except Exception as e:
            print(f"[Background] Error: {e}")
            time.sleep(60)


def _run_background_email_sender() -> None:
    """Background worker: slowly send emails to real users to avoid spam."""
    while True:
        try:
            interval_minutes = 15  # default in case of early errors
            db = SessionLocal()
            try:
                cfg = (
                    db.query(AutoEmailConfig)
                    .filter(AutoEmailConfig.is_active.is_(True))
                    .first()
                )
                if not cfg:
                    time.sleep(60)
                    continue

                today = date.today()
                if not cfg.last_reset_date or cfg.last_reset_date.date() != today:
                    cfg.last_reset_date = datetime.utcnow()
                    cfg.sent_today = 0
                    db.commit()

                if cfg.sent_today >= cfg.daily_limit:
                    # Done for today, check again in 30 minutes
                    time.sleep(1800)
                    continue

                # Next user to email
                user = (
                    db.query(User)
                    .filter(
                        User.email_sent.is_(False),
                        User.unsubscribed.is_(False),
                    )
                    .order_by(User.created_at.asc())
                    .first()
                )
                if not user:
                    time.sleep(300)
                    continue

                # Safety: if this email address has already received a successful email,
                # mark this user as emailed and skip to avoid duplicate sends to same inbox.
                # Exception: allow a specific test email (from .env) to receive multiple emails.
                test_email = (os.getenv("TEST_MULTISEND_EMAIL") or "").strip().lower()
                if user.email:
                    user_email_norm = user.email.strip().lower()
                    if not test_email or user_email_norm != test_email:
                        prior_success = (
                            db.query(EmailLog)
                            .filter(
                                EmailLog.to_email == user.email,
                                EmailLog.success.is_(True),
                            )
                            .first()
                        )
                        if prior_success:
                            user.email_sent = True
                            user.sent_at = datetime.utcnow()
                            user.last_contacted_at = datetime.utcnow()
                            db.commit()
                            continue

                # Rotate SMTP configs to reduce spam flags
                smtp_rows = (
                    db.query(SmtpConfig)
                    .filter(SmtpConfig.is_active.is_(True))
                    .order_by(SmtpConfig.id.asc())
                    .all()
                )
                if not smtp_rows:
                    time.sleep(300)
                    continue

                idx = 0
                if cfg.last_smtp_id:
                    for i, row in enumerate(smtp_rows):
                        if row.id == cfg.last_smtp_id:
                            idx = (i + 1) % len(smtp_rows)
                            break
                smtp_cfg = smtp_rows[idx]

                subject, body = generate_email_content(cfg.topic, user.name)

                success_count, fail_count, results = asyncio.run(
                    send_batch(
                        [(user.email, subject, body)],
                        sender=smtp_cfg.sender_email,
                        host=smtp_cfg.host,
                        port=smtp_cfg.port,
                        username=smtp_cfg.username,
                        password=smtp_cfg.password,
                        reply_to=smtp_cfg.reply_to,
                        concurrency=1,
                    )
                )

                ok = bool(results and results[0])
                now = datetime.utcnow()

                if ok:
                    print(f"[AutoEmail] Sent to {user.email} (user_id={user.id})")
                else:
                    print(f"[AutoEmail] Failed to send to {user.email} (user_id={user.id})")

                # Log attempt
                db.add(
                    EmailLog(
                        user_id=user.id,
                        smtp_config_id=smtp_cfg.id,
                        to_email=user.email,
                        subject=subject,
                        body=body[:4000],
                        success=ok,
                        sent_at=now,
                    )
                )

                if ok:
                    user.email_sent = True
                    user.sent_at = now
                    user.last_contacted_at = now
                    cfg.sent_today += 1
                    cfg.last_smtp_id = smtp_cfg.id
                db.commit()

                # Compute next interval while cfg is still bound to the session.
                if cfg:
                    interval_minutes = max(5, cfg.interval_minutes)
            finally:
                db.close()

            time.sleep(interval_minutes * 60)
        except Exception as e:
            print(f"[AutoEmail] Error: {e}")
            time.sleep(60)


def get_smtp_config() -> SmtpConfig | SimpleNamespace | None:
    """Read SMTP config from DB, fall back to .env if none."""
    db = SessionLocal()
    try:
        cfg = (
            db.query(SmtpConfig)
            .filter(SmtpConfig.is_active.is_(True))
            .order_by(SmtpConfig.id.desc())
            .first()
        )
    finally:
        db.close()

    if cfg:
        return cfg

    if not all([SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS, SENDER]):
        return None

    env_cfg = SimpleNamespace(
        host=SMTP_HOST,
        port=SMTP_PORT,
        username=SMTP_USER,
        password=SMTP_PASS,
        sender_email=SENDER,
        reply_to=REPLY_TO or None,
        id=None,
    )
    return env_cfg


def run_send(topic: str, recipients: list[dict]) -> dict:
    """Generate content and send emails. Returns result dict.

    - Skips users who unsubscribed in DB.
    - Marks matching users as email_sent=1 with sent_at timestamp.
    - Appends an unsubscribe link for known users.
    """
    smtp_cfg = get_smtp_config()
    if smtp_cfg is None:
        return {"ok": False, "error": "Missing SMTP config. Add one in DB or .env."}

    if not recipients:
        return {"ok": False, "error": "No valid recipients"}

    emails = [r.get("email") for r in recipients if r.get("email")]
    db = SessionLocal()
    try:
        users = db.query(User).filter(User.email.in_(emails)).all()
        email_to_user = {u.email: u for u in users if u.email}
    finally:
        db.close()

    filtered_recipients: list[dict] = []
    skipped_unsub: list[str] = []
    for r in recipients:
        email = r.get("email")
        if not email:
            continue
        u = email_to_user.get(email)
        if u and getattr(u, "unsubscribed", False):
            skipped_unsub.append(email)
            continue
        filtered_recipients.append(r)

    if not filtered_recipients:
        return {"ok": False, "error": "All recipients are unsubscribed or invalid."}

    start = time.perf_counter()

    # 1. Generate content
    contents: list[tuple[str, str, str]] = [None] * len(filtered_recipients)  # type: ignore[assignment]
    with ThreadPoolExecutor(max_workers=4) as ex:
        futures = {
            ex.submit(generate_email_content, topic, r.get("name")): (i, r["email"])
            for i, r in enumerate(filtered_recipients)
        }
        for f in as_completed(futures):
            i, email = futures[f]
            subj, body = f.result()

            u = email_to_user.get(email)
            if u:
                unsub_url = f"{APP_BASE_URL}/unsubscribe/{u.id}"
                body = f"{body}\n\nIf you prefer not to receive further emails, you can unsubscribe here:\n{unsub_url}"

            contents[i] = (email, subj, body)

    # 2. Send
    success, fail, results = asyncio.run(
        send_batch(
            contents,
            sender=smtp_cfg.sender_email,
            host=smtp_cfg.host,
            port=smtp_cfg.port,
            username=smtp_cfg.username,
            password=smtp_cfg.password,
            reply_to=getattr(smtp_cfg, "reply_to", None),
            concurrency=5,
        )
    )

    # 3. Mark users as emailed and log
    now = datetime.utcnow()
    db = SessionLocal()
    try:
        for (to_email, subj, body), ok in zip(contents, results):
            # Update user flags when we know the email succeeded
            u = db.query(User).filter_by(email=to_email).first()
            if u and not getattr(u, "unsubscribed", False) and ok:
                u.email_sent = True
                u.sent_at = now
                u.last_contacted_at = now

            db.add(
                EmailLog(
                    user_id=u.id if u else None,
                    smtp_config_id=getattr(smtp_cfg, "id", None),
                    to_email=to_email,
                    subject=subj,
                    body=body[:4000],
                    success=bool(ok),
                    sent_at=now,
                )
            )

        db.commit()
    finally:
        db.close()

    elapsed = time.perf_counter() - start
    return {
        "ok": True,
        "success": success,
        "fail": fail,
        "elapsed": round(elapsed, 1),
        "skipped_unsubscribed": skipped_unsub,
        "emails": [{"to": c[0], "subject": c[1]} for c in contents],
    }


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/send", methods=["POST"])
def send():
    data = request.get_json() or {}
    topic = (data.get("topic") or "").strip()
    recipients_text = data.get("recipients", "")

    if not topic:
        return jsonify({"ok": False, "error": "Topic is required"})

    recipients = parse_recipients(recipients_text)
    result = run_send(topic, recipients)
    return jsonify(result)


@app.route("/unsubscribe/<int:user_id>")
def unsubscribe(user_id: int):
    db = SessionLocal()
    try:
        u = db.query(User).filter_by(id=user_id).first()
        if not u:
            return (
                "<h2>Unsubscribe</h2><p>User not found.</p>",
                404,
                {"Content-Type": "text/html"},
            )
        u.unsubscribed = True
        u.unsubscribed_at = datetime.utcnow()
        db.commit()
    finally:
        db.close()

    return (
        "<h2>Unsubscribe</h2><p>You have been unsubscribed and will not receive further emails.</p>",
        200,
        {"Content-Type": "text/html"},
    )


@app.route("/github/fetch-users", methods=["POST"])
def github_fetch_users():
    data = request.get_json() or {}
    country = (data.get("country") or "").strip()
    state = (data.get("state") or "").strip() or None
    joined = (data.get("joined") or "1y").strip()
    per_page = int(data.get("limit") or 50)
    per_page = max(1, min(per_page, 100))  # GitHub max per_page is 100

    if not country:
        return jsonify({"ok": False, "error": "Country is required"})

    email_domain = (data.get("email_domain") or "").strip().lower()
    result = fetch_and_store_github_users(
        country, state, joined, per_page, email_domain=email_domain
    )
    return jsonify(result)


@app.route("/github/schedule", methods=["GET"])
def github_schedule_list():
    """List active background fetch schedules."""
    db = SessionLocal()
    try:
        jobs = db.query(FetchSchedule).filter(FetchSchedule.is_active.is_(True)).all()
        return jsonify({
            "ok": True,
            "schedules": [
                {
                    "id": j.id,
                    "country": j.country,
                    "state": j.state,
                    "joined_range": j.joined_range,
                    "email_domain": j.email_domain or "",
                    "per_page": j.per_page,
                }
                for j in jobs
            ],
        })
    finally:
        db.close()


@app.route("/github/schedule", methods=["POST"])
def github_schedule_add():
    """Add a fetch job to the background worker (or activate existing)."""
    data = request.get_json() or {}
    country = (data.get("country") or "").strip()
    state = (data.get("state") or "").strip() or None
    joined = (data.get("joined") or "1y").strip()
    email_domain = (data.get("email_domain") or "").strip().lower()
    per_page = max(1, min(int(data.get("limit") or 30), 100))

    if not country:
        return jsonify({"ok": False, "error": "Country is required"})

    db = SessionLocal()
    try:
        existing = (
            db.query(FetchSchedule)
            .filter(
                FetchSchedule.country == country,
                FetchSchedule.state.is_(state),
                FetchSchedule.joined_range == joined,
                FetchSchedule.email_domain == (email_domain or ""),
            )
            .first()
        )
        if existing:
            existing.is_active = True
            existing.per_page = per_page
            db.commit()
            return jsonify({"ok": True, "id": existing.id, "message": "Schedule reactivated."})
        job = FetchSchedule(
            country=country,
            state=state,
            joined_range=joined,
            email_domain=email_domain or "",
            per_page=per_page,
            is_active=True,
        )
        db.add(job)
        db.commit()
        return jsonify({"ok": True, "id": job.id, "message": "Added to background fetch."})
    finally:
        db.close()


@app.route("/github/schedule/<int:job_id>", methods=["DELETE"])
def github_schedule_remove(job_id: int):
    """Deactivate a background fetch schedule."""
    db = SessionLocal()
    try:
        job = db.query(FetchSchedule).filter(FetchSchedule.id == job_id).first()
        if not job:
            return jsonify({"ok": False, "error": "Schedule not found"}), 404
        job.is_active = False
        db.commit()
        return jsonify({"ok": True, "message": "Schedule removed."})
    finally:
        db.close()


@app.route("/email/auto-config", methods=["GET"])
def get_auto_email_config():
    db = SessionLocal()
    try:
        cfg = db.query(AutoEmailConfig).first()
        if not cfg:
            return jsonify({"ok": True, "config": None})
        return jsonify(
            {
                "ok": True,
                "config": {
                    "topic": cfg.topic,
                    "daily_limit": cfg.daily_limit,
                    "interval_minutes": cfg.interval_minutes,
                    "is_active": cfg.is_active,
                    "sent_today": cfg.sent_today,
                },
            }
        )
    finally:
        db.close()


@app.route("/email/auto-config", methods=["POST"])
def save_auto_email_config():
    data = request.get_json() or {}
    topic = (data.get("topic") or "").strip()
    daily_limit = int(data.get("daily_limit") or 25)
    interval_minutes = int(data.get("interval_minutes") or 15)

    if not topic:
        return jsonify({"ok": False, "error": "Template/theme is required"})

    db = SessionLocal()
    try:
        cfg = db.query(AutoEmailConfig).first()
        if not cfg:
            cfg = AutoEmailConfig(topic=topic)
            db.add(cfg)
        cfg.topic = topic
        cfg.daily_limit = max(1, min(daily_limit, 100))
        cfg.interval_minutes = max(5, interval_minutes)
        cfg.is_active = True
        db.commit()
        return jsonify({"ok": True})
    finally:
        db.close()


@app.route("/email/auto-config/toggle", methods=["POST"])
def toggle_auto_email_config():
    """Pause or resume the background email sender without changing other settings."""
    data = request.get_json() or {}
    is_active = data.get("is_active")
    if is_active is None:
        return jsonify({"ok": False, "error": "is_active is required"}), 400

    db = SessionLocal()
    try:
        cfg = db.query(AutoEmailConfig).first()
        if not cfg:
            return jsonify({"ok": False, "error": 'No auto email config exists yet.'}), 400
        cfg.is_active = bool(is_active)
        db.commit()
        return jsonify({"ok": True, "is_active": cfg.is_active})
    finally:
        db.close()


if __name__ == "__main__":
    init_db()
    threading.Thread(target=_run_background_fetcher, daemon=True).start()
    threading.Thread(target=_run_background_email_sender, daemon=True).start()
    app.run(host="0.0.0.0", port=5000, debug=True)
