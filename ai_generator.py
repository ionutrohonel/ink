"""
AI content generator for unique email content using Groq API.

This module now relies solely on Groq chat completions and no longer uses
local transformer models.
"""

import os
from typing import Optional

import requests


def _clean_placeholders(text: str) -> str:
    """
    Remove common template placeholders that models sometimes echo, e.g. [Your Name].
    Keeps normal square-bracket use rare in this context.
    """
    import re

    # Drop standalone bracketed tokens like [Your Name], [Recipient], [Company], etc.
    cleaned = re.sub(r"\[[^\]\n]{1,40}\]", "", text)
    # Collapse multiple spaces/newlines that may result from removals
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _generate_with_groq(prompt: str) -> str:
    """
    Call Groq chat completions API with a single user message and return the text.
    """
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not set")

    # Default to a fast general-purpose model; can be overridden via env.
    model = os.getenv("GROQ_MODEL", "llama-3.1-8b-instant")

    resp = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 500,
            "temperature": 0.95,
        },
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    choice = data.get("choices", [{}])[0]
    message = choice.get("message", {})
    content = message.get("content") or ""
    return content.strip()


def _parse_body(generated: str, name: str) -> str:
    """Extract body from model output. Model returns body only, no labels."""
    body_fallback = f"Dear {name},\n\nI hope this message finds you well."
    lines = [ln.strip() for ln in generated.split("\n") if ln.strip()]
    lines = [
        l
        for l in lines
        if not l.upper().startswith(("WRITE", "FORMAT", "TOPIC", "RECIPIENT", "BODY:"))
    ]
    if lines:
        rest = "\n\n".join(lines).strip()
        rest = _clean_placeholders(rest)
        if len(rest) > 15:
            return rest[:2500]  # allow full email (was 600, caused cut-off)
    return _clean_placeholders(body_fallback)


def generate_email_content(
    topic: str,
    recipient_name: Optional[str] = None,
    subject: Optional[str] = None,
) -> tuple[str, str]:
    """
    Generate unique body from topic template. Subject comes from .env.
    Returns (subject, body).
    """
    name = recipient_name or "there"
    subj = (subject or os.getenv("EMAIL_SUBJECT") or "Message").strip()[:80]

    user_content = f"""You are writing a professional, polite outreach email.

Email goal / theme (description, NOT a literal template to copy):
\"\"\"{topic}\"\"\"

Recipient name: {name}

Requirements:
- Write a unique email body in 2–4 short paragraphs.
- Be professional, clear, and friendly.
- Start with a greeting that uses the recipient's actual name (for example: "Hi {name}," or "Dear {name},").
- Do NOT include any placeholder tokens such as [Recipient], [Your Name], [Company], or similar.
- Do NOT copy the wording from the description verbatim; use it only as guidance for meaning and tone.

Output format:
- Reply with ONLY the email body text.
- No subject line, no labels, no explanations.
- Start directly with the greeting."""
    generated = _generate_with_groq(user_content)
    body = _parse_body(generated, name)

    # Ensure a proper closing with the template author's name on the last line.
    author_name = (os.getenv("TEMPLATE_AUTHOR_NAME") or "Fabrizio Rosario Morone").strip()
    if author_name:
        lines = [ln.rstrip() for ln in body.split("\n")]
        # Find last non-empty line (if any)
        last_non_empty_idx = None
        for i in range(len(lines) - 1, -1, -1):
            if lines[i].strip():
                last_non_empty_idx = i
                break
        last_line = lines[last_non_empty_idx] if last_non_empty_idx is not None else ""
        # Only append closing if the name is not already present on the last line
        if author_name not in last_line:
            if lines and lines[-1].strip():
                lines.append("")  # blank line before closing
            lines.append("Best regards,")
            lines.append(author_name)
        body = "\n".join(lines).rstrip()

    return subj, body


def generate_batch(
    topic: str,
    recipients: list[dict],
) -> list[tuple[str, str]]:
    """Generate unique content for multiple recipients."""
    return [generate_email_content(topic, r.get("name")) for r in recipients]
