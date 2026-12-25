"""认证登录相关接口"""
"""api/auth: 登录。唯一不挂鉴权依赖的路由。"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import create_access_token, verify_password
from app.db.models import User
from app.db.session import get_db
from app.deps import get_current_user

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    username: str
    password: str


class LoginOut(BaseModel):
    access_token: str
    token_type: str = "bearer"


class MeOut(BaseModel):
    user_id: int
    username: str
    tenant_id: str | None = None


@router.post("/login", response_model=LoginOut)
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == body.username))
    # 用户不存在与密码错误返回同一个响应，避免用户名枚举
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="认证无效")
    return LoginOut(access_token=create_access_token(user.id))


@router.get("/me", response_model=MeOut)
def me(user: User = Depends(get_current_user)):
    """当前登录用户 + 租户；供可信客户端（如 MCP 主链路）解析 tenant。

    租户从数据库里的用户记录推导，不读请求体/模型参数。
    """
    return MeOut(
        user_id=user.id,
        username=user.username,
        tenant_id=str(user.tenant_id) if user.tenant_id is not None else None,
    )
