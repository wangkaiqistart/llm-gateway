"""停服后执行 python -m app.migrate_config，默认演练，--apply 才提交。"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

import aiosqlite
from dotenv import load_dotenv

from app.api.runtime import Runtime, build, check_grants, project, upgrade
from app.config import GatewayConfig, load_config
from app.core.migration import run_migrations
from app.services.access import digest, now_iso
from app.services.providers import cipher


async def import_keys(db: aiosqlite.Connection, base: GatewayConfig) -> int:
    """原密钥继续可用，沿用账本指纹。已托管的密钥包括已撤销记录均不变。"""
    pending = []
    for key in set(base.api_keys):
        value = key.get_secret_value()
        if not value:
            continue
        if key in base.admin_api_keys:
            raise ValueError("旧业务密钥与管理员密钥重复，请先分离")
        hashed = digest(value)
        if not await db.execute_fetchall("SELECT 1 FROM managed_keys WHERE digest=?", (hashed,)):
            pending.append(hashed)
    if pending:
        now = now_iso()
        cur = await db.execute(
            """INSERT INTO applications(name,description,enabled,models,created_at)
               VALUES(?,?,1,'[]',?)""",
            ("迁移应用-" + pending[0][:8], "从旧部署文件迁移，保留原有全部模型权限", now),
        )
        await db.executemany(
            "INSERT INTO managed_keys(fingerprint,digest,app_id,name,created_at) VALUES(?,?,?,?,?)",
            [(h[:16], h, cur.lastrowid, "原业务密钥-" + h[:8], now) for h in pending],
        )
    return len(pending)


async def migrate(base: GatewayConfig, *, apply: bool = False) -> tuple[int, int]:
    if not any(k.get_secret_value() for k in base.admin_api_keys):
        raise ValueError("请先配置独立管理员密钥")
    if not Path(base.database_url).is_file():
        raise ValueError("请先核对现有数据库路径")
    async with aiosqlite.connect(base.database_url) as db:
        await db.execute("BEGIN IMMEDIATE")
        rows = list(await db.execute_fetchall("SELECT version,payload FROM config_versions ORDER BY version"))
        keys = await import_keys(db, base)
        minimal = base.model_copy(update={"providers": {}, "models": {}, "api_keys": []})
        count = 0
        for version, payload in rows or [(1, None)]:
            draft = upgrade(base, Runtime.model_validate_json(payload)) if payload else project(base)
            changed = False
            for name, policy in draft.providers.items():
                if policy.credential != "deployment":
                    continue
                original = base.providers.get(name)
                if not original or original.base_url != policy.base_url.rstrip("/"):
                    raise ValueError("历史供应商与部署地址不一致，已停止迁移")
                # 地址信任与自定义头只能来自本地部署文件，不能由控制台或导入 JSON 指定。
                meta = {"trusted": not original.public_only, "headers": original.extra_headers}
                values = [version, name, original.base_url, original.api_key.get_secret_value(), meta]
                token = cipher().encrypt(json.dumps(values).encode())
                await db.execute("INSERT INTO provider_credentials VALUES(?,?,?)", (version, name, token))
                policy.credential = f"v{version}"
                count += 1
                changed = True
            candidate = await build(db, minimal, draft)
            if payload and changed:
                await db.execute(
                    "UPDATE config_versions SET payload=? WHERE version=?", (draft.model_dump_json(), version)
                )
            elif not payload and draft.providers:
                await db.execute(
                    "INSERT INTO config_versions VALUES(?,?,?,?,?)",
                    (version, draft.model_dump_json(), "migration", "从部署文件初始化", now_iso()),
                )
            if not rows or version == rows[-1][0]:
                await check_grants(db, candidate)
        if apply:
            await db.commit()
        else:
            await db.rollback()
        return count, keys


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    load_dotenv(".env")
    base = load_config()
    if args.apply and Path(base.database_url).is_file():
        await run_migrations(base.database_url)
    providers, keys = await migrate(base, apply=args.apply)
    print("已提交" if args.apply else "演练已回滚", "供应商版本凭据", providers, "业务密钥", keys)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:
        raise SystemExit(f"迁移失败（{type(exc).__name__}），请检查旧配置、数据库和主密钥") from None
