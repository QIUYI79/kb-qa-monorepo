"""装配层：create_app 组装路由，只做装配不写业务。"""

import logging
from contextlib import asynccontextmanager

from app.api import auth, chat, kb, rag, task
from app.config import ConfigError, validate_kbqa_config
from app.core.trace import install_trace_middleware
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

log = logging.getLogger(__name__)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    """启动时校验必需配置；缺 Key/非法配置时 fail-fast，不打印值。"""
    report = validate_kbqa_config()
    for item in report.warnings:
        log.warning("配置提醒 %s: %s", item.name, item.message)
    if not report.ok:
        raise ConfigError(report)
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="kb-qa", version="0.1.0", lifespan=_lifespan)

    # 前端/调试页跨域调用必需；这里用 Bearer token 不用 cookie，
    # 所以 allow_credentials 必须为 False —— 通配符 "*" 与凭证同时开，浏览器会直接拒绝。
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    install_trace_middleware(app)

    @app.get("/health", tags=["meta"])
    def health():
        return {"status": "ok"}

    app.include_router(auth.router)
    app.include_router(kb.router)
    app.include_router(chat.router)
    app.include_router(task.router)
    app.include_router(rag.router)

    return app


app = create_app()