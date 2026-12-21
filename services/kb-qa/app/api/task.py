"""api/task: 异步任务状态查询。

租户只从 deps 注入，接口签名里不出现 tenant_id。
不属于本租户的任务一律 404 —— 403 等于告诉攻击者"这个 id 存在"。
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Task
from app.db.session import get_db
from app.deps import get_current_tenant

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


class TaskOut(BaseModel):
    task_id: int
    status: str
    progress: int
    error: str | None = None
    retry_count: int


@router.get("/{task_id}", response_model=TaskOut)
def get_task(task_id: int,
             tenant: str = Depends(get_current_tenant),
             db: Session = Depends(get_db)):
    task = db.scalar(select(Task).where(
        Task.id == task_id,
        Task.tenant_id == int(tenant),
    ))
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return TaskOut(
        task_id=task.id,
        status=task.status,
        progress=task.progress,
        error=task.error,
        retry_count=task.retry_count,
    )
