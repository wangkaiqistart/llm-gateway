# ============================================================================
# /admin/session 会话端点测试（specs/002-console-react US1，契约见
# specs/002-console-react/contracts/session-api.md）。
#
# 零真实网络（宪法 VI）：沿用 conftest 的 gateway_client（ASGITransport +
# MockTransport）；httpx 客户端会把响应的 Set-Cookie 存进 cookie jar，
# 后续请求自动携带——正好模拟浏览器的会话 Cookie 行为。
# ============================================================================

from __future__ import annotations

import asyncio

import httpx
import pytest
from pydantic import ValidationError

from app.config import GatewayConfig
from tests.conftest import gateway_client, make_config

ADMIN_KEY = "gw-admin-test-key-1"

# 伪造上游：会话测试不真正调上游，返回一个占位成功响应即可
def _ok_upstream(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"id": "x", "choices": [{"message": {"content": "hi"}}], "usage": {}})


def _config(database, **overrides) -> GatewayConfig:
    return make_config(database, admin_api_keys=[ADMIN_KEY], **overrides)


# ---------- 端点 1：登录 ----------


async def test_login_success_sets_secure_cookie(tmp_path):
    async with gateway_client(_config(tmp_path / "db.sqlite"), _ok_upstream) as client:
        res = await client.post("/admin/session", json={"key": ADMIN_KEY})
        assert res.status_code == 200
        body = res.json()
        assert body["name"] == "管理员"
        assert body["role"] == "admin"
        # Cookie 属性断言（FR-001 / 契约端点 1）
        cookie_header = "; ".join(res.headers.get_list("set-cookie"))
        assert "gw_admin_session=" in cookie_header
        assert "HttpOnly" in cookie_header
        assert "samesite=strict" in cookie_header.lower()
        assert "Path=/" in cookie_header
        assert "Max-Age=86400" in cookie_header  # 默认 TTL


async def test_login_wrong_key_returns_401_openai_style(tmp_path):
    async with gateway_client(_config(tmp_path / "db.sqlite"), _ok_upstream) as client:
        res = await client.post("/admin/session", json={"key": "totally-wrong-key"})
        assert res.status_code == 401
        assert res.json()["error"]["code"] == "invalid_admin_api_key"


async def test_login_missing_key_returns_422(tmp_path):
    async with gateway_client(_config(tmp_path / "db.sqlite"), _ok_upstream) as client:
        res = await client.post("/admin/session", json={})
        assert res.status_code == 422


# ---------- 端点 2：探活 ----------


async def test_whoami_with_valid_cookie(tmp_path):
    async with gateway_client(_config(tmp_path / "db.sqlite"), _ok_upstream) as client:
        await client.post("/admin/session", json={"key": ADMIN_KEY})
        res = await client.get("/admin/session")
        assert res.status_code == 200
        # 指纹 = 登录密钥的 SHA-256 前 16 位（契约端点 2）
        import hashlib

        expected = hashlib.sha256(ADMIN_KEY.encode()).hexdigest()[:16]
        assert res.json()["fingerprint"] == expected


async def test_whoami_without_cookie_returns_401(tmp_path):
    async with gateway_client(_config(tmp_path / "db.sqlite"), _ok_upstream) as client:
        # 登录建立会话后立刻手工清掉 cookie jar，模拟无 Cookie 访问
        await client.post("/admin/session", json={"key": ADMIN_KEY})
        client.cookies.clear()
        res = await client.get("/admin/session")
        assert res.status_code == 401
        assert res.json()["error"]["code"] == "session_invalid"


# ---------- 端点 3：登出 ----------


async def test_logout_destroys_session_and_clears_cookie(tmp_path):
    async with gateway_client(_config(tmp_path / "db.sqlite"), _ok_upstream) as client:
        await client.post("/admin/session", json={"key": ADMIN_KEY})
        res = await client.delete("/admin/session")
        assert res.status_code == 204
        # 清除 Cookie 的属性断言（契约端点 3：Max-Age=0）
        cookie_header = "; ".join(res.headers.get_list("set-cookie"))
        assert "Max-Age=0" in cookie_header
        # 登出后再探活：401
        assert (await client.get("/admin/session")).status_code == 401


async def test_logout_idempotent_with_invalid_cookie(tmp_path):
    async with gateway_client(_config(tmp_path / "db.sqlite"), _ok_upstream) as client:
        # 从未登录直接 DELETE：幂等 204
        res = await client.delete("/admin/session")
        assert res.status_code == 204


# ---------- 双通道（FR-005 / SC-010）----------


async def test_cookie_channel_works_on_existing_admin_endpoints(tmp_path):
    """凭会话 Cookie 调既有 GET /admin/routes 应当 200（header 缺失时走 Cookie）"""
    async with gateway_client(_config(tmp_path / "db.sqlite"), _ok_upstream) as client:
        await client.post("/admin/session", json={"key": ADMIN_KEY})
        # 清空 jar 再塞入纯 Cookie（确保不带 Authorization）
        token = None
        for cookie in client.cookies.jar:
            if cookie.name == "gw_admin_session":
                token = cookie.value
        client.cookies.clear()
        res = await client.get(
            "/admin/routes", headers={"Cookie": f"gw_admin_session={token}"}
        )
        assert res.status_code == 200


