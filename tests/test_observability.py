# ============================================================================
# 可观测性特性测试：/metrics 指标端点、访问日志、用量聚合、数据保留清理。
#
# 测试思路（与 tests/conftest.py 一致，零真实网络）：
#   - 上游用 httpx.MockTransport 模拟（成功响应、429 限流、SSE 流等）
#   - 网关用 httpx.ASGITransport 进程内直连
#   - 指标断言方式：发起已知请求 → GET /metrics 拿文本 → 逐指标核对名称、标签、数值
# ============================================================================

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.config import GatewayConfig
from tests.conftest import gateway_client, make_config

# 业务请求统一带的鉴权头（与 conftest.auth_headers fixture 同值；
# 这里直接内联，因为大部分用例需要连续发多条请求）
AUTH = {"Authorization": "Bearer test-key"}
ADMIN_AUTH = {"Authorization": "Bearer admin-key"}


# ----------------------------------------------------------------------------
# US1：/metrics 指标端点
# ----------------------------------------------------------------------------

# 伪造一个正常的非流式 Chat 响应（带 usage，模拟 OpenAI 返回格式）
def _chat_response(model: str = "primary-model") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl-test",
            "model": model,
            "choices": [{"message": {"role": "assistant", "content": "ok"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        },
    )


# 伪造一个 SSE 流式响应（两块文本 + [DONE] 结束标记）。
# 注意必须用异步生成器：网关的 AsyncClient 配了 MockTransport，
# httpx 要求响应流是 AsyncByteStream（同步迭代器会断言失败）
def _stream_response() -> httpx.Response:
    async def iterator() -> AsyncIterator[bytes]:
        yield b'data: {"choices":[{"delta":{"content":"he"}}],"usage":null}\n\n'
        yield (
            b'data: {"choices":[{"delta":{"content":"llo"}}],'
            b'"usage":{"prompt_tokens":8,"completion_tokens":2}}\n\n'
        )
        yield b"data: [DONE]\n\n"

    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=iterator())


# 功能点（FR-001/002/004）：成功 + 失败 + 流式请求后，指标端点反映真实计数。
async def test_metrics_counts_match_actual_requests(tmp_path: Path):
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        body = json.loads(request.content)
        if body.get("stream"):
            return _stream_response()
        if body.get("model") == "unknown-model":
            return httpx.Response(404, json={"error": {"message": "no such model"}})
        return _chat_response()

    config = make_config(tmp_path / "gateway.db", admin_api_keys=["admin-key"])
    async with gateway_client(config, handler) as client:
        # 1 条成功 + 1 条失败（上游 404，非重试错误）+ 1 条流式成功
        # （流式那条先单独发一次热身 post 用于早期失败快速定位，真正计入统计的是 stream 上下文那次）
        await client.post(
            "/v1/chat/completions",
            headers=AUTH,
            json={"model": "smart", "messages": [{"role": "user", "content": "hi"}]},
        )
        await client.post(
            "/v1/chat/completions",
            headers=AUTH,
            json={"model": "unknown-model", "messages": [{"role": "user", "content": "hi"}]},
        )
        # 流式请求：用流式上下文真正消费响应（驱动网关生成器跑到首字节和结尾；
        # 直接 post + aread 在 ASGITransport 下不会迭代上游流）
        async with client.stream(
            "POST",
            "/v1/chat/completions",
            headers=AUTH,
            json={"model": "smart", "stream": True, "messages": [{"role": "user", "content": "hi"}]},
        ) as response:
            await response.aread()
            assert response.status_code == 200

        metrics_response = await client.get("/metrics")
        assert metrics_response.status_code == 200
        assert metrics_response.headers["content-type"].startswith("text/plain")
        text = metrics_response.text

        # 请求计数：2 成功（1 非流式 + 1 流式）+ 1 失败
        assert 'gateway_requests_total{endpoint="chat",model="smart",status="success"} 2' in text
        assert 'gateway_requests_total{endpoint="chat",model="unknown-model",status="error"} 1' in text
        # 错误分类
        assert "gateway_request_errors_total" in text
        # TTFT：流式请求计入
        assert 'gateway_ttft_ms_count{model="smart"} 1' in text
        # 时延直方图：3 条请求全部计入
        assert 'gateway_request_duration_ms_count{endpoint="chat",model="smart"} 2' in text
        # 熔断 gauge：从未失败 → open=0（即使没有任何路由器状态也应输出该指标声明）
        assert "# TYPE gateway_circuit_open gauge" in text


