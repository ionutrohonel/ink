from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base


class SmtpConfig(Base):
    __tablename__ = "smtp_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(100), default="default")
    host: Mapped[str] = mapped_column(String(255))
    port: Mapped[int] = mapped_column(Integer)
    username: Mapped[str] = mapped_column(String(255))
    password: Mapped[str] = mapped_column(String(255))
    sender_email: Mapped[str] = mapped_column(String(255))
    reply_to: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    github_login: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    tags: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    last_contacted_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, nullable=True
    )
    email_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    unsubscribed: Mapped[bool] = mapped_column(Boolean, default=False)
    unsubscribed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class GithubFetchState(Base):
    __tablename__ = "github_fetch_states"
    __table_args__ = (
        UniqueConstraint(
            "country", "state", "joined_range", "email_domain",
            name="uix_fetch_state",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    country: Mapped[str] = mapped_column(String(255))
    state: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    joined_range: Mapped[str] = mapped_column(String(10))
    email_domain: Mapped[str] = mapped_column(String(50), default="")
    last_page: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class FetchSchedule(Base):
    """Background fetch job: worker keeps fetching next page; backs off on rate limit then resumes."""
    __tablename__ = "fetch_schedules"
    __table_args__ = (
        UniqueConstraint(
            "country", "state", "joined_range", "email_domain",
            name="uix_fetch_schedule",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    country: Mapped[str] = mapped_column(String(255))
    state: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    joined_range: Mapped[str] = mapped_column(String(10))
    email_domain: Mapped[str] = mapped_column(String(50), default="")
    per_page: Mapped[int] = mapped_column(Integer, default=30)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )


class AutoEmailConfig(Base):
    """Configuration for background auto email sender."""

    __tablename__ = "auto_email_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    topic: Mapped[str] = mapped_column(String(2000))
    daily_limit: Mapped[int] = mapped_column(Integer, default=25)
    interval_minutes: Mapped[int] = mapped_column(Integer, default=15)
    sent_today: Mapped[int] = mapped_column(Integer, default=0)
    last_reset_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_smtp_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class EmailLog(Base):
    """Store subject/body and status for each email we try to send."""

    __tablename__ = "email_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    smtp_config_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    to_email: Mapped[str] = mapped_column(String(255))
    subject: Mapped[str] = mapped_column(String(500))
    body: Mapped[str] = mapped_column(String(4000))
    success: Mapped[bool] = mapped_column(Boolean, default=True)
    sent_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )


