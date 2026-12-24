"""隔离 SQLite 和模拟上游，验证真实管理接口及业务调用的联动。"""

import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx

from tests.conftest import gateway_client, make_config

ADMIN = {"Authorization": "Bearer manager"}
STATIC = {"Authorization": "Bearer test-key"}
CHAT = {"model": "smart", "messages": [{"role": "user", "content": "hello"}]}


def upstream(request):
    return httpx.Response(
        200,
        json={
            "model": json.loads(request.content)["model"],
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10},
        },
    )


async def test_key_lifecycle(tmp_path):
    db = tmp_path / "test.db"
    config = make_config(db, admin_api_keys=["manager"], api_keys=[])
    config.models["other"] = config.models["smart"]
    async with gateway_client(config, upstream) as c:
        for path in ["apps", "keys", "config/runtime"]:
            assert (await c.get("/admin/" + path, headers=STATIC)).status_code == 401
        app = {"name": "测试应用", "models": ["smart"], "monthly_budget": 0.0001}
        created = await c.post("/admin/apps", headers=ADMIN, json=app)
        assert created.status_code == 201
        assert (await c.post("/admin/apps", headers=ADMIN, json=app)).status_code == 409
        assert (await c.put("/admin/apps/1", headers=ADMIN, json={**app, "models": ["x"]})).status_code == 422
        spec = {"app_id": 1, "name": "测试密钥"}
        expired = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        assert (
            await c.post("/admin/keys", headers=ADMIN, json={**spec, "expires_at": expired})
        ).status_code == 422
        issued = await c.post("/admin/keys", headers=ADMIN, json=spec)
        assert issued.status_code == 201 and issued.headers["cache-control"] == "no-store"
        key = issued.json()["key"]
        path = "/admin/keys/" + issued.json()["fingerprint"]
        assert key.encode() not in db.read_bytes()
        headers = {"x-api-key": key}
        models = (await c.get("/v1/models", headers=headers)).json()["data"]
        assert {m["gateway_alias"] for m in models} == {"smart"}
        assert (await c.get("/v1/prompts", headers=headers)).status_code == 403
        for endpoint in ["chat/completions", "responses"]:
            body = {**CHAT, "model": "other::primary::primary-model", "input": "hello", "stream": True}
            assert (await c.post("/v1/" + endpoint, headers=headers, json=body)).status_code == 403
        assert (await c.post("/v1/chat/completions", headers=headers, json=CHAT)).status_code == 200
        assert (await c.post("/v1/chat/completions", headers=headers, json=CHAT)).status_code == 429
        rows = await c.get("/admin/keys", headers=ADMIN)
        assert key not in rows.text and "digest" not in rows.text and rows.json()[0]["last_used_at"]
        assert (await c.get("/admin/apps", headers=ADMIN)).json()[0]["requests"] == 1
        for enabled in [False, True]:
            await c.put("/admin/apps/1", headers=ADMIN, json={**app, "enabled": enabled})
            assert (await c.get("/v1/models", headers=headers)).status_code == (200 if enabled else 401)
            if not enabled:
                assert (await c.post(path + "/rotate", headers=ADMIN)).status_code == 409
        await c.post(path + "/disable", headers=ADMIN)
        assert (await c.get("/v1/models", headers=headers)).status_code == 401
        await c.post(path + "/enable", headers=ADMIN)
        replacement = await c.post(path + "/rotate", headers=ADMIN)
        assert replacement.status_code == 201
        assert (await c.get("/v1/models", headers=headers)).status_code == 401
        headers = {"Authorization": "Bearer " + replacement.json()["key"]}
        assert (await c.post("/v1/chat/completions", headers=headers, json=CHAT)).status_code == 429
        await c.put("/admin/apps/1", headers=ADMIN, json={"name": "应用", "rpm": 1})
        assert (await c.post("/v1/chat/completions", headers=headers, json=CHAT)).status_code == 200
        assert (await c.post("/v1/chat/completions", headers=headers, json=CHAT)).status_code == 429
        new = "/admin/keys/" + replacement.json()["fingerprint"]
        assert (await c.post(new + "/revoke", headers=ADMIN)).status_code == 200
        assert (await c.post(new + "/enable", headers=ADMIN)).status_code == 409
        assert (await c.get("/v1/models", headers=headers)).status_code == 401
        assert (await c.get("/v1/models", headers=STATIC)).status_code == 401


