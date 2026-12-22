"""FastAPI 依赖注入定义，鉴权、会话等公共依赖"""
"""deps: 认证与租户上下文唯一入口。接口签名里不出现 tenant_id 参数。"""
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.security import decode_token
from app.db.models import User
from app.db.session import get_db

# 使用标准 HTTP Bearer 安全方案：Swagger 会显示 Authorize 按钮，
# 请求头固定为 Authorization: Bearer <token>。
_bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="缺少认证信息")
    token = credentials.credentials.strip()
    # 兼容 Swagger 里误把 "Bearer <token>" 整串填进 Authorize 弹窗的情况
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if not token:
        raise HTTPException(status_code=401, detail="缺少认证信息")
    try:
        user_id = decode_token(token)
    except ValueError:
        raise HTTPException(status_code=401, detail="认证无效")
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="认证无效")
    return user


def get_current_tenant(user: User = Depends(get_current_user)) -> str:
    """租户上下文唯一出口。取不到直接 503 —— fail-closed，不放行。"""
    if user.tenant_id is None:
        raise HTTPException(status_code=503, detail="租户上下文不可用")
    return str(user.tenant_id)
