from sqlalchemy import inspect, text
from sqlmodel import SQLModel, Session, create_engine

from app.core.config import get_settings

settings = get_settings()
engine = create_engine(settings.database_url, connect_args={"check_same_thread": False})

_session_kwargs = {"expire_on_commit": False}


def init_db() -> None:
    from app import models  # noqa: F401

    SQLModel.metadata.create_all(engine)
    _ensure_column("candidate", "interview_status", "VARCHAR", "'未面试'")
    _ensure_column("application", "report_type", "VARCHAR", "'resume_screening'")
    _ensure_column("interviewmaterial", "material_group", "VARCHAR", "'默认材料组'")


def _ensure_column(table_name: str, column_name: str, column_type: str, default_sql: str) -> None:
    inspector = inspect(engine)
    if table_name not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns(table_name)}
    if column_name in columns:
        return
    with engine.begin() as connection:
        connection.execute(
            text(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type} DEFAULT {default_sql}")
        )


def get_session() -> Session:
    return Session(engine, **_session_kwargs)