async def test_publish_validate_conflict_restart_rollback(tmp_path):
    db = tmp_path / "test.db"
    config = make_config(db, admin_api_keys=["manager"])
    path = "/admin/config/runtime"
    async with gateway_client(config, upstream) as c:
        initial = await c.get(path, headers=ADMIN)
        assert initial.json()["version"] == 0 and "upstream-a" not in initial.text
        draft = initial.json()["config"]
        draft["providers"]["primary"]["enabled"] = False
        draft["pricing"]["fallback-model"]["input_per_million"] = 50
        publish = {"version": 0, "note": "切换供应商", "config": draft}
        assert (await c.post("/admin/config/validate", headers=ADMIN, json=draft)).status_code == 200
        assert (await c.post("/v1/chat/completions", headers=STATIC, json=CHAT)).json()[
            "model"
        ] == "primary-model"
        results = await asyncio.gather(*(c.put(path, headers=ADMIN, json=publish) for _ in range(2)))
        assert sorted(r.status_code for r in results) == [200, 409]
        assert (await c.post("/v1/chat/completions", headers=STATIC, json=CHAT)).json()[
            "model"
        ] == "fallback-model"
        assert (await c.get("/admin/usage", headers=ADMIN)).json()["data"][0]["cost_usd"] == 0.00504
        assert b"upstream-a" not in db.read_bytes()
    async with gateway_client(config, upstream) as c:
        current = (await c.get(path, headers=ADMIN)).json()
        assert current["version"] == 1 and current["history"][0]["note"] == "切换供应商"
        assert (await c.get("/admin/config/versions/1", headers=ADMIN)).json() == draft
        publish["version"] = 1
        draft["providers"]["fallback"]["enabled"] = False
        assert (await c.put(path, headers=ADMIN, json=publish)).status_code == 422
        draft["providers"]["primary"]["api_key"] = "never-return-this"
        bad = await c.put(path, headers=ADMIN, json=publish)
        assert bad.status_code == 422 and "never-return-this" not in bad.text
        assert (await c.post("/v1/chat/completions", headers=STATIC, json=CHAT)).json()[
            "model"
        ] == "fallback-model"
        base = (await c.get("/admin/config/versions/0", headers=ADMIN)).json()
        rollback = await c.put(path, headers=ADMIN, json={"version": 1, "note": "恢复", "config": base})
        assert rollback.json()["version"] == 2
        assert (await c.post("/v1/chat/completions", headers=STATIC, json=CHAT)).json()[
            "model"
        ] == "primary-model"


async def test_deployment_disabled_alias_and_application_grants(tmp_path):
    config = make_config(tmp_path / "test.db", admin_api_keys=["manager"])
    config.providers["fallback"].enabled = False
    offline = config.models["smart"].model_copy(deep=True)
    offline.routes = offline.routes[1:]
    config.models["offline"] = offline
    async with gateway_client(config, upstream) as c:
        draft = (await c.get("/admin/config/runtime", headers=ADMIN)).json()["config"]
        draft["retry"]["max_attempts_per_route"] = 3

        async def validate():
            return (await c.post("/admin/config/validate", headers=ADMIN, json=draft)).status_code

        assert await validate() == 200
        draft["models"]["bad"] = draft["models"]["offline"]
        assert await validate() == 422
        del draft["models"]["bad"]
        await c.post("/admin/apps", headers=ADMIN, json={"name": "业务", "models": ["offline"]})
        del draft["models"]["offline"]
        assert await validate() == 409
        result = await c.put(
            "/admin/config/runtime", headers=ADMIN, json={"config": draft, "note": "test", "version": 0}
        )
        assert result.status_code == 409


async def test_managed_keys_require_separate_admin_and_disable_anonymous(tmp_path):
    db = tmp_path / "test.db"
    async with gateway_client(make_config(db,admin_api_keys=[],api_keys=[]), upstream) as c:
        assert (await c.get("/admin/apps", headers=STATIC)).status_code == 503
    async with gateway_client(make_config(db, api_keys=[], admin_api_keys=["manager"]), upstream) as c:
        assert (await c.get("/v1/models")).status_code == 401
        await c.post("/admin/apps", headers=ADMIN, json={"name": "业务"})
        issue = await c.post("/admin/keys", headers=ADMIN, json={"app_id": 1, "name": "密钥"})
        assert (await c.get("/v1/models")).status_code == 401
        assert (await c.get("/v1/models", headers={"x-api-key": issue.json()["key"]})).status_code == 200
        await c.post("/admin/keys/" + issue.json()["fingerprint"] + "/revoke", headers=ADMIN)
        assert (await c.get("/v1/models")).status_code == 401
