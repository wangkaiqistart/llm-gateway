"""覆盖供应商加密、发现、独立价格和能力路由。所有上游均由 MockTransport 替代。"""

import json

import httpx
import pytest
from cryptography.fernet import Fernet

from tests.conftest import gateway_client, make_config
from tests.test_management import ADMIN, CHAT, STATIC, upstream

ROOT = "/admin/config"
PATH = ROOT + "/runtime"
SECRET = "private-test-provider-key"
PROVIDER = dict(
    enabled=True,
    timeout_seconds=30,
    connect_timeout_seconds=3,
    credential="replace",
    base_url="https://1.1.1.1/v1",
)


async def test_provider_lifecycle(tmp_path, monkeypatch):
    db = tmp_path / "gw.db"
    config = make_config(db, admin_api_keys=["manager"])
    monkeypatch.setenv("GATEWAY_MASTER_KEY", Fernet.generate_key().decode())

    def handler(req):
        assert req.headers["authorization"] == "Bearer " + SECRET
        if req.method == "GET":
            assert req.url.path == "/v1/models"
            return httpx.Response(200, json={"data": [{"id": "primary-model"}, {"id": "another"}]})
        assert req.url.path == "/v1/chat/completions"
        return upstream(req)

    async with gateway_client(config, handler) as c:
        probe = {"name": "new", "provider": PROVIDER, "secret": SECRET}
        result = await c.post(ROOT + "/discover", headers=ADMIN, json=probe)
        assert result.json() == {"models": ["another", "primary-model"]}
        draft = (await c.get(PATH, headers=ADMIN)).json()["config"]
        draft["providers"]["new"] = PROVIDER
        draft["catalog"]["new"] = {"primary-model": {"price": {"input_per_million": 100}}, "another": {}}
        draft["models"]["new-chat"] = {"routes": [{"provider": "new", "model": "primary-model"}]}
        draft["default_model"] = "new-chat"
        payload = dict(config=draft, version=0, note="新增")
        assert (await c.put(PATH, headers=ADMIN, json=payload)).status_code == 422
        res = await c.put(PATH, headers=ADMIN, json={**payload, "secrets": {"new": SECRET}})
        assert res.status_code == 200
        assert SECRET.encode() not in db.read_bytes()
        for path in [PATH, ROOT + "/versions/1", ROOT + "/export", ROOT]:
            assert SECRET not in (await c.get(path, headers=ADMIN)).text
        export = (await c.get(ROOT + "/export", headers=ADMIN)).json()
        assert export["config"]["providers"]["new"]["credential"] == "replace"
        assert (await c.post(ROOT + "/import", headers=ADMIN, json=export)).status_code == 200
        assert (await c.get(PATH, headers=ADMIN)).json()["version"] == 1
        initial = (await c.get(ROOT + "/versions/0", headers=ADMIN)).json()
        assert (
            await c.put(PATH, headers=ADMIN, json=dict(config=initial, version=1, note="移除"))
        ).status_code == 200
        old = (await c.get(ROOT + "/versions/1", headers=ADMIN)).json()
        assert (
            await c.put(PATH, headers=ADMIN, json=dict(config=old, version=2, note="恢复"))
        ).status_code == 200
    async with gateway_client(config, handler) as c:
        models = (await c.get("/v1/models", headers=STATIC)).json()
        assert models["default_model"] == "new-chat"
        result = await c.post("/v1/chat/completions", headers=STATIC, json={"messages": CHAT["messages"]})
        assert result.status_code == 200
        row = (await c.get("/admin/usage", headers=ADMIN)).json()["data"][0]
        assert row["provider"] == "new" and row["cost_usd"] == 0.01
        old["providers"]["new"]["base_url"] = "https://8.8.8.8"
        assert (await c.post(ROOT + "/validate", headers=ADMIN, json=old)).status_code == 422
        monkeypatch.setenv("GATEWAY_MASTER_KEY", Fernet.generate_key().decode())
        assert (await c.get(ROOT + "/versions/1", headers=ADMIN)).status_code == 200
        assert (await c.post(ROOT + "/validate", headers=ADMIN, json=old)).status_code == 503


async def test_connection_boundaries(tmp_path, monkeypatch):
    config = make_config(tmp_path / "db", admin_api_keys=["manager"])
    monkeypatch.delenv("GATEWAY_MASTER_KEY", raising=False)

    def no_call(_):
        pytest.fail("无效凭据或地址不能发起网络请求")

    async with gateway_client(config, no_call) as c:

        async def probe(**kw):
            return await c.post(
                ROOT + "/discover", headers=ADMIN, json=dict(name="primary", provider={**PROVIDER, **kw})
            )

        assert (await probe()).status_code == 503
        assert (await probe(credential="deployment")).status_code == 422
        for url in [
            "http://127.0.0.1",
            "https://[::1]",
            "https://169.254.169.254",
            "https://user:pass@site.test",
            "https://example.org/?a=b",
            "https://localhost",
        ]:
            assert (await probe(credential="none", base_url=url)).status_code == 422
        assert (await probe(credential="v42")).status_code == 422
        assert (await c.post(ROOT + "/import", headers=STATIC, json={})).status_code == 401


