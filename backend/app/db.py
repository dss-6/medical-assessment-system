from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from .config import settings

# prepare_threshold=None keeps psycopg compatible with pooled (pgbouncer) database URLs.
engine = create_engine(settings().sqlalchemy_url, pool_pre_ping=True, pool_size=5, max_overflow=5,
                       pool_recycle=240, connect_args={"prepare_threshold": None})
SessionLocal = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
