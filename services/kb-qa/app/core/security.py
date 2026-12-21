"""security: JWT 签发校验 + 密码哈希。纯函数，api 与脚本共用。"""
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt

from app.config import get_env

# 生产必须在 .env 覆盖；默认值仅本地开发用（长度需 ≥32 字节，否则 PyJWT 会告警）
# 注意用 `or`：环境变量存在但为空串时，get_env 会返回 ""，空密钥会让签名失效
_SECRET = get_env("JWT_SECRET") or "dev-only-secret-please-change-0123456789abcdef"
_ALG = "HS256"
_EXPIRE_MINUTES = int(get_env("JWT_EXPIRE_MINUTES") or "720")


def hash_password(raw: str) -> str:
    if not raw or len(raw) < 6:
        raise ValueError("密码至少 6 位")
    return bcrypt.hashpw(raw.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(raw: str, hashed: str) -> bool:
    if not raw or not hashed:
        return False
    try:
        return bcrypt.checkpw(raw.encode("utf-8"), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def create_access_token(user_id: int) -> str:
    """payload 只放 user_id：tenant 由服务端查库得出，不进 token。"""
    payload = {
        "sub": str(user_id),
        "exp": datetime.now(timezone.utc) + timedelta(minutes=_EXPIRE_MINUTES),
    }
    return jwt.encode(payload, _SECRET, algorithm=_ALG)


def decode_token(token: str) -> int:
    """返回 user_id；过期或篡改统一抛 ValueError。"""
    try:
        payload = jwt.decode(token, _SECRET, algorithms=[_ALG])
    except jwt.ExpiredSignatureError:
        raise ValueError("token 已过期")
    except jwt.InvalidTokenError:
        raise ValueError("token 无效")
    sub = payload.get("sub")
    if not sub:
        raise ValueError("token 缺少 sub")
    return int(sub)
