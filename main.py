#!/usr/bin/env python3
"""
Fast email sender with AI-generated unique content.
Uses AWS SES SMTP + open-source AI (Ollama or Hugging Face) to avoid spam.
"""

import asyncio
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from types import SimpleNamespace

from dotenv import load_dotenv

from ai_generator import generate_email_content
from database import SessionLocal, init_db
from email_sender import send_batch
from models import SmtpConfig

load_dotenv()

# Config from env (fallback if DB is empty)
SMTP_HOST = os.getenv("SMTP_HOST", "email-smtp.us-east-1.amazonaws.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USERNAME", "")
SMTP_PASS = os.getenv("SMTP_PASSWORD", "")
SENDER = os.getenv("SENDER_EMAIL", "")
REPLY_TO = os.getenv("REPLY_TO", "")


def get_smtp_config() -> SmtpConfig | SimpleNamespace | None:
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


def main():
    # --- EDIT THESE ---
    topic = "Q1 project progress update"
    recipients = [
        {"email": "michael.jinee@gmail.com", "name": "Michael"},
    ]
    # ---

    smtp_cfg = get_smtp_config()
    if smtp_cfg is None:
        print("Missing SMTP config. Add one in DB or .env.")
        return

    start = time.perf_counter()

    # 1. Generate unique content in parallel (AI is often the bottleneck)
    print("Generating unique content...")
    contents = [None] * len(recipients)  # preserve order
    with ThreadPoolExecutor(max_workers=4) as ex:
        futures = {
            ex.submit(generate_email_content, topic, r.get("name")): (i, r["email"])
            for i, r in enumerate(recipients)
        }
        for f in as_completed(futures):
            i, email = futures[f]
            subj, body = f.result()
            contents[i] = (email, subj, body)
            print(f"  -> {email}: {subj[:50]}...")

    # 2. Send all emails concurrently
    print("\nSending emails...")
    success, fail = asyncio.run(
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

    elapsed = time.perf_counter() - start
    print(f"\nDone in {elapsed:.1f}s. Success: {success}, Failed: {fail}")


if __name__ == "__main__":
    init_db()
    main()
