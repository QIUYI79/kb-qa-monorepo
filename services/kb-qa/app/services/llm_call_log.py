"""llm_call_log: 每次 LLM 调用 append 一行 JSON 到 <仓库根>/logs/llm_calls.jsonl。

和 packages/agent_runtime/src/agent_runtime/llm.py 的 log_llm_call 写同一个文件、
同一个字段结构，好让 scripts/llm_cost_report.py 统一汇总。
写日志失败只告警，绝不影响主流程。
"""
import json
import logging
from datetime import datetime
from pathlib import Path

from app.config import get_env
from app.core.redact import redact_secrets
from app.core.trace import get_session_id, get_trace_id, get_user_id

log = logging.getLogger(__name__)


def _log_path() -> Path:
    raw = get_env("LLM_CALL_LOG")
    if raw:
        return Path(raw)
    # llm_call_log.py -> services -> app -> kb-qa -> services -> 仓库根
    return Path(__file__).resolve().parents[4] / "logs" / "llm_calls.jsonl"


def log_llm_call(feature: str, model: str | None, usage: dict | None,
                 latency_ms: float, *, ok: bool = True,
                 error: str | None = None) -> None:
    try:
        usage = usage or {}
        record = {
            "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
            "feature": feature,
            "model": model,
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "total_tokens": usage.get("total_tokens"),
            "latency_ms": round(float(latency_ms), 1),
            "ok": bool(ok),
            "error": redact_secrets(error) if error is not None else None,
            "trace_id": get_trace_id(),
            "session_id": get_session_id(),
            "user_id": get_user_id(),
        }
        path = _log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        log.warning("写 llm_calls.jsonl 失败", exc_info=True)