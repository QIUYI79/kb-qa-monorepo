"""db/models: ORM 表定义。4 张表：tenant / user / document / task。
不建 chunk（存 Chroma，chunk_id 可推导）；不建 vector_ref（避免双写）。
"""
from sqlalchemy import (Column, DateTime, ForeignKey, Integer, String,
                        Text, UniqueConstraint, func)
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class Tenant(Base):
    __tablename__ = "tenant"
    id = Column(Integer, primary_key=True)
    name = Column(String(64), nullable=False, unique=True)
    created_at = Column(DateTime, server_default=func.now())


class User(Base):
    __tablename__ = "user"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenant.id"), nullable=False, index=True)
    username = Column(String(64), nullable=False, unique=True)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(16), nullable=False, default="member")
    created_at = Column(DateTime, server_default=func.now())


class Document(Base):
    __tablename__ = "document"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenant.id"), nullable=False, index=True)
    filename = Column(String(255), nullable=False)
    file_path = Column(String(512), nullable=False)
    md5 = Column(String(32), nullable=False)
    ingest_fingerprint = Column(String(64))
    ingest_version = Column(Integer, nullable=False, default=1)
    status = Column(String(16), nullable=False, default="pending", index=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        # ★ 租户内复合唯一：md5 不能全局唯一，否则跨租户上传同一文件即越权
        UniqueConstraint("tenant_id", "md5", name="uq_document_tenant_md5"),
    )


class Task(Base):
    __tablename__ = "task"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenant.id"), nullable=False, index=True)
    document_id = Column(Integer, ForeignKey("document.id"), nullable=False, index=True)
    type = Column(String(32), nullable=False, default="ingest")
    status = Column(String(16), nullable=False, default="PENDING", index=True)
    progress = Column(Integer, nullable=False, default=0)
    error = Column(Text)
    retry_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())
