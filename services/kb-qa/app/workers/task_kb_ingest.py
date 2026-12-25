r"""task_kb_ingest: 文档入库异步任务。

worker 是独立进程 —— 不共享 FastAPI 的 SQLAlchemy session，
也不共享 chat.py 里那个 @lru_cache 的 embedder。

职责边界：这里只做「取任务 → 调 service → 状态回写 → 重试分类」，
解析/分块/向量化全在 app/services/ingest.py。
"""
import logging
from pathlib import Path

from sqlalchemy import select

from app.config import get_env
from app.core.vector_store import VectorStore
from app.db.models import Document, Task
from app.db.session import SessionLocal
from app.services.embedder import RealEmbedder
from app.services.ingest import compute_fingerprint, run_ingest
from app.services.retrieval_cache import invalidate_retrieval_cache
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)

# 「重试也不会好」的错误：文件没了、格式不支持、向量维度不符、代码 bug
PERMANENT_ERRORS = (FileNotFoundError, ValueError, KeyError, TypeError)


def _latest_task(db, document_id: int) -> Task | None:
    """同一文档可能重跑多次，取最新那条任务。"""
    return db.scalar(
        select(Task)
        .where(Task.document_id == document_id, Task.type == "ingest")
        .order_by(Task.id.desc())
        .limit(1)
    )


def _finish(db, task: Task, doc: Document) -> None:
    task.status = "SUCCESS"
    task.progress = 100
    task.error = None
    doc.status = "ready"
    db.commit()


def _fail(db, document_id: int, exc: Exception) -> None:
    """永久失败：状态落库，不再抛异常（抛了 Celery 会当可重试处理）。"""
    db.rollback()                     # 异常后 session 是脏的，必须先回滚
    task = _latest_task(db, document_id)
    doc = db.get(Document, document_id)
    if task is not None:
        task.status = "FAILURE"
        task.error = str(exc)[:500]
    if doc is not None:
        doc.status = "failed"
    db.commit()


def _reset_for_retry(db, document_id: int, retries: int) -> None:
    """重试前把状态写回 PENDING —— 不写就永远卡在 STARTED。"""
    db.rollback()
    task = _latest_task(db, document_id)
    if task is not None:
        task.status = "PENDING"
        task.retry_count = retries + 1
    db.commit()


@celery_app.task(bind=True, name="kb.ingest_document",
                 max_retries=3, default_retry_delay=10)
def ingest_document(self, document_id: int) -> dict:
    db = SessionLocal()
    try:
        doc = db.get(Document, document_id)
        if doc is None:
            logger.warning("document %s 不存在，任务结束", document_id)
            return {"document_id": document_id, "status": "MISSING"}

        task = _latest_task(db, document_id)
        if task is None:
            logger.warning("document %s 没有对应任务", document_id)
            return {"document_id": document_id, "status": "NO_TASK"}

        # acks_late=True 下消息可能重复投递，已成功的直接幂等返回
        if task.status == "SUCCESS":
            return {"document_id": document_id, "status": "SUCCESS", "skipped": True}

        chunk_size = int(get_env("CHUNK_SIZE") or 200)
        overlap = int(get_env("CHUNK_OVERLAP") or 50)
        embed_model = get_env("EMBEDDING_MODEL") or "BAAI/bge-large-zh-v1.5"
        embedder = RealEmbedder()

        # 幂等：同一文件 + 同一套切片参数 + 同一模型，且已 ready → 不重复向量化
        fingerprint = compute_fingerprint(doc.md5, chunk_size, overlap, embed_model)
        if doc.status == "ready" and doc.ingest_fingerprint == fingerprint:
            _finish(db, task, doc)
            logger.info("document %s 指纹未变，跳过重复向量化", document_id)
            return {"document_id": document_id, "status": "SUCCESS", "skipped": True}

        # ── 事务边界 1：先让前端查得到「正在处理」
        task.status = "STARTED"
        task.progress = 10
        task.retry_count = self.request.retries
        doc.status = "processing"
        db.commit()

        # ── 业务全在 service 层
        store = VectorStore(collection_name="kb_chunks_v2")
        doc_type = Path(doc.filename or "").suffix.lower().lstrip(".") or None
        n = run_ingest(file_path=doc.file_path,
                       tenant_id=str(doc.tenant_id),
                       doc_id=str(doc.id),
                       store=store,
                       embedder=embedder,
                       chunk_size=chunk_size,
                       overlap=overlap,
                       doc_type=doc_type)

        # ── 事务边界 2：向量已落地，才改 DB 状态（反过来会出现"说是 ready 但查不到"）
        doc.ingest_fingerprint = fingerprint
        doc.ingest_version = (doc.ingest_version or 1) + 1
        _finish(db, task, doc)
        logger.info("ingest 成功 document_id=%s chunks=%s", document_id, n)
        # 独立 worker 进程只清自己的内存缓存；API 进程最坏等 TTL 过期
        invalidate_retrieval_cache()
        return {"document_id": document_id, "status": "SUCCESS", "chunks": n}

    except PERMANENT_ERRORS as e:
        logger.exception("ingest 永久失败 document_id=%s", document_id)
        _fail(db, document_id, e)
        return {"document_id": document_id, "status": "FAILURE", "error": str(e)[:200]}

    except Exception as e:
        logger.exception("ingest 可重试失败 document_id=%s retry=%s",
                         document_id, self.request.retries)
        _reset_for_retry(db, document_id, self.request.retries)
        if self.request.retries >= self.max_retries:
            _fail(db, document_id, e)
            return {"document_id": document_id, "status": "FAILURE", "error": str(e)[:200]}
        raise self.retry(exc=e)

    finally:
        db.close()
