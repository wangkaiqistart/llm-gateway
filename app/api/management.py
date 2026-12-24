"""管理接口需要独立管理员身份。停用可恢复，撤销和轮换保留历史指纹。"""

from __future__ import annotations

import json
import secrets
import sqlite3
from datetime import datetime, timezone
from typing import Annotated, Literal

import aiosqlite
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import GatewayError
from app.core.security import authenticate_admin
from app.services.access import digest, now_iso


async def administrator(request: Request, identity: Annotated[str, Depends(authenticate_admin)]) -> str:
    if not any(k.get_secret_value() for k in request.app.state.config.admin_api_keys):
        raise GatewayError("请先配置独立管理密钥", status_code=403)
    return identity


router = APIRouter(prefix="/admin", dependencies=[Depends(administrator)])


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)
    name: str = Field(min_length=1, max_length=80)


class Application(Fields):
    enabled: bool = True
    description: str = Field(default="", max_length=300)
    models: list[str] = Field(default_factory=list)
    rpm: int | None = Field(default=None, ge=1, le=1000000)
    monthly_budget: float | None = Field(default=None, gt=0)


class KeySpec(Fields):
    app_id: int
    expires_at: datetime | None = None


@router.get("/apps")
async def applications(request: Request):
    async with aiosqlite.connect(request.app.state.config.database_url) as db:
        db.row_factory = aiosqlite.Row
        rows = await db.execute_fetchall(
            """
            SELECT a.*, COUNT(DISTINCT CASE WHEN k.revoked_at IS NULL THEN k.fingerprint END) key_count,
                COUNT(u.request_id) requests, COALESCE(SUM(u.cost_usd),0) cost
            FROM applications a LEFT JOIN managed_keys k ON k.app_id=a.id
            LEFT JOIN usage_events u ON u.api_key_hash=k.fingerprint AND u.created_at>=?
            GROUP BY a.id ORDER BY a.id DESC""",
            (now_iso()[:7] + "-01",),
        )
        return [{**dict(r), "models": json.loads(r["models"]), "enabled": bool(r["enabled"])} for r in rows]


@router.post("/apps", status_code=201)
async def create_app_record(request: Request, payload: Application):
    async with request.app.state.publish_lock:
        return await save_app(request, payload, None)


@router.put("/apps/{app_id}")
async def update_app(request: Request, app_id: int, payload: Application):
    async with request.app.state.publish_lock:
        return await save_app(request, payload, app_id)


async def save_app(request: Request, payload: Application, app_id: int | None):
    if set(payload.models) - request.app.state.config.models.keys():
        raise GatewayError("授权列表包含未知模型别名", status_code=422)
    args = (
        payload.name,
        payload.description,
        payload.enabled,
        json.dumps(payload.models),
        payload.rpm,
        payload.monthly_budget,
    )
    async with aiosqlite.connect(request.app.state.config.database_url) as db:
        try:
            if app_id is None:
                cur = await db.execute(
                    """INSERT INTO applications
                    (name,description,enabled,models,rpm,monthly_budget,created_at) VALUES(?,?,?,?,?,?,?)""",
                    (*args, now_iso()),
                )
                app_id = cur.lastrowid
            else:
                cur = await db.execute(
                    """UPDATE applications SET name=?,description=?,enabled=?,models=?,
                    rpm=?,monthly_budget=? WHERE id=?""",
                    (*args, app_id),
                )
                if not cur.rowcount:
                    raise GatewayError("未找到应用", status_code=404)
            await db.commit()
        except sqlite3.IntegrityError as exc:
            raise GatewayError("应用名称已存在", status_code=409) from exc
        return {"id": app_id}


@router.get("/keys")
async def keys(request: Request):
    async with aiosqlite.connect(request.app.state.config.database_url) as db:
        db.row_factory = aiosqlite.Row
        rows = await db.execute_fetchall("""SELECT fingerprint,app_id,name,enabled,created_at,expires_at,
            revoked_at,last_used_at FROM managed_keys ORDER BY created_at DESC""")
        return [{**dict(r), "enabled": bool(r["enabled"])} for r in rows]


async def issue(db: aiosqlite.Connection, app_id: int, name: str, expires: str | None):
    if expires and expires <= now_iso():
        raise GatewayError("有效期必须晚于当前时间", status_code=422)
    secret = "sk-gw-" + secrets.token_urlsafe(32)
    hashed = digest(secret)
    cur = await db.execute(
        """INSERT INTO managed_keys(fingerprint,digest,app_id,name,created_at,expires_at)
        SELECT ?,?,id,?,?,? FROM applications WHERE id=? AND enabled""",
        (hashed[:16], hashed, name, now_iso(), expires, app_id),
    )
    if not cur.rowcount:
        raise GatewayError("应用不存在或已停用", status_code=409)
    await db.commit()
    return JSONResponse(
        {"fingerprint": hashed[:16], "key": secret}, status_code=201, headers={"Cache-Control": "no-store"}
    )


@router.post("/keys")
async def create_key(request: Request, payload: KeySpec):
    if payload.expires_at and not payload.expires_at.tzinfo:
        raise GatewayError("有效期必须包含时区", status_code=422)
    expires = payload.expires_at.astimezone(timezone.utc).isoformat() if payload.expires_at else None
    async with aiosqlite.connect(request.app.state.config.database_url) as db:
        return await issue(db, payload.app_id, payload.name, expires)


@router.post("/keys/{fingerprint}/{action}")
async def change_key(
    request: Request, fingerprint: str, action: Literal["enable", "disable", "revoke", "rotate"]
):
    async with aiosqlite.connect(request.app.state.config.database_url) as db:
        await db.execute("BEGIN IMMEDIATE")
        row = await (
            await db.execute(
                """SELECT app_id,name,expires_at,enabled FROM managed_keys
            WHERE fingerprint=? AND revoked_at IS NULL""",
                (fingerprint,),
            )
        ).fetchone()
        if not row:
            raise GatewayError("密钥不存在或已撤销", status_code=409)
        if action in ("revoke", "rotate"):
            await db.execute(
                "UPDATE managed_keys SET enabled=0,revoked_at=? WHERE fingerprint=?", (now_iso(), fingerprint)
            )
            if action == "rotate":
                if not row[3]:
                    raise GatewayError("停用的密钥不能轮换", status_code=409)
                return await issue(db, row[0], row[1], row[2])
        else:
            await db.execute(
                "UPDATE managed_keys SET enabled=? WHERE fingerprint=?", (action == "enable", fingerprint)
            )
        await db.commit()
        return {"fingerprint": fingerprint}
