from collections.abc import Generator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class Base(DeclarativeBase):
    pass


def _make_engine():
    settings = get_settings()
    url = settings.database_url
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    pool_kwargs = {} if url.startswith("sqlite") else {"pool_size": 4, "max_overflow": 2, "pool_pre_ping": True}
    return create_engine(url, future=True, connect_args=connect_args, **pool_kwargs)


engine = _make_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def set_workspace_rls(db: Session, workspace_id: UUID | str) -> None:
    """Apply transaction-local PostgreSQL RLS workspace context. No-op on SQLite unit tests."""
    if db.bind and db.bind.dialect.name == "postgresql":
        db.execute(
            text("SELECT set_config('app.workspace_id', :ws_id, true)"),
            {"ws_id": str(workspace_id)},
        )


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def tenant_session(workspace_id: UUID | str) -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        set_workspace_rls(db, workspace_id)
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