async def test_header_channel_still_works_after_session_system(tmp_path):
    """既有 header 通道零破坏（SC-010）：Bearer 与 x-api-key 都能过"""
    async with gateway_client(_config(tmp_path / "db.sqlite"), _ok_upstream) as client:
        res = await client.get("/admin/routes", headers={"Authorization": f"Bearer {ADMIN_KEY}"})
        assert res.status_code == 200
        res = await client.get("/admin/routes", headers={"x-api-key": ADMIN_KEY})
        assert res.status_code == 200


# ---------- 登录限速（FR-006 / SC-001）----------


async def test_login_rate_limited_after_burst(tmp_path):
    config = _config(
        tmp_path / "db.sqlite",
        console={"login_rate_per_minute": 3, "session_ttl_seconds": 3600},
    )
    async with gateway_client(config, _ok_upstream) as client:
        # 容量 3：前 3 次（无论对错）放行
        for _ in range(3):
            await client.post("/admin/session", json={"key": "wrong-key"})
        # 第 4 次起 429——即使密钥正确也被拒（防爆破语义）
        res = await client.post("/admin/session", json={"key": ADMIN_KEY})
        assert res.status_code == 429
        body = res.json()
        # 限速错误复用既有通用码（rate_limit_exceeded）；专用码属过度设计
        assert body["error"]["code"] == "rate_limit_exceeded"
        # 窗口恢复：速率 = 3/分钟 → 20 秒后补回 1 个令牌。测试不等真实时间，
        # 直接断言错误类型正确即可（恢复行为由令牌桶算法保证，retention 测试同思路）
        await asyncio.sleep(0)  # 显式标记：不做真实等待


# ---------- 开发模式（FR-008）----------


async def test_dev_mode_login_without_admin_keys(tmp_path):
    """admin_api_keys 为空且非 production：登录直接放行签发（与网关侧开发模式语义一致）"""
    config = make_config(tmp_path / "db.sqlite")  # 不设 admin_api_keys
    async with gateway_client(config, _ok_upstream) as client:
        res = await client.post("/admin/session", json={"key": "anything"})
        assert res.status_code == 200
        assert res.json()["role"] == "admin"


# ---------- 会话过期（FR-002 / FR-004）----------


async def test_expired_session_rejected(tmp_path):
    """TTL 极短（60 秒下限）——直接操作 store 模拟过期，验证 validate 的惰性回收"""
    config = _config(tmp_path / "db.sqlite")
    async with gateway_client(config, _ok_upstream):
        # 本用例不经过 HTTP 层，只做 store 单元级验证；
        # 这里借 login 端点拿 token，再用 client 的 jar 之外的方式验证过于绕；
        # 改为直接构造 store 单元级验证（端点层的 401 已由 whoami 无 Cookie 测试覆盖）
        from app.core.session import AdminSessionStore

        store = AdminSessionStore(ttl_seconds=60)
        token, _ = store.sign_in("fp123")
        assert store.validate(token) == "fp123"
        # 手工把过期时间拨到过去，模拟时间流逝
        fingerprint, _ = store._sessions[token]
        store._sessions[token] = (fingerprint, 0.0)
        assert store.validate(token) is None
        # 过期项已被惰性移除
        assert token not in store._sessions


# ---------- 配置校验（T012 / 宪法 III fail-fast）----------


def test_console_config_rejects_invalid_values():
    # session_ttl_seconds < 60 拒绝
    with pytest.raises(ValidationError):
        GatewayConfig.model_validate(
            {
                "providers": {"p": {"base_url": "https://p.test"}},
                "models": {"m": {"strategy": "priority", "routes": [{"provider": "p", "model": "x"}]}},
                "console": {"session_ttl_seconds": 59},
            }
        )
    # login_rate_per_minute < 1 拒绝
    with pytest.raises(ValidationError):
        GatewayConfig.model_validate(
            {
                "providers": {"p": {"base_url": "https://p.test"}},
                "models": {"m": {"strategy": "priority", "routes": [{"provider": "p", "model": "x"}]}},
                "console": {"login_rate_per_minute": 0},
            }
        )


async def test_admin_session_cookie_works_on_business_endpoints(tmp_path):
    """specs/003：管理会话 Cookie 可通过业务鉴权（控制台 Prompt 页管理通道）"""
    async with gateway_client(_config(tmp_path / "db.sqlite"), _ok_upstream) as client:
        await client.post("/admin/session", json={"key": ADMIN_KEY})
        # 业务 Key 为 test-key；用 admin 会话 Cookie（无业务 Key 头）调用 /v1/prompts
        res = await client.get("/v1/prompts")
        assert res.status_code == 200
        # 无效 Cookie 仍然 401
        client.cookies.clear()
        client.cookies.set("gw_admin_session", "bogus-token")
        res = await client.get("/v1/prompts")
        assert res.status_code == 401
