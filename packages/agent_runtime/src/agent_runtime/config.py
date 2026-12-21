"""Environment access for the standalone Agent runtime."""
import os
from pathlib import Path

from dotenv import load_dotenv


def _load_env() -> None:
    # Editable install from the monorepo: prefer the repository-root .env.
    root_env = Path(__file__).resolve().parents[4] / ".env"
    if root_env.exists():
        load_dotenv(dotenv_path=root_env)
    else:
        load_dotenv()


_load_env()


def get_env(name: str, default: str | None = None) -> str | None:
    return os.getenv(name, default)


def get_api_key() -> str:
    for name in ("AGENT_LLM_API_KEY", "LLM_API_KEY", "SILICONFLOW_API_KEY",
                 "EMBEDDING_API_KEY"):
        value = (get_env(name) or "").strip()
        if value and not value.startswith("sk-xxx"):
            return value
    raise RuntimeError(
        "未找到可用 LLM API Key：检查 AGENT_LLM_API_KEY / LLM_API_KEY / "
        "SILICONFLOW_API_KEY"
    )