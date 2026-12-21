"""db/session: 引擎与会话工厂。默认 SQLite，可用 DATABASE_URL 切 PostgreSQL。"""
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_env
from app.db.models import Base

# 用 or 兜底：环境变量存在但为空串时不能拿空串去建 engine
DATABASE_URL = (get_env("DATABASE_URL") or "sqlite:///./kb.db").strip()

# SQLite 专用参数：放开线程限制（TestClient / 并发评测需要），timeout 防 locked。
# PostgreSQL 不接受这两个参数，所以必须条件化，否则切库当天就报错。
_connect_args = {}
if DATABASE_URL.startswith("sqlite"):
    _connect_args = {"check_same_thread": False, "timeout": 15}

engine = create_engine(DATABASE_URL, connect_args=_connect_args)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db():
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    Base.metadata.create_all(bind=engine)
