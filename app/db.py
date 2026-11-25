"""Kết nối PostgreSQL (SQLAlchemy 2.x + psycopg 3).

Chạy serverless (Vercel): mỗi instance sống ngắn và có thể có rất nhiều instance cùng lúc, nên không giữ pool
riêng (NullPool) mà dựa vào pooler của Supabase (transaction mode, cổng 6543). Pooler transaction mode không
hỗ trợ prepared statement → tắt bằng prepare_threshold=None.
"""
from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.config import get_settings


def _url(url: str) -> str:
    url = url.strip()
    # Supabase đưa chuỗi "postgresql://…" → chỉ định driver psycopg 3
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


engine = create_engine(_url(get_settings().database_url), poolclass=NullPool,
                       connect_args={"prepare_threshold": None})
SessionLocal = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Iterator[Session]:
    """Dependency cho FastAPI: mỗi request một session."""
    with SessionLocal() as session:
        yield session