async def test_model_capabilities_and_locked_route(tmp_path):
    config = make_config(tmp_path / "db", admin_api_keys=["manager"])
    calls = []

    def handler(req):
        calls.append(json.loads(req.content)["model"])
        return upstream(req)

    async with gateway_client(config, handler) as c:
        draft = (await c.get(PATH, headers=ADMIN)).json()["config"]
        spec = draft["catalog"]["primary"]["primary-model"]
        spec.update(capabilities=[], context_window=10, max_output_tokens=20)
        assert (await c.post(ROOT + "/validate", headers=ADMIN, json=draft)).status_code == 422
        spec["max_output_tokens"] = 5
        assert (
            await c.put(PATH, headers=ADMIN, json=dict(version=0, note="能力", config=draft))
        ).status_code == 200
        locked = "smart::primary::primary-model"
        for params in [
            dict(tools=[{}]),
            dict(stream=True),
            dict(temperature=0),
            dict(top_p=1),
            dict(response_format={"type": "json_object"}),
            dict(max_tokens=6),
            dict(
                messages=[{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "test"}}]}]
            ),
        ]:
            req = {**CHAT, **params}
            result = await c.post("/v1/chat/completions", headers=STATIC, json={**req, "model": locked})
            assert result.status_code == 422 and result.json()["error"]["code"] == "incompatible_model"
        assert not calls
        await c.post("/v1/chat/completions", headers=STATIC, json={**CHAT, "tools": [{}]})
        assert calls == ["fallback-model"]
        await c.post(
            "/v1/responses", headers=STATIC, json={"model": "smart", "input": "hi", "max_output_tokens": 8}
        )
        assert calls[-1] == "fallback-model"
        spec["enabled"] = False
        assert (
            await c.put(PATH, headers=ADMIN, json=dict(version=1, note="停用", config=draft))
        ).status_code == 200
        assert locked not in (await c.get("/v1/models", headers=STATIC)).text
        await c.post("/v1/chat/completions", headers=STATIC, json=CHAT)
        assert calls[-1] == "fallback-model"


async def test_published_model_probe(tmp_path):
    config = make_config(tmp_path / "db", admin_api_keys=["manager"])
    path = ROOT + "/test-model"
    calls = []

    def handler(req):
        data = json.loads(req.content)
        calls.append(data["model"])
        if data["model"] == "fallback-model":
            return httpx.Response(404, json={"error": {"message": SECRET}})
        if req.url.path == "/v1/responses":
            assert data["max_output_tokens"] == 20
            return httpx.Response(200, json={"output_text": "OK"})
        assert data["max_tokens"] == 32
        if len(calls) == 3:
            return httpx.Response(200, json={"choices": []})
        return upstream(req)

    async with gateway_client(config, handler) as c:
        data = dict(version=0, provider="primary", model="primary-model")
        assert (await c.post(path, json=data, headers=STATIC)).status_code == 401
        for key, value, code in [("version", 1, 409), ("model", "unknown", 422)]:
            assert (await c.post(path, json={**data, key: value}, headers=ADMIN)).status_code == code
        result = (await c.post(path, json=data, headers=ADMIN)).json()
        assert result["ok"] and result["latency_ms"] >= 0
        row = (await c.get("/admin/usage", headers=ADMIN)).json()["data"][0]
        assert row["request_id"] == result["request_id"] and row["cost_usd"] == 0.00012
        failed = await c.post(
            path, json=dict(version=0, provider="fallback", model="fallback-model"), headers=ADMIN
        )
        assert "404" in failed.json()["error"] and SECRET not in failed.text
        assert not (await c.post(path, json=data, headers=ADMIN)).json()["ok"]
        draft = (await c.get(PATH, headers=ADMIN)).json()["config"]
        draft["catalog"]["primary"]["resp"] = {"api": "responses", "max_output_tokens": 20}
        draft["catalog"]["primary"]["offline"] = {"enabled": False}
        draft["models"]["offline"] = {"routes": [{"provider": "primary", "model": "offline"}]}
        draft["default_model"] = "offline"
        assert (await c.post(ROOT + "/validate", headers=ADMIN, json=draft)).status_code == 422
        draft["default_model"] = "smart"
        assert (await c.put(PATH, json=dict(version=0, config=draft, note="测试"), headers=ADMIN)).is_success
        data.update(version=1, model="offline")
        assert (await c.post(path, json=data, headers=ADMIN)).status_code == 422
        data.update(model="resp")
        assert (await c.post(path, json=data, headers=ADMIN)).json()["ok"]
        assert calls == ["primary-model", "fallback-model", "primary-model", "resp"]
