import os

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Base(DeclarativeBase):
    pass


DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///email_sender.db")

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def init_db() -> None:
    """Create all tables and run schema migrations."""
    import models  # noqa: F401

    Base.metadata.create_all(bind=engine)

    # Migration: ensure github_fetch_states has email_domain and correct unique constraint (SQLite)
    if DATABASE_URL.startswith("sqlite"):
        from sqlalchemy import text
        with engine.begin() as conn:
            r = conn.execute(text(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='github_fetch_states'"
            ))
            if not r.scalar():
                return
            # Check if email_domain column exists
            info = conn.execute(text("PRAGMA table_info(github_fetch_states)"))
            cols = [row[1] for row in info]
            if "email_domain" in cols:
                return  # already migrated
            # Recreate table with new schema (new unique constraint)
            conn.execute(text("""
                CREATE TABLE github_fetch_states_new (
                    id INTEGER NOT NULL PRIMARY KEY,
                    country VARCHAR(255) NOT NULL,
                    state VARCHAR(255),
                    joined_range VARCHAR(10) NOT NULL,
                    email_domain VARCHAR(50) DEFAULT '' NOT NULL,
                    last_page INTEGER DEFAULT 0,
                    updated_at DATETIME NOT NULL DEFAULT (datetime('now')),
                    UNIQUE (country, state, joined_range, email_domain)
                )
            """))
            conn.execute(text("""
                INSERT INTO github_fetch_states_new (id, country, state, joined_range, email_domain, last_page, updated_at)
                SELECT id, country, state, joined_range, '', last_page, updated_at FROM github_fetch_states
            """))
            conn.execute(text("DROP TABLE github_fetch_states"))
            conn.execute(text("ALTER TABLE github_fetch_states_new RENAME TO github_fetch_states"))

