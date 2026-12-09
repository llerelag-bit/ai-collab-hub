"""Base de données SQLite du Hub (SQLModel). Fichier local : hub/data/hub.db (ignoré par git)."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import event
from sqlmodel import Field, Session, SQLModel, create_engine

DEFAULT_DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "hub.db")


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Project(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    mode: str = "mock"  # "mock" (simulation) ou "real" (vrais CLI Codex / Claude Code)
    created_at: str = Field(default_factory=utcnow)


class Debate(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    question: str
    agent_a: str  # "chatgpt" ou "claude" : parle aux tours impairs
    agent_b: str  # parle aux tours pairs
    max_turns: int
    mode: str
    status: str = "running"  # running, stopping, completed, stopped, failed
    error: Optional[str] = None
    created_at: str = Field(default_factory=utcnow)
    finished_at: Optional[str] = None


class Message(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    debate_id: Optional[int] = Field(default=None, foreign_key="debate.id", index=True)
    author: str  # "user", "chatgpt", "claude", "system"
    content: str
    turn: Optional[int] = None
    provider: Optional[str] = None
    duration_s: Optional[float] = None
    created_at: str = Field(default_factory=utcnow)


class Decision(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    message_id: Optional[int] = Field(default=None, foreign_key="message.id")
    content: str
    created_at: str = Field(default_factory=utcnow)


def make_engine(path: str = DEFAULT_DB_PATH):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn, _):  # WAL : lectures (flux en direct) pendant les écritures (débat)
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    SQLModel.metadata.create_all(engine)
    return engine


__all__ = ["Project", "Debate", "Message", "Decision", "Session", "make_engine", "utcnow"]
