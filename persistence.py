"""Direct persistence into the cyberkitty119 note database."""

import logging
import os
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import create_engine, Column, Integer, String, DateTime, Text, Float, JSON
from sqlalchemy.orm import sessionmaker, declarative_base

logger = logging.getLogger(__name__)

Base = declarative_base()


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    telegram_id = Column(Integer, nullable=False, unique=True)
    username = Column(String, nullable=True)
    first_name = Column(String, nullable=True)
    last_name = Column(String, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class Note(Base):
    __tablename__ = "notes"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, nullable=False)
    ts = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    source = Column(String, default="notes_agent_bot")
    text = Column(Text, nullable=True)
    summary = Column(Text, nullable=True)
    type_hint = Column(String, nullable=True)
    type_confidence = Column(Float, default=0.0)
    raw_link = Column(String, nullable=True)
    draft_title = Column(String, nullable=True)
    draft_md = Column(Text, nullable=True)
    tags = Column(JSON, default=list)
    links = Column(JSON, default=dict)
    meta = Column(JSON, default=dict)
    drive_file_id = Column(String, nullable=True)
    status = Column(String, default="ingested")


def _db_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if url:
        return url.replace("postgresql+psycopg://", "postgresql+psycopg2://")
    user = os.environ.get("POSTGRES_USER", "transkribator")
    password = os.environ.get("POSTGRES_PASSWORD", "transkribator")
    db = os.environ.get("POSTGRES_DB", "transkribator")
    host = os.environ.get("POSTGRES_HOST", "bot-v2-postgres")
    port = os.environ.get("POSTGRES_PORT", "5432")
    return f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{db}"


_engine = None
_Session = None


def _get_session():
    global _engine, _Session
    if _engine is None:
        _engine = create_engine(_db_url(), future=True)
        Base.metadata.reflect(bind=_engine)
        _Session = sessionmaker(bind=_engine, future=True)
    return _Session()


def create_note(
    telegram_id: int,
    text: str,
    source: str = "notes_agent_bot",
    summary: Optional[str] = None,
    tags: Optional[list] = None,
    links: Optional[dict] = None,
    meta: Optional[dict] = None,
    username: Optional[str] = None,
    first_name: Optional[str] = None,
    last_name: Optional[str] = None,
) -> Note:
    session = _get_session()
    try:
        user = session.query(User).filter(User.telegram_id == telegram_id).first()
        if user is None:
            user = User(
                telegram_id=telegram_id,
                username=username,
                first_name=first_name,
                last_name=last_name,
            )
            session.add(user)
            session.commit()
            session.refresh(user)

        note = Note(
            user_id=user.id,
            source=source,
            text=text,
            summary=summary,
            tags=tags or [],
            links=links or {},
            meta=meta or {},
            status="ingested",
        )
        session.add(note)
        session.commit()
        session.refresh(note)
        logger.info(
            "Created note id=%s for telegram_id=%s user_id=%s",
            note.id,
            telegram_id,
            user.id,
        )
        return note
    finally:
        session.close()
