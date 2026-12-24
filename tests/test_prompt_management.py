# ============================================================================
# Prompt 激活与归档端点测试（specs/003 US1，契约见
# specs/003 contracts/prompt-management-api.md 行为矩阵）。
# 零真实网络（宪法 VI）：沿用 conftest 的 gateway_client。
# ============================================================================

from __future__ import annotations

import httpx

from tests.conftest import gateway_client, make_config

ADMIN_HEADERS = {"x-api-key": "gw-admin-test-key-1"}


def _cfg(path):
    """带独立管理密钥的测试配置（usage 查询用）"""
    return make_config(path, admin_api_keys=["gw-admin-test-key-1"])

AUTH = {"Authorization": "Bearer test-key"}


def _ok_upstream(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "x",
            "choices": [{"message": {"content": "hi"}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2},
        },
    )


async def _make_versions(client: httpx.AsyncClient, prompt_id: str, count: int = 3) -> None:
    for i in range(1, count + 1):
        res = await client.post(
            "/v1/prompts",
            headers=ADMIN_HEADERS,
            json={
                "id": prompt_id,
                "name": "演示模板",
                "role": "system",
                "content": f"版本{i}的内容 {{{{ lang }}}}",
            },
        )
        assert res.status_code == 201, res.text


# ---------- 激活（FR-001）----------


async def test_activate_switches_active_version(tmp_path):
    async with gateway_client(_cfg(tmp_path / "db.sqlite"), _ok_upstream) as client:
        await _make_versions(client, "tpl-a")
        # v3 是最后创建的激活版本；激活回 v1
        res = await client.post("/v1/prompts/tpl-a/activate", headers=ADMIN_HEADERS, json={"version": 1})
        assert res.status_code == 200
        body = res.json()
        assert body["version"] == 1 and body["is_active"] is True
        # v3 不再激活
        v3 = await client.get("/v1/prompts/tpl-a?version=3", headers=ADMIN_HEADERS)
        assert v3.json()["is_active"] is False
        # v1 渲染生效（SC-001：请求拿到的内容是 v1）
        rendered = await client.post(
            "/v1/prompts/tpl-a/render", headers=ADMIN_HEADERS, json={"variables": {"lang": "Python"}}
        )
        assert "版本1" in rendered.json()["content"]


async def test_activate_idempotent(tmp_path):
    async with gateway_client(_cfg(tmp_path / "db.sqlite"), _ok_upstream) as client:
        await _make_versions(client, "tpl-b")
        for _ in range(2):
            res = await client.post("/v1/prompts/tpl-b/activate", headers=ADMIN_HEADERS, json={"version": 2})
            assert res.status_code == 200
            assert res.json()["is_active"] is True


async def test_activate_missing_version_404(tmp_path):
    async with gateway_client(_cfg(tmp_path / "db.sqlite"), _ok_upstream) as client:
        await _make_versions(client, "tpl-c")
        res = await client.post("/v1/prompts/tpl-c/activate", headers=ADMIN_HEADERS, json={"version": 99})
        assert res.status_code == 404
        assert res.json()["error"]["code"] == "prompt_not_found"
        # 激活状态不变（v3 仍激活）
        active = await client.get("/v1/prompts/tpl-c", headers=ADMIN_HEADERS)
        assert active.json()["version"] == 3


async def test_activate_missing_template_404(tmp_path):
    async with gateway_client(_cfg(tmp_path / "db.sqlite"), _ok_upstream) as client:
        res = await client.post("/v1/prompts/nope/activate", headers=ADMIN_HEADERS, json={"version": 1})
        assert res.status_code == 404


# ---------- 归档（FR-002 / FR-003）----------


async def test_archive_hides_from_list_but_gettable(tmp_path):
    async with gateway_client(_cfg(tmp_path / "db.sqlite"), _ok_upstream) as client:
        await _make_versions(client, "tpl-d")
        res = await client.delete("/v1/prompts/tpl-d", headers=ADMIN_HEADERS)
        assert res.status_code == 204
        # 幂等
        assert (await client.delete("/v1/prompts/tpl-d", headers=ADMIN_HEADERS)).status_code == 204
        # 列表不含
        listing = await client.get("/v1/prompts", headers=ADMIN_HEADERS)
        assert all(p["id"] != "tpl-d" for p in listing.json())
        # 按 ID 可查且标记归档
        got = await client.get("/v1/prompts/tpl-d", headers=ADMIN_HEADERS)
        assert got.status_code == 200
        assert got.json()["archived"] is True


async def test_archive_rejects_new_versions(tmp_path):
    async with gateway_client(_cfg(tmp_path / "db.sqlite"), _ok_upstream) as client:
        await _make_versions(client, "tpl-e")
        await client.delete("/v1/prompts/tpl-e", headers=ADMIN_HEADERS)
        res = await client.post(
            "/v1/prompts",
            headers=ADMIN_HEADERS,
            json={"id": "tpl-e", "name": "x", "role": "system", "content": "v"},
        )
        assert res.status_code == 422
        assert res.json()["error"]["code"] == "prompt_archived"
        # 激活也被拒绝（行为矩阵最后一行）
        res = await client.post("/v1/prompts/tpl-e/activate", headers=ADMIN_HEADERS, json={"version": 1})
        assert res.status_code == 422
        assert res.json()["error"]["code"] == "prompt_archived"


async def test_archived_prompt_reference_rejected_with_hint(tmp_path):
    """SC-007：请求 gateway_prompt 引用归档模板 → 404 且 message 含 archived"""
    async with gateway_client(_cfg(tmp_path / "db.sqlite"), _ok_upstream) as client:
        await _make_versions(client, "tpl-f")
        await client.delete("/v1/prompts/tpl-f", headers=ADMIN_HEADERS)
        res = await client.post(
            "/v1/chat/completions",
            headers=AUTH,
            json={
                "model": "smart",
                "messages": [{"role": "user", "content": "hi"}],
                "gateway_prompt": {"id": "tpl-f", "variables": {"lang": "Python"}},
            },
        )
        assert res.status_code == 404
        err = res.json()["error"]
        assert "archived" in err["message"]
        assert "tpl-f" in err["message"]


async def test_archive_preserves_usage_linkage(tmp_path):
    """SC-002：归档前发过引用该模板的请求 → usage_events 关联仍可查"""
    async with gateway_client(_cfg(tmp_path / "db.sqlite"), _ok_upstream) as client:
        await _make_versions(client, "tpl-g", count=1)
        # 发一个带模板引用的请求（记账含 prompt_id/prompt_version）
        await client.post(
            "/v1/chat/completions",
            headers=AUTH,
            json={
                "model": "smart",
                "messages": [{"role": "user", "content": "hi"}],
                "gateway_prompt": {"id": "tpl-g", "variables": {"lang": "Python"}},
            },
        )
        await client.delete("/v1/prompts/tpl-g", headers=ADMIN_HEADERS)
        # 用量记录的关联字段仍可查（经 admin usage 端点）
        usage = await client.get(
            "/admin/usage?limit=10", headers={"Authorization": "Bearer gw-admin-test-key-1"}
        )
        rows = usage.json()["data"]
        linked = [r for r in rows if r.get("prompt_id") == "tpl-g"]
        assert linked, "归档后应仍能从用量记录查到模板关联"
        assert linked[0]["prompt_version"] == 1
