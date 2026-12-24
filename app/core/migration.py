# ============================================================================
# Schema 迁移模块：SQLite 数据库结构的版本化管理。
#
# 在整体架构中的位置：
#   UsageRepository / PromptRepository 的 initialize() 都委托给本模块的
#   run_migrations()（薄壳化），应用启动时在 lifespan 中调用一次。
#
# 机制（research.md R-5）：
#   - MIGRATIONS 是有序迁移列表，version 从 1 开始连续递增（线性迁移，
#     禁止跳号）；版本 1 把现有三张表的 CREATE TABLE IF NOT EXISTS +
#     既有索引 + 聚合用新索引"原样收编"
#   - schema_version 表（单行）记录当前库版本；无表 / 无行视为版本 0
#     ——这正是存量库的识别方式：旧代码建出的库没有版本记录，
#     而版本 1 的语句全部幂等（IF NOT EXISTS），对存量库无副作用
#   - 每步迁移单独 commit：中途失败时已成功步骤的版本号已推进，
#     重启从断点继续；失败本身向上传播，启动中止（fail fast）
#   - 版本高于代码最新：拒绝迁移（防止"新版跑过又回滚"损坏结构）
#
# 为什么不用 Alembic：宪法原则 VII 禁止提前构建——4 表 SQLite 库
# 用不到版本文件目录、自动 diff、downgrade 这些重型工具链。
# ============================================================================

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone

import aiosqlite

logger = logging.getLogger(__name__)

# 一个迁移步骤：upgrade 接收一个已打开的 aiosqlite 连接，负责执行 DDL 并提交。
# 约束：upgrade 内部自行 commit（执行器在每步完成后写版本行，也需提交）
@dataclass(frozen=True)
class Migration:
    version: int
    description: str
    upgrade: Callable[[aiosqlite.Connection], Awaitable[None]]


# 版本 1：收编迁移机制引入之前的全部表结构。
# 语句从 usage.py / prompts.py 的旧 initialize() 原样平移（幂等，存量库无副作用），
# 并新增两个服务聚合查询的组合索引（FR-016）。
async def _upgrade_v1(db: aiosqlite.Connection) -> None:
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS usage_events (
            request_id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            api_key_hash TEXT NOT NULL,
            endpoint TEXT NOT NULL,
            requested_model TEXT NOT NULL,
            provider TEXT,
            upstream_model TEXT,
            stream INTEGER NOT NULL,
            status TEXT NOT NULL,
            status_code INTEGER NOT NULL,
            input_tokens INTEGER NOT NULL,
            output_tokens INTEGER NOT NULL,
            cached_tokens INTEGER NOT NULL,
            cost_usd REAL NOT NULL,
            latency_ms REAL NOT NULL,
            first_token_ms REAL,
            retries INTEGER NOT NULL,
            fallbacks INTEGER NOT NULL,
            error_type TEXT,
            error_message TEXT,
            prompt_id TEXT,
            prompt_version INTEGER,
            metadata_json TEXT
        )
        """
    )
    await db.execute("CREATE INDEX IF NOT EXISTS idx_usage_created ON usage_events(created_at)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_usage_model ON usage_events(requested_model)")
    # 供 GET /admin/usage/summary 的 provider / caller 分组 + 时间过滤使用
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_usage_provider_created ON usage_events(provider, created_at)"
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_usage_caller_created "
        "ON usage_events(api_key_hash, created_at)"
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS stream_checkpoints (
            request_id TEXT PRIMARY KEY,
            api TEXT NOT NULL,
            model TEXT NOT NULL,
            status TEXT NOT NULL,
            content TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS prompts (
            id TEXT NOT NULL,
            version INTEGER NOT NULL,
            name TEXT NOT NULL,
            description TEXT,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            PRIMARY KEY (id, version)
        )
        """
    )
    await db.execute("CREATE INDEX IF NOT EXISTS idx_prompts_active ON prompts(id, is_active)")
    await db.commit()


