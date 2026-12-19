# ============================================================================
# 数据保留与清理模块：后台周期任务，删除超过保留期的用量记录和流式检查点。
#
# 在整体架构中的位置：
#   app/main.py 的 lifespan 中用 asyncio.create_task 启动本服务的一个实例，
#   服务关闭时 cancel + await 优雅取消（FR-019）。
#   清理依据配置 retention 段（app/config.py 的 RetentionConfig）：
#     usage_events 按 created_at 超过 usage_retention_days 删除
#     stream_checkpoints 按 updated_at 超过 checkpoint_retention_hours 删除
#
# 设计决策（research.md R-7）：
#   - 独立 asyncio 任务而非搭在请求路径上：清理时机可预测、与业务解耦、
#     测试可控（把 cleanup_interval_seconds 调小即可）
#   - 单条 DELETE 让 SQLite 按索引批量删，不做逐行游标；
#     aiosqlite 在后台线程执行，不阻塞事件循环
#   - 每轮失败只 logger.exception 后继续下一轮：清理是运维卫生，
#     不能因为一次失败（如数据库暂时被锁）就停摆
#   - 不提供"禁用"开关：想等效禁用就把保留期设成极大值，意图更显式
#
# 已知边界（README「当前边界」登记）：删除只释放空间供新数据复用，
# SQLite 文件体积不会自动缩小（需要 VACUUM，会锁库，暂不引入）。
# ============================================================================

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import aiosqlite

from app.config import GatewayConfig

logger = logging.getLogger(__name__)


class RetentionService:
    # 参数：
    #   database_path  SQLite 文件路径（与 UsageRepository 共用）
    #   config         网关配置，读取 retention 段的保留期与清理间隔
    def __init__(self, database_path: str, config: GatewayConfig) -> None:
        self.database_path = database_path
        self.retention = config.retention

    # 服务主循环：清一轮 → 睡 cleanup_interval_seconds → 再清一轮，直到被取消。
    # 取消时机（lifespan 关闭分支）：task.cancel() 会在 sleep 或 DELETE 执行点
    # 抛 CancelledError，向上传播即完成优雅退出
    async def run(self) -> None:
        while True:
            try:
                await self.cleanup_once()
            except asyncio.CancelledError:
                # 显式放行取消：except Exception 不会捕获它（CancelledError 继承自
                # BaseException），但写在这里表明设计意图——取消不算失败
                raise
            except Exception:
                # 数据库暂时被锁、磁盘故障等：记日志，下一轮周期重试（FR-019）
                logger.exception("Retention cleanup failed; will retry next cycle")
            await asyncio.sleep(self.retention.cleanup_interval_seconds)

    # 执行一轮清理：两条 DELETE，各自独立提交。
    # created_at / updated_at 都是 ISO 8601 UTC 文本，阈值用同格式生成后
    # 字符串比较即可（建表时的设计红利，无需 SQL 时间函数）
    async def cleanup_once(self) -> None:
        now = datetime.now(timezone.utc)
        usage_cutoff = (now - timedelta(days=self.retention.usage_retention_days)).isoformat()
        checkpoint_cutoff = (
            now - timedelta(hours=self.retention.checkpoint_retention_hours)
        ).isoformat()
        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(
                "DELETE FROM usage_events WHERE created_at < ?", (usage_cutoff,)
            )
            deleted_usage = cursor.rowcount
            await db.commit()
        async with aiosqlite.connect(self.database_path) as db:
            cursor = await db.execute(
                "DELETE FROM stream_checkpoints WHERE updated_at < ?", (checkpoint_cutoff,)
            )
            deleted_checkpoints = cursor.rowcount
            await db.commit()
        # rowcount 为 -1 表示驱动无法给出删除数；只在确实删了数据时输出日志，
        # 避免每小时刷一行"删了 0 条"的噪音
        if deleted_usage > 0 or deleted_checkpoints > 0:
            logger.info(
                "Retention cleanup removed %d usage events and %d stream checkpoints",
                deleted_usage,
                deleted_checkpoints,
            )
