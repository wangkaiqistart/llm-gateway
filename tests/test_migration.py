# ============================================================================
# Schema 迁移机制测试：版本表、线性迁移执行器、存量库升级。
#
# 覆盖三条路径（对应 spec User Story 5 的验收场景）：
#   1. 全新库：直接按最新版本建表
#   2. 存量库（旧版 CREATE TABLE IF NOT EXISTS 建出、无版本记录）：识别为 v0，
#      幂等迁移到最新，数据 100% 保留
#   3. 高版本库（version > 代码最新）：拒绝启动
#   4. 迁移中途失败：版本号不越过失败步骤，错误向上传播（fail fast）
# ============================================================================

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.core.migration import LATEST_VERSION, MIGRATIONS, run_migrations


# 辅助：查询某张表是否存在
def _table_exists(db_path: str, table: str) -> bool:
    with sqlite3.connect(db_path) as conn:
        cursor = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
        )
        return cursor.fetchone() is not None


# 辅助：查询某个索引是否存在
def _index_exists(db_path: str, index: str) -> bool:
    with sqlite3.connect(db_path) as conn:
        cursor = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name=?", (index,)
        )
        return cursor.fetchone() is not None


# 辅助：读当前 schema_version
def _schema_version(db_path: str) -> int | None:
    with sqlite3.connect(db_path) as conn:
        cursor = conn.execute("SELECT version FROM schema_version LIMIT 1")
        row = cursor.fetchone()
    return row[0] if row else None


# 功能点（FR-020/021）：全新库按最新版本建表，三张表 + 版本记录 + 新旧索引齐全。
async def test_fresh_database_migrates_to_latest(tmp_path: Path):
    db = str(tmp_path / "fresh.db")
    await run_migrations(db)
    for table in ("usage_events", "stream_checkpoints", "prompts", "schema_version"):
        assert _table_exists(db, table), f"{table} 应存在"
    assert _schema_version(db) == LATEST_VERSION
    # 既有索引
    assert _index_exists(db, "idx_usage_created")
    assert _index_exists(db, "idx_usage_model")
    # 为聚合查询新增的组合索引（FR-016）
    assert _index_exists(db, "idx_usage_provider_created")
    assert _index_exists(db, "idx_usage_caller_created")
    # 迁移列表版本号从 1 开始连续递增（线性迁移约束）
    versions = [migration.version for migration in MIGRATIONS]
    assert versions == list(range(1, LATEST_VERSION + 1))


# 功能点（FR-022 存量库路径）：旧结构 + 已有数据 → 迁移后数据 100% 保留可查。
async def test_legacy_database_upgrades_without_data_loss(tmp_path: Path):
    db = str(tmp_path / "legacy.db")
    # 手工模拟存量库：按迁移机制引入之前的旧 DDL 建表并插入数据
    # （没有 schema_version 表——旧代码根本不知道版本这回事）
    with sqlite3.connect(db) as conn:
        conn.execute(
            """
            CREATE TABLE usage_events (
                request_id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
                api_key_hash TEXT NOT NULL, endpoint TEXT NOT NULL,
                requested_model TEXT NOT NULL, provider TEXT, upstream_model TEXT,
                stream INTEGER NOT NULL, status TEXT NOT NULL, status_code INTEGER NOT NULL,
                input_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL,
                cached_tokens INTEGER NOT NULL, cost_usd REAL NOT NULL,
                latency_ms REAL NOT NULL, first_token_ms REAL, retries INTEGER NOT NULL,
                fallbacks INTEGER NOT NULL, error_type TEXT, error_message TEXT,
                prompt_id TEXT, prompt_version INTEGER, metadata_json TEXT
            )
            """
        )
        conn.execute(
            "INSERT INTO usage_events VALUES ('req_legacy_1','2026-12-01T00:00:00+00:00',"
            "'caller','/v1/chat/completions','smart','primary','m',0,'success',200,"
            "10,5,0,0.001,100.5,NULL,0,0,NULL,NULL,NULL,NULL,NULL)"
        )
        conn.commit()

    await run_migrations(db)
    # 版本从 0（无记录）推进到最新
    assert _schema_version(db) == LATEST_VERSION
    # 历史数据完好可查
    with sqlite3.connect(db) as conn:
        row = conn.execute(
            "SELECT api_key_hash, input_tokens FROM usage_events WHERE request_id='req_legacy_1'"
        ).fetchone()
    assert row == ("caller", 10)


# 功能点（FR-022）：数据库版本高于代码支持 → 拒绝迁移（防降级部署损坏结构）。
async def test_future_version_database_is_rejected(tmp_path: Path):
    db = str(tmp_path / "future.db")
    await run_migrations(db)
    # 手工把版本改成远超当前代码支持的值（模拟"用新版网关跑过、又回滚部署"）
    with sqlite3.connect(db) as conn:
        conn.execute("DELETE FROM schema_version")
        conn.execute("INSERT INTO schema_version(version, applied_at) VALUES (999, 'x')")
        conn.commit()

    with pytest.raises(RuntimeError, match="[Hh]igher|newer|999|unsupported"):
        await run_migrations(db)


# 功能点（FR-022 fail-fast）：迁移某步失败 → 错误向上传播，版本号不越过失败步骤。
async def test_failed_migration_propagates_and_keeps_version(tmp_path: Path, monkeypatch):
    db = str(tmp_path / "failing.db")
    await run_migrations(db)
    current = _schema_version(db)
    assert current is not None

    # 构造一个必然失败的未来迁移（版本 current+1），并注入失败
    from app.core import migration as migration_module

    async def broken_migration(db_conn: object) -> None:
        raise sqlite3.OperationalError("injected failure")

    broken = migration_module.Migration(
        version=current + 1, description="broken", upgrade=broken_migration
    )
    monkeypatch.setattr(migration_module, "MIGRATIONS", (*MIGRATIONS, broken))

    with pytest.raises(sqlite3.OperationalError, match="injected"):
        await migration_module.run_migrations(db)
    # 版本号停留在 current，没有越过失败步骤（重启会从断点重试）
    assert _schema_version(db) == current


# 功能点（FR-021 幂等）：对已是最新版本的库重复执行 → 无副作用。
async def test_migration_is_idempotent(tmp_path: Path):
    db = str(tmp_path / "idempotent.db")
    await run_migrations(db)
    await run_migrations(db)  # 再跑一次
    assert _schema_version(db) == LATEST_VERSION