# 版本 2：prompts 表新增模板级归档标记（specs/003 R-1）。
# 归档 = 软删除：列表隐藏、按 ID 可查、建版本拒绝、注入按不存在处理；
# 不删行，保留 usage_events 的 prompt_id/prompt_version 关联（审计链不断）。
# SQLite 的 ADD COLUMN 带常量默认值对存量行回填默认值（0=未归档），
# 零数据变更——存量库（v1）推进到 v2 后行为与升级前完全一致。
async def _upgrade_v2(db: aiosqlite.Connection) -> None:
    await db.execute("ALTER TABLE prompts ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
    await db.commit()


# 版本 3：密钥和应用保留历史关联，配置版本仅保存可编辑的非敏感字段。
async def _upgrade_v3(db: aiosqlite.Connection) -> None:
    await db.executescript("""
        CREATE TABLE IF NOT EXISTS applications (
            id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, description TEXT NOT NULL,
            enabled INTEGER NOT NULL, models TEXT NOT NULL, rpm INTEGER, monthly_budget REAL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS managed_keys (
            fingerprint TEXT PRIMARY KEY, digest TEXT UNIQUE NOT NULL,
            app_id INTEGER NOT NULL REFERENCES applications(id), name TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL,
            expires_at TEXT, revoked_at TEXT, last_used_at TEXT
        );
        CREATE INDEX IF NOT EXISTS managed_keys_app ON managed_keys(app_id);
        CREATE TABLE IF NOT EXISTS config_versions (
            version INTEGER PRIMARY KEY, payload TEXT NOT NULL, actor TEXT NOT NULL,
            note TEXT NOT NULL, created_at TEXT NOT NULL
        );
    """)
    await db.commit()


# 凭据按发布版本保留密文，历史版本只持有引用，回滚无需重新输入密钥。
async def _upgrade_v4(db: aiosqlite.Connection) -> None:
    await db.execute("""CREATE TABLE IF NOT EXISTS provider_credentials (
        version INTEGER NOT NULL, provider TEXT NOT NULL, encrypted BLOB NOT NULL,
        PRIMARY KEY(version, provider))""")
    await db.commit()


# 迁移列表：新增结构变更时在末尾追加（version = 前一个 + 1），
# 已发布的迁移永不修改（改了会让存量库的版本语义失真）
MIGRATIONS: tuple[Migration, ...] = (
    Migration(version=1, description="初始表结构收编 + 聚合索引", upgrade=_upgrade_v1),
    Migration(version=2, description="prompts 表新增模板级归档标记", upgrade=_upgrade_v2),
    Migration(version=3, description="应用、托管密钥与动态配置历史", upgrade=_upgrade_v3),
    Migration(version=4, description="供应商加密凭据", upgrade=_upgrade_v4),
)

# 代码当前支持的最新版本（列表最后一个的 version）
LATEST_VERSION = MIGRATIONS[-1].version


# 读取库的当前版本。无 schema_version 表或无行 → 0（存量库 / 全新库）。
async def _current_version(db: aiosqlite.Connection) -> int:
    # 先确认版本表存在（sqlite_master 查询对空库安全）
    cursor = await db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'"
    )
    if await cursor.fetchone() is None:
        return 0
    cursor = await db.execute("SELECT version FROM schema_version LIMIT 1")
    row = await cursor.fetchone()
    # fetchone 的返回类型标注是 Row | None；Row 支持下标访问，运行时等价于元组
    return int(row[0]) if row else 0  # type: ignore[index]


# 迁移执行入口：把数据库推进到 LATEST_VERSION。
# 参数 database_path：SQLite 文件路径
# 可能抛出：
#   RuntimeError  库版本高于代码支持（防降级损坏）
#   迁移函数的任何异常（向上传播 = 启动 fail fast，FR-022）
async def run_migrations(database_path: str) -> None:
    async with aiosqlite.connect(database_path) as db:
        # 版本表自身也用幂等 DDL 建（对所有库安全）
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_version (
                version INTEGER NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )
        await db.commit()
        current = await _current_version(db)
        if current > LATEST_VERSION:
            raise RuntimeError(
                f"Database schema version {current} is newer than supported "
                f"(latest={LATEST_VERSION}); refusing to downgrade"
            )
        for migration in MIGRATIONS:
            if migration.version <= current:
                continue
            logger.info("Applying schema migration v%d: %s", migration.version, migration.description)
            await migration.upgrade(db)
            # 每步迁移后写版本行（单行表：先删后插），单独提交。
            # 失败场景：upgrade 抛异常时走不到这里，版本停在 current——重启重试
            await db.execute("DELETE FROM schema_version")
            await db.execute(
                "INSERT INTO schema_version(version, applied_at) VALUES (?, ?)",
                (migration.version, datetime.now(timezone.utc).isoformat()),
            )
            await db.commit()
