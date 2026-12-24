"""离线迁移及首次启动验收，使用临时库和模拟供应商。"""

import sqlite3

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr

from app.config import GatewayConfig
from app.core.errors import GatewayError
from app.core.migration import run_migrations
from app.migrate_config import migrate
from tests.conftest import gateway_client, make_config
from tests.test_management import ADMIN, CHAT, STATIC, upstream


async def test_empty_install_no_anonymous_access(tmp_path):
    cfg = GatewayConfig(database_url=str(tmp_path / "empty.db"), admin_api_keys=[SecretStr("manager")])
    async with gateway_client(cfg, upstream) as c:
        assert (await c.get("/v1/models")).status_code == 401
        assert (await c.get("/v1/models", headers=STATIC)).status_code == 401
        assert (await c.get("/admin/config/runtime", headers=ADMIN)).json()["config"]["catalog"] == {}
        assert (await c.post("/admin/session", json={"key": "manager"})).status_code == 200
        assert (await c.get("/v1/models")).json()["data"] == []
        assert (await c.get("/v1/models", headers=STATIC)).status_code == 401
        for headers in [{}, STATIC, ADMIN]:
            assert (await c.post("/v1/chat/completions", json=CHAT, headers=headers)).status_code == 401
            assert (
                await c.post("/v1/responses", json={"input": "hello"}, headers=headers)
            ).status_code == 401
        assert (await c.get("/admin/config", headers=STATIC)).status_code == 401


async def test_migrate_offline_and_revoke(tmp_path, monkeypatch):
    db = tmp_path / "migration.db"
    original = make_config(db, admin_api_keys=[SecretStr("manager")])
    original.providers["primary"].base_url = "http://localhost:11434"
    original.providers["primary"].extra_headers = {"X-Test": "private-header"}
    await run_migrations(str(db))
    monkeypatch.setenv("GATEWAY_MASTER_KEY", Fernet.generate_key().decode())
    assert await migrate(original) == (2, 1)
    with sqlite3.connect(db) as conn:
        for table in ("config_versions", "managed_keys", "applications", "provider_credentials"):
            assert conn.execute(f"select count(*) from {table}").fetchone()[0] == 0
    assert await migrate(original, apply=True) == (2, 1)
    for value in [b"upstream-a", b"private-header", b"test-key"]:
        assert value not in db.read_bytes()
    cfg = GatewayConfig(database_url=str(db), admin_api_keys=[SecretStr("manager")])

    def handler(req):
        assert req.url.host == "localhost"
        assert req.headers["authorization"] == "Bearer upstream-a"
        assert req.headers["X-Test"] == "private-header"
        return upstream(req)

    async with gateway_client(cfg, handler) as c:
        assert (await c.post("/v1/chat/completions", headers=STATIC, json=CHAT)).is_success
        snapshot = (await c.get("/admin/config/versions/1", headers=ADMIN)).json()
        assert snapshot["providers"]["primary"]["credential"] == "v1"
        snapshot["providers"]["primary"]["base_url"] = "http://localhost:9999"
        assert (await c.post("/admin/config/validate", headers=ADMIN, json=snapshot)).status_code == 422
        fp = (await c.get("/admin/keys", headers=ADMIN)).json()[0]["fingerprint"]
        assert (await c.post("/admin/keys/" + fp + "/revoke", headers=ADMIN)).is_success
    assert await migrate(original, apply=True) == (0, 0)
    async with gateway_client(cfg, handler) as c:
        assert (await c.get("/v1/models", headers=STATIC)).status_code == 401
    monkeypatch.setenv("GATEWAY_MASTER_KEY", Fernet.generate_key().decode())
    with pytest.raises(GatewayError, match="解密失败"):
        await migrate(original, apply=True)