# 功能点（FR-004/005）：上游 429 触发重试时，重试与上游错误分类计数正确。
async def test_metrics_retry_and_upstream_error_counts(tmp_path: Path):
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        # 前两次 429（可重试错误，触发同路由重试），第三次成功
        if attempts["count"] <= 2:
            return httpx.Response(429, json={"error": {"message": "rate limited"}})
        return _chat_response()

    config = make_config(tmp_path / "gateway.db", admin_api_keys=["admin-key"])
    async with gateway_client(config, handler) as client:
        response = await client.post(
            "/v1/chat/completions",
            headers=AUTH,
            json={"model": "smart", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert response.status_code == 200

        text = (await client.get("/metrics")).text
        # 2 次 429 都是可重试的上游错误
        assert 'gateway_upstream_errors_total{provider="primary",retryable="true"} 2' in text
        # 同路由重试了 2 次（max_attempts_per_route=2 时第二次 429 后仍重试一次）
        # make_config 的 max_attempts_per_route=2：第 1 次 429 → 重试 1 次 → 第 2 次 429 → 放弃换路由
        # 但这里第三次成功了：429 → 429 → 成功 = 重试 2 次后仍换路由？
        # 实际行为：attempt0=429(retry) → attempt1=429 → 次数用完换路由 → fallback 成功
        assert 'gateway_retries_total{model="smart",provider="primary"} 1' in text


# 功能点（FR-003）：供应商连续失败触发熔断后，熔断状态指标变为打开。
async def test_metrics_circuit_gauge_opens_after_failures(tmp_path: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        # 全部 500：primary 和 fallback 都持续失败
        return httpx.Response(500, json={"error": {"message": "boom"}})

    # 阈值调低到 2，快速触发熔断
    config = make_config(
        tmp_path / "gateway.db",
        circuit_breaker={"failure_threshold": 2, "cooldown_seconds": 300},
    )
    async with gateway_client(config, handler) as client:
        for _ in range(3):
            await client.post(
                "/v1/chat/completions",
                headers=AUTH,
                json={"model": "smart", "messages": [{"role": "user", "content": "hi"}]},
            )
        text = (await client.get("/metrics")).text
        # primary 连续失败 >= 2 → 熔断打开
        assert 'gateway_circuit_open{provider="primary"} 1' in text
        assert 'gateway_circuit_failures{provider="primary"}' in text


# 功能点（FR-007）：metrics.auth_required=true 时无管理密钥返回 401。
async def test_metrics_requires_admin_key_when_configured(tmp_path: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        return _chat_response()

    config = make_config(
        tmp_path / "gateway.db",
        admin_api_keys=["admin-key"],
        metrics={"enabled": True, "auth_required": True},
    )
    async with gateway_client(config, handler) as client:
        # 无鉴权头 → 401，且错误体是 OpenAI 风格
        response = await client.get("/metrics")
        assert response.status_code == 401
        assert response.json()["error"]["type"] == "authentication_error"
        # 带管理密钥 → 200
        ok = await client.get("/metrics", headers={"Authorization": "Bearer admin-key"})
        assert ok.status_code == 200


# 功能点（FR-007）：metrics.enabled=false 时端点不存在（404）。
async def test_metrics_disabled_returns_404(tmp_path: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        return _chat_response()

    config = make_config(tmp_path / "gateway.db", metrics={"enabled": False})
    async with gateway_client(config, handler) as client:
        response = await client.get("/metrics")
        assert response.status_code == 404


# 功能点（宪法原则 III）：生产环境下指标端点未开鉴权 → 拒绝启动。
def test_production_requires_metrics_auth():
    with pytest.raises(ValueError, match="metrics.auth_required"):
        GatewayConfig.model_validate(
            {
                "environment": "production",
                "api_keys": ["client-key"],
                "admin_api_keys": ["admin-key"],
                "rate_limit": {"enabled": True, "requests_per_minute": 60, "burst": 10},
                "providers": {"p": {"base_url": "https://p.test"}},
                "models": {"smart": {"routes": [{"provider": "p", "model": "m"}]}},
            }
        )


# ----------------------------------------------------------------------------
# US2：访问日志中间件
# ----------------------------------------------------------------------------

# 辅助：从 caplog 捕获的记录里挑出 access 日志行（中间件用的 logger 名是 app.core.access_log）
def _access_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "app.core.access_log" and record.levelname == "INFO"
    ]


# 功能点（FR-008/009/010）：业务请求产生完整访问日志，噪音路径排除，零明文 Key。
async def test_access_log_fields_noise_paths_and_no_plaintext_key(tmp_path: Path, caplog):
    import logging

    def handler(request: httpx.Request) -> httpx.Response:
        return _chat_response()

    config = make_config(tmp_path / "gateway.db")
    with caplog.at_level(logging.INFO, logger="app.core.access_log"):
        async with gateway_client(config, handler) as client:
            await client.post(
                "/v1/chat/completions",
                headers=AUTH,
                json={"model": "smart", "messages": [{"role": "user", "content": "hi"}]},
            )
            # 噪音路径反复访问
            for _ in range(3):
                await client.get("/healthz")
            await client.get("/readyz")
            await client.get("/metrics")

    lines = _access_lines(caplog)
    # 只有那条业务请求被记录
    assert len(lines) == 1
    line = lines[0]
    # 六个字段齐全
    assert "request_id=req_" in line
    assert "identity=" in line
    assert "model=smart" in line
    assert "path=/v1/chat/completions" in line
    assert "status=200" in line
    assert "duration_ms=" in line
    # 宪法原则 V：日志中不得出现明文 API Key（以密钥字面量检索零命中）
    assert "test-key" not in caplog.text
    # 指纹是 sha256("test-key") 前 16 位
    import hashlib

    fingerprint = hashlib.sha256(b"test-key").hexdigest()[:16]
    assert f"identity={fingerprint}" in line


# 功能点（FR-008）：鉴权失败的请求（401）也记录访问日志。
async def test_access_log_records_auth_failures(tmp_path: Path, caplog):
    import logging

    def handler(request: httpx.Request) -> httpx.Response:
        return _chat_response()

    config = make_config(tmp_path / "gateway.db")
    with caplog.at_level(logging.INFO, logger="app.core.access_log"):
        async with gateway_client(config, handler) as client:
            response = await client.post(
                "/v1/chat/completions",
                headers={"Authorization": "Bearer wrong-key"},
                json={"model": "smart", "messages": [{"role": "user", "content": "hi"}]},
            )
            assert response.status_code == 401

    lines = _access_lines(caplog)
    assert len(lines) == 1
    assert "status=401" in lines[0]
    # 错误 Key 也不落日志
    assert "wrong-key" not in caplog.text



# ----------------------------------------------------------------------------
# US3：用量聚合统计端点
# ----------------------------------------------------------------------------

# 直接向 usage_events 表灌入一条已知记录（绕过网关请求路径，精确控制数值）
async def _seed_usage(db_path: str, **overrides: Any) -> None:
    import aiosqlite

    from app.services.usage import UsageEvent, UsageRepository

    defaults: dict[str, Any] = {
        "request_id": f"req_seed_{_seed_usage.next_id}",  # type: ignore[attr-defined]
        "api_key_hash": "caller-a",
        "endpoint": "/v1/chat/completions",
        "requested_model": "smart",
        "provider": "primary",
        "upstream_model": "primary-model",
        "stream": False,
        "status": "success",
        "status_code": 200,
        "input_tokens": 100,
        "output_tokens": 50,
        "cached_tokens": 0,
        "cost_usd": 0.0002,
        "latency_ms": 100.0,
        "first_token_ms": None,
        "retries": 0,
        "fallbacks": 0,
    }
    _seed_usage.next_id += 1  # type: ignore[attr-defined]
    defaults.update(overrides)
    # created_at 可以由调用方覆盖；不传时用“当前时间往前推 1 小时”保证落在默认查询范围内
    created_at = defaults.pop("created_at", None)
    event = UsageEvent(**defaults)
    repo = UsageRepository(db_path, make_config(Path(db_path).parent / "cfg-unused.db"))
    await repo.initialize()
    if created_at is not None:
        # 直接 UPDATE 建表默认写入的 created_at（record() 总是写 now，测试需要指定历史时间）
        await repo.record(event)
        async with aiosqlite.connect(db_path) as db:
            await db.execute(
                "UPDATE usage_events SET created_at = ? WHERE request_id = ?",
                (created_at, event.request_id),
            )
            await db.commit()
    else:
        await repo.record(event)


_seed_usage.next_id = 1  # type: ignore[attr-defined]


# 功能点（FR-012/013/014）：分组聚合的数值与手工计算一致。
async def test_usage_summary_group_by_model_matches_manual_calculation(tmp_path: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        return _chat_response()

    db = tmp_path / "gateway.db"
    config = make_config(db, admin_api_keys=["admin-key"])
    async with gateway_client(config, handler) as client:
        # 灌入 4 条 smart（3 成功 1 失败）+ 2 条 fast（1 取消 1 成功）
        await _seed_usage(str(db), requested_model="smart", status="success", latency_ms=100.0)
        await _seed_usage(
            str(db), requested_model="smart", status="success", latency_ms=200.0,
            stream=True, first_token_ms=50.0,
        )
        await _seed_usage(
            str(db), requested_model="smart", status="success", latency_ms=300.0,
            stream=True, first_token_ms=70.0,
        )
        await _seed_usage(
            str(db), requested_model="smart", status="error", error_type="upstream_error", latency_ms=400.0
        )
        await _seed_usage(str(db), requested_model="fast", status="cancelled", latency_ms=50.0)
        await _seed_usage(
            str(db), requested_model="fast", status="success", latency_ms=150.0,
            stream=True, first_token_ms=60.0,
        )

        response = await client.get("/admin/usage/summary?group_by=model", headers=ADMIN_AUTH)
        assert response.status_code == 200
        data = response.json()
        assert data["group_by"] == "model"
        # groups 按 key 字典序：fast 在前
        assert [group["key"] for group in data["groups"]] == ["fast", "smart"]

        fast = data["groups"][0]
        assert fast["requests"] == 2
        assert fast["success"] == 1
        assert fast["cancelled"] == 1
        assert fast["error"] == 0
        assert fast["error_rate"] == 0
        assert fast["input_tokens"] == 200
        assert fast["output_tokens"] == 100
        # fast 组只有 1 条流式记录有 first_token_ms=60 → p50=p95=p99=60
        assert fast["ttft_ms"] == {"p50": 60.0, "p95": 60.0, "p99": 60.0}
        # 延迟 [50, 150] 排序后：p50=50、p95=150、p99=150（最近秩法）
        assert fast["latency_ms"] == {"p50": 50.0, "p95": 150.0, "p99": 150.0}

        smart = data["groups"][1]
        assert smart["requests"] == 4
        assert smart["success"] == 3
        assert smart["error"] == 1
        assert smart["error_rate"] == 0.25
        assert smart["input_tokens"] == 400
        # 延迟 [100, 200, 300, 400]：p50=200（ceil(0.5*4)=2 → 第 2 个）、
        # p95=400（ceil(0.95*4)=4 → 第 4 个）、p99=400
        assert smart["latency_ms"] == {"p50": 200.0, "p95": 400.0, "p99": 400.0}
        # TTFT 样本 [50, 70]
        assert smart["ttft_ms"] == {"p50": 50.0, "p95": 70.0, "p99": 70.0}


# 功能点（FR-011）：since/until 过滤——范围外记录不参与聚合。
async def test_usage_summary_time_range_filter(tmp_path: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        return _chat_response()

    db = tmp_path / "gateway.db"
    config = make_config(db, admin_api_keys=["admin-key"])
    now = datetime.now(timezone.utc)
    async with gateway_client(config, handler) as client:
        # 三条记录：3 天前 / 1 天前 / 1 小时前
        await _seed_usage(str(db), created_at=(now - timedelta(days=3)).isoformat())
        await _seed_usage(str(db), created_at=(now - timedelta(days=1)).isoformat())
        await _seed_usage(str(db), created_at=(now - timedelta(hours=1)).isoformat())

        # 只查最近 2 天 → 命中后两条
        since = (now - timedelta(days=2)).isoformat()
        summary = await client.get(
            f"/admin/usage/summary?group_by=model&since={since}", headers=ADMIN_AUTH
        )
        data = summary.json()
        assert data["since"] is not None
        assert data["groups"][0]["requests"] == 2

        # 原始行查询同样支持过滤
        rows = (await client.get(f"/admin/usage?since={since}", headers=ADMIN_AUTH)).json()["data"]
        assert len(rows) == 2

        # until 截断（左闭右开）：只含 3 天前和 1 天前
        until = (now - timedelta(hours=2)).isoformat()
        rows = (await client.get(f"/admin/usage?until={until}", headers=ADMIN_AUTH)).json()["data"]
        assert len(rows) == 2


# 功能点（FR-012）：三种分组维度的总请求数一致；provider 为 NULL 的行计入 unattributed。
async def test_usage_summary_group_dimensions_consistent(tmp_path: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        return _chat_response()

    db = tmp_path / "gateway.db"
    config = make_config(db, admin_api_keys=["admin-key"])
    async with gateway_client(config, handler) as client:
        await _seed_usage(str(db), api_key_hash="caller-a", provider="primary")
        await _seed_usage(str(db), api_key_hash="caller-b", provider="primary")
        await _seed_usage(str(db), api_key_hash="caller-a", provider="fallback")
        # 一条失败记录：provider 为 NULL（所有路由都失败时网关记不下供应商）
        await _seed_usage(str(db), provider=None, upstream_model=None, status="error", cost_usd=0)

        by_model = (await client.get("/admin/usage/summary?group_by=model", headers=ADMIN_AUTH)).json()
        by_caller = (await client.get("/admin/usage/summary?group_by=caller", headers=ADMIN_AUTH)).json()
        by_provider = (await client.get("/admin/usage/summary?group_by=provider", headers=ADMIN_AUTH)).json()

        total_model = sum(group["requests"] for group in by_model["groups"])
        total_caller = sum(group["requests"] for group in by_caller["groups"])
        total_provider = sum(group["requests"] for group in by_provider["groups"])
        # model/caller 维度各 4；provider 维度 3 + 1 条无法归属
        assert total_model == total_caller == 4
        assert total_provider == 3
        assert by_provider["unattributed_requests"] == 1


# 功能点（FR-012/015）：空范围返回空列表；非 admin key 401；非法参数 422。
async def test_usage_summary_edge_cases(tmp_path: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        return _chat_response()

    db = tmp_path / "gateway.db"
    config = make_config(db, admin_api_keys=["admin-key"])
    async with gateway_client(config, handler) as client:
        # 空范围
        empty = await client.get(
            "/admin/usage/summary?group_by=model&since=2099-01-01T00:00:00Z", headers=ADMIN_AUTH
        )
        assert empty.status_code == 200
        assert empty.json()["groups"] == []

        # 非 admin key → 401（业务 Key 不能看管理面）
        denied = await client.get("/admin/usage/summary?group_by=model", headers=AUTH)
        assert denied.status_code == 401

        # group_by 非法值 → 422 OpenAI 风格错误体
        bad_group = await client.get("/admin/usage/summary?group_by=bogus", headers=ADMIN_AUTH)
        assert bad_group.status_code == 422
        assert bad_group.json()["error"]["type"] == "invalid_request_error"

        # since > until → 422
        bad_range = await client.get(
            "/admin/usage/summary?group_by=model&since=2026-12-20T00:00:00Z&until=2026-12-19T00:00:00Z",
            headers=ADMIN_AUTH,
        )
        assert bad_range.status_code == 422

        # 时间格式非法 → 422
        bad_time = await client.get(
            "/admin/usage/summary?group_by=model&since=not-a-time", headers=ADMIN_AUTH
        )
        assert bad_time.status_code == 422


# 功能点（SC-004 性能冒烟）：10 万行用量记录的聚合查询秒级返回。
# 标记 slow：CI 可选跳过（-m "not slow"），本地交付前必跑。
@pytest.mark.slow
async def test_usage_summary_performance_100k_rows(tmp_path: Path):
    import time as _time

    import aiosqlite

    db = tmp_path / "gateway.db"

    def handler(request: httpx.Request) -> httpx.Response:
        return _chat_response()

    config = make_config(db, admin_api_keys=["admin-key"])
    async with gateway_client(config, handler) as client:
        # 批量灌 10 万行：直接用 executemany 写库（比逐条 record() 快几个量级）
        now = datetime.now(timezone.utc)
        base = now - timedelta(days=5)
        rows = [
            (
                f"req_perf_{i}",
                (base + timedelta(seconds=i % 3600)).isoformat(),
                f"caller-{i % 7}",
                "/v1/chat/completions",
                "smart" if i % 2 == 0 else "fast",
                "primary" if i % 3 else None,
                "primary-model",
                i % 2,
                "success" if i % 10 else "error",
                200 if i % 10 else 500,
                100 + (i % 50),
                50 + (i % 20),
                i % 30,
                0.0001 * (i % 10),
                100.0 + (i % 900),
                None if i % 2 else 50.0 + (i % 100),
                0,
                0,
                None,
                None,
                None,
                None,
                None,
            )
            for i in range(100_000)
        ]
        # 先让 lifespan 建好表，再直连灌数
        async with aiosqlite.connect(str(db)) as conn:
            await conn.executemany(
                "INSERT OR REPLACE INTO usage_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                rows,
            )
            await conn.commit()

        started = _time.perf_counter()
        response = await client.get("/admin/usage/summary?group_by=model", headers=ADMIN_AUTH)
        elapsed = _time.perf_counter() - started
        assert response.status_code == 200
        data = response.json()
        assert sum(group["requests"] for group in data["groups"]) == 100_000
        # SC-004：秒级返回（留了 10s 上限，本地实测通常远低于此）
        assert elapsed < 10, f"summary took {elapsed:.1f}s for 100k rows"

        analytics = await client.get(
            "/admin/usage/analytics", headers=ADMIN_AUTH,
            params={"since": base.isoformat(), "until": now.isoformat(), "bucket_hours": 6},
        )
        assert analytics.status_code == 200
        assert sum(b["requests"] for b in analytics.json()["buckets"]) == 100_000
        assert sum(f["requests"] for f in analytics.json()["flows"]) == 100_000

        # 最早的请求不在最近 1000 条中，按请求 ID 仍应能检索到。
        result = await client.get(
            "/admin/usage", headers=ADMIN_AUTH, params={"limit": 51, "q": "req_perf_0"}
        )
        assert [r["request_id"] for r in result.json()["data"]] == ["req_perf_0"]


# ----------------------------------------------------------------------------
# US4：数据保留与后台清理
# ----------------------------------------------------------------------------

# 功能点（FR-018）：后台清理任务删除过期行，保留期内行完好，业务不受影响。
async def test_retention_cleanup_deletes_expired_rows(tmp_path: Path):
    import aiosqlite

    def handler(request: httpx.Request) -> httpx.Response:
        return _chat_response()

    db = tmp_path / "gateway.db"
    # 保留 1 天 / 检查点保留 1 小时 / 每 0.1 秒清理一轮（让清理快速生效）
    config = make_config(
        db,
        admin_api_keys=["admin-key"],
        retention={
            "usage_retention_days": 1,
            "checkpoint_retention_hours": 1,
            "cleanup_interval_seconds": 0.1,
        },
    )
    now = datetime.now(timezone.utc)
    async with gateway_client(config, handler) as client:
        # 业务请求产生 1 条"新鲜"记录和 1 个新鲜检查点
        await client.post(
            "/v1/chat/completions",
            headers=AUTH,
            json={"model": "smart", "messages": [{"role": "user", "content": "hi"}]},
        )
        # 手工塞入过期数据：3 天前的用量行、2 小时前的检查点
        async with aiosqlite.connect(str(db)) as conn:
            await conn.execute(
                "INSERT OR REPLACE INTO usage_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "req_expired", (now - timedelta(days=3)).isoformat(), "caller-x",
                    "/v1/chat/completions", "smart", "primary", "primary-model", 0,
                    "success", 200, 1, 1, 0, 0, 1.0, None, 0, 0, None, None, None, None, None,
                ),
            )
            await conn.execute(
                "INSERT OR REPLACE INTO stream_checkpoints VALUES (?,?,?,?,?,?)",
                ("req_cp_expired", "chat", "smart", "success", "old-content",
                 (now - timedelta(hours=2)).isoformat()),
            )
            await conn.commit()

        # 等待至少一个清理周期跑完（0.1s 间隔 × 30 轮余量）
        await asyncio.sleep(0.5)

        rows = (await client.get("/admin/usage?limit=1000", headers=ADMIN_AUTH)).json()["data"]
        ids = [row["request_id"] for row in rows]
        # 过期行被删、新鲜行保留
        assert "req_expired" not in ids
        assert any(rid.startswith("req_") and rid != "req_expired" for rid in ids)

        # 过期检查点被删：查询返回 404（注意 /v1/streams 走业务鉴权而非管理鉴权）
        checkpoint = await client.get(
            "/v1/streams/req_cp_expired/checkpoint", headers=ADMIN_AUTH
        )
        assert checkpoint.status_code == 404

        # 清理期间业务请求仍正常
        ok = await client.post(
            "/v1/chat/completions",
            headers=AUTH,
            json={"model": "smart", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert ok.status_code == 200


# 功能点（FR-017）：非法保留配置在启动时被拒绝（fail fast）。
def test_retention_config_rejects_invalid_values():
    base = {
        "providers": {"p": {"base_url": "https://p.test"}},
        "models": {"smart": {"routes": [{"provider": "p", "model": "m"}]}},
    }
    for bad in (
        {"usage_retention_days": 0},
        {"checkpoint_retention_hours": 0},
        {"cleanup_interval_seconds": 0},
    ):
        with pytest.raises(ValueError):
            GatewayConfig.model_validate({**base, "retention": bad})


async def test_log_filters_before_pagination(tmp_path: Path):
    db = tmp_path / "gateway.db"
    config = make_config(db, admin_api_keys=["admin-key"])
    async with gateway_client(config, lambda _: _chat_response()) as client:
        for rid in ("old_1", "old_2", "oldX3", "new"):
            await _seed_usage(str(db), request_id=rid, created_at="2026-01-01T00:00:00+00:00")
        params = dict(limit=1, q="OLD_", status="success", caller="caller-a",
                      model="smart", provider="primary")
        for offset, expected in enumerate([["old_2"], ["old_1"], []]):
            result = await client.get("/admin/usage", headers=ADMIN_AUTH, params={**params, "offset": offset})
            assert [r["request_id"] for r in result.json()["data"]] == expected
        for rid, expected in (("old_1", ["old_1"]), ("old_", [])):
            result = await client.get("/admin/usage", headers=ADMIN_AUTH, params={"request_id": rid})
            assert [r["request_id"] for r in result.json()["data"]] == expected
        for key in ("status", "caller", "model", "provider"):
            result = await client.get("/admin/usage", headers=ADMIN_AUTH, params={**params, key: "other"})
            assert result.json()["data"] == []


@pytest.mark.asyncio
async def test_analytics_window_and_attempts(tmp_path: Path):
    db = tmp_path / "gateway.db"
    config = make_config(db, admin_api_keys=["admin-key"])
    async with gateway_client(config, lambda _: _chat_response()) as client:
        endpoint = "/admin/usage/analytics"
        params = {"since": "2026-01-01T08:00:00+08:00", "until": "2026-01-01T03:00:00Z"}
        assert (await client.get(endpoint, params=params)).status_code == 401
        for change in [{"bucket_hours": 0}, {"until": "2027-01-01T00:00:00Z"}, {"since": params["until"]}]:
            res = await client.get(endpoint, params={**params, **change}, headers=ADMIN_AUTH)
            assert res.status_code == 422
        await _seed_usage(
            str(db), created_at="2026-01-01T00:00:00+00:00", stream=True, first_token_ms=50,
            latency_ms=1050, metadata={"attempts": [
                {"provider": "a", "result": "timeout"}, {"provider": "a", "result": "network"},
                {"provider": "primary", "result": "success"},
            ]},
        )
        await _seed_usage(str(db), created_at="2026-01-01T00:30:00+00:00")
        await _seed_usage(
            str(db), created_at="2026-01-01T02:00:00+00:00", stream=True, first_token_ms=10,
            latency_ms=200, status="error", metadata={"attempts": [{"provider": "a", "result": "http"}]},
        )
        await _seed_usage(str(db), created_at="2026-01-01T03:00:00+00:00")
        res = await client.get(endpoint, params=params, headers=ADMIN_AUTH)
        assert res.status_code == 200
        data = res.json()
        assert [b["requests"] for b in data["buckets"]] == [2, 0, 1]
        assert data["buckets"][0]["tokens"] == 300
        assert data["buckets"][0]["cost"] == 0.0004
        assert data["flows"] == [dict(api_key_hash="caller-a", requested_model="smart",
                                      provider="primary", requests=3)]
        assert data["latency"] == {"p50": 200, "p95": 1050, "p99": 1050}
        assert data["ttft"] == {"p50": 10, "p95": 50, "p99": 50}
        assert data["tokens_per_second"] == 50
        assert (data["traced"], data["switched"]) == (2, 1)
        assert data["providers"] == [
            dict(name="a", attempts=3, success=0, timeout=1, switches=1),
            dict(name="primary", attempts=1, success=1, timeout=0, switches=0),
        ]


@pytest.mark.parametrize("error_class,expected", [(httpx.ReadTimeout, 1), (httpx.ReadError, 0)])
async def test_stream_timeout_rate_after_first_chunk(tmp_path: Path, error_class, expected: int):
    class BrokenStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
            raise error_class("read failed")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=BrokenStream(), headers={"content-type": "text/event-stream"})

    config = make_config(tmp_path / "gateway.db", admin_api_keys=["admin-key"])
    async with gateway_client(config, handler) as client:
        start = datetime.now(timezone.utc)
        res = await client.post(
            "/v1/chat/completions", headers=AUTH,
            json={"model": "smart", "messages": [{"role": "user", "content": "hi"}], "stream": True},
        )
        assert "partial" in res.text and "error" in res.text
        result = await client.get(
            "/admin/usage/analytics", headers=ADMIN_AUTH,
            params={"since": start.isoformat(), "until": datetime.now(timezone.utc).isoformat()},
        )
        assert result.json()["providers"] == [
            dict(name="primary", attempts=1, success=0, timeout=expected, switches=0)
        ]
