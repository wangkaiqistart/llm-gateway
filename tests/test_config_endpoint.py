# ============================================================================
# GET /admin/config 只读配置端点测试（specs/003 US6）。
# 脱敏是硬约束（宪法 V / SC-003）：以已知明文密钥字面量检索响应零命中。
# ============================================================================

from __future__ import annotations

import httpx

from app.config import GatewayConfig
from tests.conftest import gateway_client, make_config

ADMIN_KEY = "gw-admin-test-key-1"
SECRET_PLAINTEXTS = ["test-key", "upstream-a", "upstream-b", ADMIN_KEY]


def _ok_upstream(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"id": "x", "choices": [{"message": {"content": "hi"}}], "usage": {}})


def _config(path) -> GatewayConfig:
    return make_config(path, admin_api_keys=[ADMIN_KEY])


async def test_config_endpoint_shape(tmp_path):
    async with gateway_client(_config(tmp_path / "db.sqlite"), _ok_upstream) as client:
        res = await client.get("/admin/config", headers={"Authorization": f"Bearer {ADMIN_KEY}"})
        assert res.status_code == 200
        body = res.json()
        # 白名单段齐全（contracts/config-api.md）
        for section in ("service_name", "environment", "providers", "models", "pricing", "console"):
            assert section in body, f"缺配置段：{section}"
        # 密钥只报数量
        assert body["api_key_count"] == 1
        assert body["admin_api_key_count"] == 1


async def test_config_no_plaintext_secrets(tmp_path):
    """SC-003：响应全文以任何已配置明文密钥检索零命中"""
    async with gateway_client(_config(tmp_path / "db.sqlite"), _ok_upstream) as client:
        res = await client.get("/admin/config", headers={"Authorization": f"Bearer {ADMIN_KEY}"})
        text = res.text
        for secret in SECRET_PLAINTEXTS:
            assert secret not in text, f"配置响应泄漏明文密钥：{secret}"
        # api_key_masked 形态：空串或 ***+尾4位
        for provider in res.json()["providers"].values():
            masked = provider["api_key_masked"]
            assert masked == "" or (masked.startswith("***") and len(masked) <= 7), masked


async def test_config_requires_admin(tmp_path):
    async with gateway_client(_config(tmp_path / "db.sqlite"), _ok_upstream) as client:
        # 业务 Key 不是管理 Key
        res = await client.get("/admin/config", headers={"Authorization": "Bearer test-key"})
        assert res.status_code == 401
        # 无鉴权
        assert (await client.get("/admin/config")).status_code == 401


async def test_config_cookie_channel(tmp_path):
    """会话 Cookie 通道可用（specs/002 双通道延续）"""
    async with gateway_client(_config(tmp_path / "db.sqlite"), _ok_upstream) as client:
        await client.post("/admin/session", json={"key": ADMIN_KEY})
        res = await client.get("/admin/config")
        assert res.status_code == 200
