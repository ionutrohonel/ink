"""
Fast async email sender using AWS SES SMTP.
"""

import asyncio
import os
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import aiosmtplib


async def send_email(
    to: str,
    subject: str,
    body: str,
    *,
    sender: str,
    host: str,
    port: int,
    username: str,
    password: str,
    reply_to: str | None = None,
) -> bool:
    """Send a single email via AWS SES SMTP."""
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = to
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.attach(MIMEText(body, "plain", "utf-8"))

    try:
        await aiosmtplib.send(
            msg,
            hostname=host,
            port=port,
            username=username,
            password=password,
            start_tls=True,
        )
        return True
    except Exception as e:
        print(f"[ERROR] Failed to send to {to}: {e}")
        return False


async def send_batch(
    emails: list[tuple[str, str, str]],
    *,
    sender: str,
    host: str,
    port: int,
    username: str,
    password: str,
    reply_to: str | None = None,
    concurrency: int = 5,
) -> tuple[int, int, list[bool]]:
    """
    Send multiple emails concurrently.
    emails: list of (to_address, subject, body)
    Returns (success_count, fail_count, per_email_results).
    """
    sem = asyncio.Semaphore(concurrency)

    async def send_one(to: str, subj: str, body: str) -> bool:
        async with sem:
            return await send_email(
                to, subj, body,
                sender=sender, host=host, port=port,
                username=username, password=password,
                reply_to=reply_to,
            )

    results = await asyncio.gather(*[
        send_one(to, subj, body)
        for to, subj, body in emails
    ])
    success = sum(1 for r in results if r)
    fail = len(results) - success
    return success, fail, results
