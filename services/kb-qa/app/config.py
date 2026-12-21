"""加载环境配置、全局参数"""
"""config: 环境变量唯一入口。业务代码不直接 os.getenv。"""
import os
from pathlib import Path

from dotenv import load_dotenv

# 用 __file__ 锚定项目根，不依赖 cwd —— 这条踩过坑
_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
load_dotenv(dotenv_path=_ENV_FILE)


def get_env(name: str, default: str | None = None) -> str | None:
    return os.getenv(name, default)


def get_api_key() -> str:
    """embedding key 兜底链：新变量优先，旧变量兼容。"""
    for name in ("SILICONFLOW_API_KEY", "EMBEDDING_API_KEY", "LLM_API_KEY"):
        value = (get_env(name) or "").strip()
        if value and not value.startswith("sk-xxx"):
            return value
    raise RuntimeError(
        "未找到可用 embedding API Key：检查 .env 的 "
        "SILICONFLOW_API_KEY / EMBEDDING_API_KEY / LLM_API_KEY 是否已填真实值"
    )
