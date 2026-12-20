# ============================================================================
# SPA 静态托管测试（specs/003 US6，实现见 app/api/spa.py）。
# 用 tmp 假 dist（index.html + assets/app-abc123.js）验证托管契约：
# 深链接回退 / 缓存头 / API 不受影响 / 开关与降级 / 路径逃逸防护。
# ============================================================================

from __future__ import annotations

import httpx

from app.config import GatewayConfig
from tests.conftest import gateway_client, make_config

ADMIN_KEY = "gw-admin-test-key-1"
# 入口页假内容（含指纹资源引用，模拟真实 Vite 产物形态）
INDEX_HTML = (
    "<!doctype html><html><head>"
    "<script src=/console/assets/app-abc123.js></script>"
    "</head><body>SPA</body></html>"
)


def _ok_upstream(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"id": "x", "choices": [{"message": {"content": "hi"}}], "usage": {}})


def _make_dist(root) -> None:
    """构造假前端构建产物：index.html + 一个指纹资源"""
    assets = root / "console-dist" / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    (root / "console-dist" / "index.html").write_text(INDEX_HTML)
    (assets / "app-abc123.js").write_text("console.log('app')")


def _config(path, **overrides) -> GatewayConfig:
    return make_config(path, admin_api_keys=[ADMIN_KEY], **overrides)


async def _serve_spa(tmp_path, monkeypatch, **overrides):
    """把 dist 探测路径指向 tmp 假目录并启动网关客户端"""
    dist_root = tmp_path / "console-dist"
    _make_dist(tmp_path)
    import app.api.spa as spa_mod

    monkeypatch.setattr(spa_mod, "_dist_root", lambda: dist_root)
    return gateway_client(_config(tmp_path / "db.sqlite", **overrides), _ok_upstream)


async def test_spa_entry_and_fallback(tmp_path, monkeypatch):
    """入口页 + 深链接回退（SC-004）：非文件路径一律 index.html"""
    async with await _serve_spa(tmp_path, monkeypatch) as client:
        res = await client.get("/console/")
        assert res.status_code == 200
        assert "SPA" in res.text
        # 深链接（无后缀路径）→ 回退 index.html 而非 404
        deep = await client.get("/console/logs?model=smart")
        assert deep.status_code == 200
        assert "SPA" in deep.text
        # 无尾斜杠入口同样回退
        bare = await client.get("/console")
        assert bare.status_code == 200


async def test_spa_fingerprint_cache_headers(tmp_path, monkeypatch):
    """SC-010：指纹资源 immutable 长缓存；入口页 no-cache"""
    async with await _serve_spa(tmp_path, monkeypatch) as client:
        asset = await client.get("/console/assets/app-abc123.js")
        assert asset.status_code == 200
        assert "max-age=31536000" in asset.headers.get("cache-control", "")
        assert "immutable" in asset.headers.get("cache-control", "")
        entry = await client.get("/console/")
        assert "no-cache" in entry.headers.get("cache-control", "")


async def test_spa_does_not_swallow_api(tmp_path, monkeypatch):
    """FR-012：catch-all 不影响 /v1 /admin /metrics"""
    async with await _serve_spa(tmp_path, monkeypatch) as client:
        assert (await client.get("/healthz")).status_code == 200
        models = await client.get("/v1/models", headers={"Authorization": "Bearer test-key"})
        assert models.status_code == 200
        routes = await client.get("/admin/routes", headers={"Authorization": f"Bearer {ADMIN_KEY}"})
        assert routes.status_code == 200


async def test_spa_disabled_returns_404(tmp_path, monkeypatch):
    """SC-008：enabled=false → /console 404，API 正常"""
    async with await _serve_spa(tmp_path, monkeypatch, console={"enabled": False}) as client:
        assert (await client.get("/console/")).status_code == 404
        assert (await client.get("/console/logs")).status_code == 404
        assert (await client.get("/healthz")).status_code == 200


async def test_spa_missing_dist_degrades(tmp_path, monkeypatch):
    """SC-008：enabled=true 但产物缺失 → 404 + API 正常（不崩溃）"""
    import app.api.spa as spa_mod

    monkeypatch.setattr(spa_mod, "_dist_root", lambda: None)
    async with gateway_client(_config(tmp_path / "db.sqlite"), _ok_upstream) as client:
        assert (await client.get("/console/")).status_code == 404
        assert (await client.get("/healthz")).status_code == 200


async def test_spa_path_traversal_blocked(tmp_path, monkeypatch):
    """路径逃逸防护：../ 序列不能逃出 dist"""
    async with await _serve_spa(tmp_path, monkeypatch) as client:
        res = await client.get("/console/..%2F..%2Fapp%2Fconfig.py")
        assert res.status_code in (400, 404)
        assert "import" not in res.text  # noqa: S105
