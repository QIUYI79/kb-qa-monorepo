"""配置自检：默认库必须是 SQLite。防止只改模板不改真值。"""
from app.db.session import engine


def test_default_engine_is_sqlite():
    assert engine.dialect.name == "sqlite", (
        f"实际连的是 {engine.url}；检查 .env 的 DATABASE_URL 是否与代码一致"
    )
