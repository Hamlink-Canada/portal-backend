"""SQLAlchemy engine and session construction helpers."""

from threading import Lock

from flask import current_app
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool


def create_database_engine(database_url: str, *, in_memory=False) -> Engine:
    """Create an engine without creating or migrating database tables."""
    options = {"pool_pre_ping": True}
    if in_memory:
        options.update(connect_args={"check_same_thread": False}, poolclass=StaticPool)
    engine = create_engine(database_url, **options)
    if in_memory:
        # StaticPool shares one DB-API connection. Serialize its entire checkout,
        # including reads, so a concurrent session cannot roll back another one.
        connection_lock = Lock()

        @event.listens_for(engine, "checkout")
        def lock_preview_connection(_connection, _record, _proxy):
            connection_lock.acquire()

        @event.listens_for(engine, "checkin")
        def unlock_preview_connection(_connection, _record):
            connection_lock.release()

    if engine.dialect.name == "sqlite":

        @event.listens_for(engine, "connect")
        def enable_foreign_keys(connection, _record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create sessions bound to the supplied engine."""
    return sessionmaker(bind=engine, expire_on_commit=False)


def initialize_database(app) -> None:
    """Attach the configured engine and session factory to the Flask app."""
    database_url = app.config.get("PORTAL_DATABASE_URL")
    in_memory = bool(app.config.get("PORTAL_DEV_MODE"))
    if in_memory:
        database_url = "sqlite:///:memory:"
    if not database_url:
        app.extensions["portal_database"] = None
        app.extensions["portal_session_factory"] = None
        return

    engine = create_database_engine(database_url, in_memory=in_memory)
    app.extensions["portal_database"] = engine
    app.extensions["portal_session_factory"] = create_session_factory(engine)


def get_session_factory() -> sessionmaker[Session]:
    """Return the application's configured SQLAlchemy session factory."""
    factory = current_app.extensions.get("portal_session_factory")
    if factory is None:
        raise RuntimeError("Portal database is not configured")
    return factory


def begin_write(session: Session) -> None:
    """Acquire SQLite's write reservation before reading authorization state.

    PostgreSQL uses row locks at the relevant reads instead. Call this before
    any SQL in the session so SQLite cannot observe a stale authorization state.
    """
    if session.get_bind().dialect.name == "sqlite":
        session.execute(text("BEGIN IMMEDIATE"))
