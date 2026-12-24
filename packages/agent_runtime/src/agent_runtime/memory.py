"""4.4 Memory：短期会话记忆（可压缩）+ 长期记忆（用户偏好/事实，落 JSON）。

什么该记：
- 跨会话稳定的事实/偏好：目标城市、目标岗位、技术栈、称呼、长期约束；
- 用户显式要求「记住」的内容。
什么不该记：
- 密码 / token / 验证码 / 身份证 / 银行卡等敏感信息（直接拒存，见 is_sensitive）；
- 一次性任务上下文（本轮问题、临时文件路径）、可随时从知识库查到的公共知识；
- 模型自己的推测。
"""
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_SENSITIVE = re.compile(
    r"(密码|口令|password|passwd|pwd|token|api[_-]?key|secret|验证码|"
    r"身份证|银行卡|信用卡|社会安全号|ssn)",
    re.IGNORECASE,
)
_SENSITIVE_VALUE = re.compile(r"(sk-[A-Za-z0-9]{8,}|Bearer\s+[A-Za-z0-9._-]{8,})")


def is_sensitive(text: str) -> bool:
    """含密钥/密码/证件类内容一律不写入长期记忆。"""
    value = str(text or "")
    return bool(_SENSITIVE.search(value) or _SENSITIVE_VALUE.search(value))


@dataclass
class SessionMemory:
    """单会话短期记忆：保留最近 N 条原文，更早的折叠成一行摘要。"""

    max_messages: int = 8
    max_item_chars: int = 600
    max_total_chars: int = 3000
    summary_item_chars: int = 80
    messages: list[dict[str, str]] = field(default_factory=list)
    summary: str = ""

    def append(self, role: str, content: str) -> None:
        role = str(role or "user")
        content = str(content or "").strip()
        if not content:
            return
        self.messages.append({"role": role, "content": content})
        self.compress()

    def compress(self) -> None:
        """把超过 max_messages 的旧消息压成摘要；再按总字符上限裁剪。"""
        while len(self.messages) > self.max_messages:
            old = self.messages.pop(0)
            piece = (
                f"{old['role']}: "
                f"{old['content'][:self.summary_item_chars]}"
            )
            self.summary = f"{self.summary} | {piece}" if self.summary else piece
        max_summary = self.max_total_chars // 2
        if len(self.summary) > max_summary:
            self.summary = "…" + self.summary[-max_summary:]

        for item in self.messages:
            if len(item["content"]) > self.max_item_chars:
                item["content"] = item["content"][:self.max_item_chars] + "…"

        budget = self.max_total_chars - (len(self.summary) + 30 if self.summary else 0)
        kept: list[dict[str, str]] = []
        used = 0
        for item in reversed(self.messages):
            cost = len(item["content"]) + len(item["role"]) + 4
            if used + cost > budget:
                break
            kept.append(item)
            used += cost
        kept.reverse()
        self.messages = kept

    def to_messages(self) -> list[dict[str, str]]:
        """给 llm._render_history 用：摘要放最前（当 system 提示），后接最近消息。"""
        out: list[dict[str, str]] = []
        if self.summary:
            out.append({
                "role": "system",
                "content": f"[更早对话摘要] {self.summary}",
            })
        out.extend(dict(item) for item in self.messages)
        return out

    def clear(self) -> None:
        self.messages.clear()
        self.summary = ""


@dataclass
class MemoryItem:
    key: str
    value: str
    kind: str = "fact"  # preference | fact
    updated_at: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "value": self.value,
            "kind": self.kind,
            "updated_at": self.updated_at,
        }


class LongTermMemory:
    """按 user_id 隔离的长期记忆，落一个 JSON 文件，重启可读回。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._data: dict[str, dict[str, dict[str, Any]]] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._data = raw
        except (OSError, json.JSONDecodeError):
            log.warning("长期记忆文件损坏，按空记忆处理: %s", self.path)

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(self._data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(self.path)

    def remember(self, user_id: str, key: str, value: str,
                 kind: str = "fact") -> bool:
        """写入一条长期记忆；敏感内容/空 key 返回 False 并拒存。"""
        uid = str(user_id or "").strip()
        k = str(key or "").strip()
        v = str(value or "").strip()
        if not uid or not k or not v:
            return False
        if kind not in ("preference", "fact"):
            kind = "fact"
        if is_sensitive(k) or is_sensitive(v):
            log.info("拒绝写入敏感长期记忆 user=%s key=%s", uid, k)
            return False
        bucket = self._data.setdefault(uid, {})
        bucket[k] = MemoryItem(
            key=k, value=v, kind=kind, updated_at=time.time()
        ).as_dict()
        self._save()
        return True

    def forget(self, user_id: str, key: str) -> bool:
        bucket = self._data.get(str(user_id or ""))
        if not bucket or key not in bucket:
            return False
        del bucket[key]
        if not bucket:
            self._data.pop(str(user_id), None)
        self._save()
        return True

    def all(self, user_id: str) -> list[dict[str, Any]]:
        bucket = self._data.get(str(user_id or ""), {})
        return sorted(
            bucket.values(), key=lambda x: x.get("updated_at", 0), reverse=True
        )

    def recall(self, user_id: str, query: str = "",
               limit: int = 5) -> list[dict[str, Any]]:
        """按查询词粗召回（字符 bigram 命中数），无命中时返回最近更新的。"""
        items = self.all(user_id)
        if not items:
            return []
        q = re.sub(r"\s+", "", str(query or "")).lower()
        if q:
            grams = {q[i:i + 2] for i in range(max(0, len(q) - 1))} or {q}

            def score(item: dict[str, Any]) -> int:
                text = f"{item.get('key', '')}{item.get('value', '')}".lower()
                return sum(1 for g in grams if g in text)

            scored = [(score(it), it) for it in items]
            best = [it for s, it in scored if s > 0]
            if best:
                best.sort(key=lambda x: x.get("updated_at", 0), reverse=True)
                return best[:limit]
        return items[:limit]