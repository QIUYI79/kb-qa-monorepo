"""celery_app: Celery 实例。

配置即文档 —— 下面每一个参数都对应一个「不写就在线上炸」的坑，
面试被问「你的 Celery 怎么配的」时，逐条念得出来。

本地启动（Windows 开发机，必须 -P solo，因为没有 fork）：
    celery -A app.workers.celery_app worker -P solo -l info

容器里启动（Linux，用默认 prefork 才能真并发）：
    celery -A app.workers.celery_app worker --concurrency=2 -l info
"""
from celery import Celery

from app.config import get_env

# broker 只负责「消息放哪」，不负责「结果存哪」。
# 用 `or` 兜底：环境变量存在但为空串时，不能拿空串去连。
BROKER_URL = (get_env("REDIS_URL") or "redis://127.0.0.1:6379/0").strip()

celery_app = Celery(
    "kb_qa",
    broker=BROKER_URL,
    # 任务模块必须显式 include，否则 worker 起来了但注册不到任何任务，
    # 表现是「任务投进去永远 PENDING」，查半天 broker 也查不出来。
    include=["app.workers.task_kb_ingest"],
)

celery_app.conf.update(
    # ── 序列化：只允许 JSON ────────────────────────────────
    # 默认还允许 pickle，pickle 反序列化等于任意代码执行，
    # broker 一旦被人写进去就是 RCE。生产必须关掉。
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",

    timezone="Asia/Shanghai",
    enable_utc=False,

    # ── ① 故意不配 result backend ─────────────────────────
    # 业务状态存 DB 的 task 表，不依赖 Celery 的 result backend。
    # 原因：backend 的结果有 TTL（默认 1 天就过期），过期后查不到；
    #      而前端要能查历史任务，状态必须以 MySQL/SQLite 为准。
    # 取舍：Celery 只管「何时执行」，DB 管「执行到哪了」。
    # 这条是面试可讲的设计决策，不要随手加 redis backend。

    # ── ② 预取 1 个 ───────────────────────────────────────
    # 默认预取 4：一个 worker 会先把 4 条消息攒在自己手里，
    # 第二个 worker 只能干等。文档入库是长任务（几秒到几十秒），
    # 预取 4 会让「负载不均」变成「看起来只有一个 worker 在干活」。
    worker_prefetch_multiplier=1,

    # ── ③ 执行完再 ack ────────────────────────────────────
    # 默认 acks_late=False 是「消息一到就 ack」。
    # 后果：worker 在解析到一半时被 kill，消息已经 ack 掉了，任务永久丢失，
    #      DB 里那条 task 永远是 RUNNING，没人再捡起来。
    # acks_late=True 改成执行完才 ack，worker 崩了 broker 会重投。
    # 代价：任务可能被执行两次 —— 所以幂等必须自己做（见 TODO 1）。
    task_acks_late=True,

    # ── ④ 启动时 broker 连不上不要直接退出 ─────────────────
    # Celery 6 会把这个默认值改成 False，显式写上避免升级后 worker 起不来。
    # 场景：docker-compose 里 worker 比 redis 先起来，几百毫秒的窗口就够炸。
    broker_connection_retry_on_startup=True,

    # ── ⑤ 记录 STARTED 状态 ───────────────────────────────
    # 不配的话只有 PENDING/SUCCESS，区分不出「在队列里排队」和「正在跑」。
    task_track_started=True,

    # ── ⑥ 关掉 pidbox 回复队列的 x-expires ─────────────────
    # 队列一旦带 x-expires，kombu 5.7 在 queue_bind 时会走 REFRESH_BINDING
    # 这个 Lua 脚本，而脚本里 `ZADD ... GT` 是 Redis 6.2 才有的语法。
    # 我们现在锁的是 kombu 5.4（见 requirements.txt），不会走到那个脚本，
    # 所以这一行不是「必需」，是「顺手关掉没用的自动过期」：
    # 单机开发就一个 worker，pidbox 回复队列没必要每 10 秒刷一次绑定。
    # 如果哪天放开回 kombu 5.7 而 Redis 还是 5.x，这一行会变成救命的一行。
    control_queue_expires=None,

    # ── ⑥ 硬超时 ──────────────────────────────────────────
    # 一个 200 字符分块 × 近 500 块的文档，embedding 32 条一批要十几轮。
    # 正常几十秒内结束，5 分钟还没完说明卡死了，必须掐掉释放 worker。
    # 注意：soft_time_limit 靠 SIGUSR1 信号，Windows solo 池下不生效，
    #      真正兜底的是 httpx 的 timeout，这里只写 time_limit。
    task_time_limit=300,
)