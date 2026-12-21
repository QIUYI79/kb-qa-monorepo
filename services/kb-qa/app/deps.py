"""FastAPI 依赖注入定义，鉴权、会话等公共依赖"""
"""deps: 认证与租户上下文唯一入口。接口签名里不出现 tenant_id 参数。"""
from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from app.core.security import decode_token
from app.db.models import User
from app.db.session import get_db


def get_current_user(
    authorization: str = Header(default=""),
    db: Session = Depends(get_db),
) -> User:
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="缺少认证信息")
    token = authorization[7:].strip()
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
