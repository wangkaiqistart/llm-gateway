# ============================================================================
# 路由与模型管理的关键路径测试（补充 test_gateway.py 未覆盖的行为）：
#   1. 熔断：连续失败达到阈值后跳过该供应商，冷却后恢复
#   2. weighted_round_robin 加权轮询策略
#   3. 「别名::供应商::模型」锁定具体路由（不走 fallback）
#   4. GET /v1/models 列出别名和具体路由模型两种形态
#   5. 流式客户端断开 → cancelled / 499 用量记录
#   6. production 环境的配置强制项
#   7. GET /admin/routes 返回路由配置与熔断状态
# ============================================================================

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.config import GatewayConfig
from app.main import create_app
from app.services.gateway import GatewayService
from tests.conftest import gateway_client, make_config

# ============================================================================
# 熔断（circuit breaker）
# ============================================================================


# 功能点：连续失败达到 failure_threshold 后，熔断打开，路由直接跳过该供应商；
# 冷却期结束后熔断自动关闭，供应商重新可用。
# 场景设定：阈值 3、冷却 0.2 秒、同一路由不重试（max_attempts_per_route=1）。
# primary 失败 3 次（3 个请求 × 1 次尝试，每次失败都 record_failure）后熔断打开，
# 第 4 个请求的候选列表里已经没有 primary，直接打到 fallback（没有额外的失败尝试）。
# 等待冷却期过后，primary 重新进入候选列表。
@pytest.mark.asyncio
async def test_circuit_opens_after_threshold_and_recovers_after_cooldown(tmp_path, auth_headers):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host == "primary.test":
            return httpx.Response(500, json={"error": {"message": "boom"}})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )

    config = make_config(
        tmp_path / "gateway.db",
        retry={"max_attempts_per_route": 1, "base_delay_seconds": 0, "max_delay_seconds": 0},
        circuit_breaker={"failure_threshold": 3, "cooldown_seconds": 0.2},
    )
    async with gateway_client(config, handler) as client:
        # 前 3 个请求：primary 失败 1 次后切换 fallback 成功；
        # 每个请求让 primary 的连续失败计数 +1，达到 3 后熔断打开
        for _ in range(3):
            response = await client.post(
                "/v1/chat/completions",
                headers=auth_headers,
                json={"model": "smart", "messages": [{"role": "user", "content": "hi"}]},
            )
            assert response.status_code == 200
        # 3 次请求 = 3 次 primary 失败 + 3 次 fallback 成功
        assert calls == ["primary.test", "fallback.test"] * 3

        # 第 4 个请求：熔断已打开，primary 不再被尝试，直接命中 fallback
        calls.clear()
        response = await client.post(
            "/v1/chat/completions",
            headers=auth_headers,
            json={"model": "smart", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert response.status_code == 200
        assert calls == ["fallback.test"]

        # 管理接口确认熔断状态：primary 失败计数 3、熔断打开
        routes = (await client.get("/admin/routes", headers=auth_headers)).json()
        assert routes["circuits"]["primary"]["failures"] == 3
        assert routes["circuits"]["primary"]["open"] is True

        # 冷却期结束后熔断自动关闭（_is_available 的惰性重置）
        await asyncio.sleep(0.25)
        routes = (await client.get("/admin/routes", headers=auth_headers)).json()
        assert routes["circuits"]["primary"]["open"] is False

        # 第 5 个请求：primary 重新进入候选列表（虽然它还是会失败，但被尝试过了）
        calls.clear()
        response = await client.post(
            "/v1/chat/completions",
            headers=auth_headers,
            json={"model": "smart", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert response.status_code == 200
        assert calls == ["primary.test", "fallback.test"]


# 功能点：成功调用会重置熔断的失败计数（record_success 覆盖状态）。
# primary 失败 2 次（阈值 3 之前）→ 成功 1 次 → 失败 2 次：计数被成功清零过，
# 累计只有 2 次，未达到阈值，熔断不会打开。
@pytest.mark.asyncio
async def test_success_resets_circuit_failure_count(tmp_path, auth_headers):
    calls: list[str] = []
    # 前 2 次 primary 失败，之后 primary 恢复正常
    primary_failures = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal primary_failures
        calls.append(request.url.host)
        if request.url.host == "primary.test" and primary_failures < 2:
            primary_failures += 1
            return httpx.Response(503, json={"error": {"message": "unavailable"}})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )

    config = make_config(
        tmp_path / "gateway.db",
        retry={"max_attempts_per_route": 1, "base_delay_seconds": 0, "max_delay_seconds": 0},
        circuit_breaker={"failure_threshold": 3, "cooldown_seconds": 30},
    )
    async with gateway_client(config, handler) as client:
        for _ in range(4):
            await client.post(
                "/v1/chat/completions",
                headers=auth_headers,
                json={"model": "smart", "messages": [{"role": "user", "content": "hi"}]},
            )
        # 失败 2 次（请求 1、2 落到 fallback）→ 请求 3、4 由 primary 成功处理
        routes = (await client.get("/admin/routes", headers=auth_headers)).json()
        # 成功后计数清零，而不是停留在 2
        assert routes["circuits"]["primary"]["failures"] == 0
        assert routes["circuits"]["primary"]["open"] is False
        assert calls.count("fallback.test") == 2


# ============================================================================
# 路由策略与路由锁定
# ============================================================================


# 功能点：weighted_round_robin 按权重分摊首选流量，失败时仍有备选路由。
# 权重 primary=1、fallback=2：展开序列 [P, F, F] 循环，连续 6 次请求的首选
# 依次是 P、F、F、P、F、F。上游全部成功时，请求实际落在首选上。
@pytest.mark.asyncio
async def test_weighted_round_robin_distributes_primary_by_weight(tmp_path, auth_headers):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )

    config = make_config(
        tmp_path / "gateway.db",
        models={
            "smart": {
                "strategy": "weighted_round_robin",
                "routes": [
                    {"provider": "primary", "model": "primary-model", "api": "both", "weight": 1},
                    {"provider": "fallback", "model": "fallback-model", "api": "both", "weight": 2},
                ],
            }
        },
    )
    async with gateway_client(config, handler) as client:
        for _ in range(6):
            response = await client.post(
                "/v1/chat/completions",
                headers=auth_headers,
                json={"model": "smart", "messages": [{"role": "user", "content": "hi"}]},
            )
            assert response.status_code == 200
        # 全部成功，没有重试和 fallback，调用分布严格等于轮询序列
        assert calls == ["primary.test", "fallback.test", "fallback.test"] * 2


# 功能点：「别名::供应商::模型」格式的模型 ID 锁定具体路由：
# 即使首选（primary）挂了，也不会切换到 fallback，而是直接失败；
# 指定的供应商/模型与配置不符时返回 503 no_healthy_route。
@pytest.mark.asyncio
async def test_explicit_model_selection_locks_route_without_fallback(tmp_path, auth_headers):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host == "primary.test":
            return httpx.Response(502, json={"error": {"message": "broken"}})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )

    config = make_config(tmp_path / "gateway.db")
    async with gateway_client(config, handler) as client:
        # 锁定 fallback 路由：primary 完好也不该被调用
        response = await client.post(
            "/v1/chat/completions",
            headers=auth_headers,
            json={
                "model": "smart::fallback::fallback-model",
                "messages": [{"role": "user", "content": "hi"}],
            },
        )
        assert response.status_code == 200
        assert calls == ["fallback.test"]

        # 锁定 primary 路由：它挂了也不允许 fallback，直接返回上游错误（502 映射）
        calls.clear()
        response = await client.post(
            "/v1/chat/completions",
            headers=auth_headers,
            json={
                "model": "smart::primary::primary-model",
                "messages": [{"role": "user", "content": "hi"}],
            },
        )
        assert response.status_code == 502
        # max_attempts_per_route=2：primary 被尝试 2 次（502 可重试），没有一次打到 fallback
        assert calls == ["primary.test", "primary.test"]

        # 供应商 / 模型名与配置不匹配：过滤后没有可用路由，返回 503 no_healthy_route
        response = await client.post(
            "/v1/chat/completions",
            headers=auth_headers,
            json={
                "model": "smart::primary::nonexistent-model",
                "messages": [{"role": "user", "content": "hi"}],
            },
        )
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "no_healthy_route"


# ============================================================================
# /v1/models 与 /admin 接口
# ============================================================================


# 功能点：/v1/models 同时返回别名和「别名::供应商::模型」两种形态，
# 按名称排序；具体形态带 provider / upstream_model 元信息。
@pytest.mark.asyncio
async def test_models_lists_aliases_and_explicit_route_ids(tmp_path, auth_headers):
    # 只读本地配置，不应该访问上游
    def handler(_: httpx.Request) -> httpx.Response:
        raise AssertionError("Model listing must not call an upstream provider")

    config = make_config(tmp_path / "gateway.db")
    async with gateway_client(config, handler) as client:
        body = (await client.get("/v1/models", headers=auth_headers)).json()
        # OpenAI 列表格式
        assert body["object"] == "list"
        ids = [item["id"] for item in body["data"]]
        # 排序后别名在前，具体路由形态跟在各自别名后面
        assert ids == [
            "smart",
            "smart::primary::primary-model",
            "smart::fallback::fallback-model",
        ]
        by_id = {item["id"]: item for item in body["data"]}
        # 别名形态：不暴露供应商和真实模型名
        assert by_id["smart"]["owned_by"] == "llm-gateway"
        assert by_id["smart"]["provider"] is None
        # 具体形态：带路由元信息
        explicit = by_id["smart::primary::primary-model"]
        assert explicit["provider"] == "primary"
        assert explicit["upstream_model"] == "primary-model"
        assert explicit["gateway_alias"] == "smart"


# 功能点：/admin/routes 返回全部模型路由配置和熔断状态快照。
# 初始状态：没有熔断记录时 circuits 为空，models 包含配置中的别名。
@pytest.mark.asyncio
async def test_admin_routes_returns_configuration_and_circuits(tmp_path, auth_headers):
    def handler(_: httpx.Request) -> httpx.Response:
        raise AssertionError("admin/routes must not call an upstream provider")

    config = make_config(tmp_path / "gateway.db")
    async with gateway_client(config, handler) as client:
        routes = (await client.get("/admin/routes", headers=auth_headers)).json()
        # 路由配置：模型别名及其策略、路由列表
        smart = routes["models"]["smart"]
        assert smart["strategy"] == "priority"
        assert [route["provider"] for route in smart["routes"]] == ["primary", "fallback"]
        # 初始没有失败记录，熔断快照为空
        assert routes["circuits"] == {}


# ============================================================================
# 流式客户端断开
# ============================================================================


# 功能点：流式转发过程中客户端断开 → 停止读取上游、关闭连接，用量记录为
# cancelled / 499。
# 实现说明：httpx.ASGITransport 进程内调用时，客户端提前退出响应上下文并不会
# 取消网关侧的生成器协程（没有真实的 TCP 断开），所以这里不走 HTTP 入口，
# 而是直接驱动 GatewayService.stream() 返回的生成器，并用一个
# is_disconnected() 恒为 True 的假请求对象模拟断开。
@pytest.mark.asyncio
async def test_stream_client_disconnect_records_cancelled_499(tmp_path, auth_headers):
    # 上游模拟：返回一个持续的 SSE 流（每块之间有短暂停顿，模拟逐字生成）
    async def slow_stream():
        for _ in range(20):
            yield b'data: {"choices":[{"delta":{"content":"x"}}]}\n\n'
            await asyncio.sleep(0.01)

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=slow_stream(), headers={"content-type": "text/event-stream"}
        )

    # 不用 conftest 的 gateway_client（它只覆盖 HTTP 入口场景）：这里直接驱动
    # GatewayService.stream() 返回的生成器，所以要自己注入 MockTransport 上游客户端
    config = make_config(tmp_path / "gateway.db")
    upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    app: FastAPI = create_app(config, http_client=upstream_client)
    async with app.router.lifespan_context(app):
        gateway: GatewayService = app.state.gateway
        usage_repo = app.state.usage

        class DisconnectedClient:
            # 模拟客户端已断开的 Request：gateway.stream 每转发一块前都会检查它
            @staticmethod
            def is_disconnected() -> asyncio.Future[bool]:
                future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
                future.set_result(True)
                return future

        iterator, request_id = await gateway.stream(
            "chat",
            {"model": "smart", "messages": [{"role": "user", "content": "hi"}], "stream": True},
            "test-identity",
            (None, None),
            DisconnectedClient(),  # type: ignore[arg-type]
        )
        # 驱动生成器：第一块到来前就会命中断开检查，提前返回
        async for _ in iterator:
            pass

        # 用量记录：cancelled / 499；上游流没有读完，也不该是 success
        records = await usage_repo.recent()
        assert records[0]["request_id"] == request_id
        assert records[0]["status"] == "cancelled"
        assert records[0]["status_code"] == 499
    await upstream_client.aclose()


