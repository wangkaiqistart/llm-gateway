"""托管密钥的业务鉴权和应用级约束。只保存完整摘要，短指纹用于关联原有账本。"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

import aiosqlite
from fastapi import Request

from app.core.errors import GatewayError


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


async def managed_identity(request: Request, supplied: str) -> str:
    state = request.app.state
    now = now_iso()
    async with aiosqlite.connect(state.config.database_url) as db:
        db.row_factory = aiosqlite.Row
        row = await (
            await db.execute(
                """
            SELECT k.fingerprint,a.id,a.models,a.rpm,a.monthly_budget FROM managed_keys k
            JOIN applications a ON a.id=k.app_id WHERE k.digest=? AND k.enabled AND a.enabled
            AND k.revoked_at IS NULL AND (k.expires_at IS NULL OR k.expires_at>?)
        """,
                (digest(supplied), now),
            )
        ).fetchone()
        if not row:
            raise GatewayError("密钥无效、已停用或过期", status_code=401, code="invalid_api_key")
        if request.url.path not in ("/v1/chat/completions", "/v1/responses", "/v1/models"):
            raise GatewayError("应用密钥仅可访问模型接口", status_code=403)
        request.state.allowed_models = json.loads(row["models"])
        if request.url.path != "/v1/models":
            if row["monthly_budget"] is not None:
                spent = await (
                    await db.execute(
                        """
                    SELECT COALESCE(SUM(u.cost_usd),0) FROM usage_events u
                    JOIN managed_keys k ON k.fingerprint=u.api_key_hash
                    WHERE k.app_id=? AND u.created_at>=?
                """,
                        (row["id"], now[:7] + "-01"),
                    )
                ).fetchone()
                if spent and spent[0] >= row["monthly_budget"]:
                    raise GatewayError("应用本月预算已用尽", status_code=429, code="budget_exceeded")
            if row["rpm"]:
                await state.app_limiter.check(str(row["id"]), rpm=row["rpm"])
        await db.execute(
            "UPDATE managed_keys SET last_used_at=? WHERE fingerprint=?", (now, row["fingerprint"])
        )
        await db.commit()
        return row["fingerprint"]


def check_model(request: Request, model: str) -> None:
    allowed = getattr(request.state, "allowed_models", None)
    alias = model if model in request.app.state.config.models else model.split("::", 1)[0]
    if allowed and alias not in allowed:
        raise GatewayError("应用未获此模型授权", status_code=403, code="model_forbidden")