# ============================================================================
# 配置校验
# ============================================================================


# 功能点：production 环境的强制配置项（宪法原则 III）。
# 缺少 api_keys / admin_api_keys / 限流未开启时，配置校验直接失败。
def test_production_config_requires_keys_and_rate_limit(tmp_path: Path):
    def base(**overrides: Any) -> dict[str, Any]:
        raw: dict[str, Any] = {
            "environment": "production",
            "providers": {"p": {"base_url": "https://p.test"}},
            "models": {"smart": {"routes": [{"provider": "p", "model": "m"}]}},
        }
        raw.update(overrides)
        return raw

    # 三项都不满足 → 三条校验都会触发（Pydantic 报出全部错误，这里只断言第一条）
    with pytest.raises(ValueError, match="api_keys"):
        GatewayConfig.model_validate(base())
    # 只补 api_keys → admin_api_keys 校验失败
    with pytest.raises(ValueError, match="admin_api_keys"):
        GatewayConfig.model_validate(base(api_keys=["client-key"]))
    # 补齐两把 Key 但限流显式关闭 → rate_limit 校验失败
    # （rate_limit.enabled 默认为 True，必须显式传 enabled: false 才触发）
    with pytest.raises(ValueError, match="rate_limit"):
        GatewayConfig.model_validate(
            base(
                api_keys=["client-key"],
                admin_api_keys=["admin-key"],
                rate_limit={"enabled": False, "requests_per_minute": 60, "burst": 10},
            )
        )
    # 限流开启但指标端点未鉴权（metrics.enabled 默认 true、auth_required 默认 false）
    # → 第四条底线触发：指标含业务敏感信息，生产必须鉴权
    with pytest.raises(ValueError, match="metrics.auth_required"):
        GatewayConfig.model_validate(
            base(
                api_keys=["client-key"],
                admin_api_keys=["admin-key"],
                rate_limit={"enabled": True, "requests_per_minute": 60, "burst": 10},
            )
        )
    # 全部满足（含指标鉴权）→ 校验通过
    config = GatewayConfig.model_validate(
        base(
            api_keys=["client-key"],
            admin_api_keys=["admin-key"],
            rate_limit={"enabled": True, "requests_per_minute": 60, "burst": 10},
            metrics={"enabled": True, "auth_required": True},
        )
    )
    assert config.environment == "production"


# 功能点：路由引用了未定义的供应商时，配置校验失败（fail fast，启动即报错）。
def test_routes_referencing_unknown_providers_are_rejected():
    with pytest.raises(ValueError, match="unknown providers"):
        GatewayConfig.model_validate(
            {
                "providers": {"real": {"base_url": "https://real.test"}},
                "models": {
                    "smart": {"routes": [{"provider": "ghost", "model": "m"}]}
                },
            }
        )


# 功能点：流式检查点不存在时返回 OpenAI 风格 404。
@pytest.mark.asyncio
async def test_stream_checkpoint_not_found_returns_404(tmp_path, auth_headers):
    def handler(_: httpx.Request) -> httpx.Response:
        raise AssertionError("checkpoint lookup must not call an upstream provider")

    config = make_config(tmp_path / "gateway.db")
    async with gateway_client(config, handler) as client:
        response = await client.get(
            "/v1/streams/req_doesnotexist/checkpoint", headers=auth_headers
        )
        assert response.status_code == 404
        body = response.json()
        assert body["error"]["type"] == "invalid_request_error"
        assert body["error"]["code"] == "checkpoint_not_found"


# 功能点：流式路由错误（别名不存在）发生在 HTTP 200 响应头已发出之后，
# 以 SSE 错误事件 + [DONE] 返回，而不是改变状态码。
@pytest.mark.asyncio
async def test_stream_unknown_model_yields_sse_error(tmp_path, auth_headers):
    def handler(_: httpx.Request) -> httpx.Response:
        raise AssertionError("unknown model must not call an upstream provider")

    config = make_config(tmp_path / "gateway.db")
    async with gateway_client(config, handler) as client:
        async with client.stream(
            "POST",
            "/v1/chat/completions",
            headers=auth_headers,
            json={"model": "nope", "messages": [{"role": "user", "content": "hi"}], "stream": True},
        ) as response:
            # 响应头已发出，状态码仍是 200
            assert response.status_code == 200
            body = (await response.aread()).decode()
        # 错误以 SSE 事件形式给出（json.dumps 默认带空格分隔），并带有结束标记
        assert '"type": "invalid_request_error"' in body
        assert '"code": "model_not_found"' in body
        assert "data: [DONE]" in body
        # 用量记录同步为 error / 404
        usage = (await client.get("/admin/usage", headers=auth_headers)).json()["data"][0]
        assert usage["status"] == "error"
        assert usage["status_code"] == 404
        assert usage["requested_model"] == "nope"
