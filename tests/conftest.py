# ============================================================================
# 测试公共设施（conftest.py 是 pytest 的约定文件名，里面的 fixture 会自动对同目录的测试生效）。
#
# 测试思路：完全不访问真实的模型供应商。
#   - 上游：用 httpx.MockTransport 拦截网关发往上游的所有 HTTP 请求，交给测试里的 handler 函数
#     返回伪造的响应，这样可以精确模拟限流、错误输出、SSE 流等各种上游行为
#   - 网关：用 httpx.ASGITransport 直接在进程内调用 FastAPI 应用，不需要启动真实的服务端口
# ============================================================================

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.config import GatewayConfig
from app.main import create_app


# 构造测试用的网关配置。
# 参数：
#   database   SQLite 文件路径；测试中传 pytest 的 tmp_path（每个测试独立的临时目录），
#              保证测试之间数据互不干扰
#   overrides  要覆盖的顶层配置项，例如 rate_limit={...}、models={...}
# 返回值：校验通过的 GatewayConfig
# 默认配置的特点：
#   - 客户端 API Key 为 test-key（与下面 auth_headers fixture 对应）
#   - 退避等待时间为 0，重试时不真的 sleep，让测试跑得快
#   - 默认关闭限流，避免影响其他测试；限流测试会单独打开
#   - 模型别名 smart 按优先级路由：primary（primary.test）优先，fallback（fallback.test）备用
#   - 价格：primary-model 输入 1 / 输出 2，fallback-model 输入 3 / 输出 4（美元每百万 Token）
def make_config(database: Path, **overrides: Any) -> GatewayConfig:
    raw: dict[str, Any] = {
        "api_keys": ["test-key"],
        "admin_api_keys": ["test-admin"],
        "database_url": str(database),
        "structured_output_retries": 1,
        "retry": {"max_attempts_per_route": 2, "base_delay_seconds": 0, "max_delay_seconds": 0},
        "circuit_breaker": {"failure_threshold": 5, "cooldown_seconds": 30},
        "rate_limit": {"enabled": False, "requests_per_minute": 100, "burst": 100},
        "providers": {
            "primary": {"base_url": "https://primary.test", "api_key": "upstream-a"},
            "fallback": {"base_url": "https://fallback.test", "api_key": "upstream-b"},
        },
        "models": {
            "smart": {
                "strategy": "priority",
                "routes": [
                    {"provider": "primary", "model": "primary-model", "api": "both"},
                    {"provider": "fallback", "model": "fallback-model", "api": "both"},
                ],
            }
        },
        "pricing": {
            "primary-model": {"input_per_million": 1, "output_per_million": 2},
            "fallback-model": {"input_per_million": 3, "output_per_million": 4},
        },
    }
    # 浅覆盖：传入的顶层键整体替换默认值（例如传 models 会替换掉整个 models 段）
    raw.update(overrides)
    return GatewayConfig.model_validate(raw)


# 创建一个能调用网关的测试客户端（异步上下文管理器，用法：async with gateway_client(...) as client）。
# 参数：
#   config   网关配置
#   handler  模拟上游的函数：接收网关发往上游的 httpx.Request，返回伪造的 httpx.Response
# 产出：一个 httpx.AsyncClient，请求会直接打到进程内的 FastAPI 应用
@asynccontextmanager
async def gateway_client(
    config: GatewayConfig,
    handler: Callable[[httpx.Request], httpx.Response],
) -> AsyncIterator[httpx.AsyncClient]:
    # 网关调用上游用的客户端：MockTransport 把每个请求转交给 handler，不会产生真实的网络请求
    upstream_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    # 把模拟的上游客户端注入网关（这就是 create_app 设计成工厂函数并提供 http_client 参数的原因）
    app = create_app(config, http_client=upstream_client)
    # 手动触发应用的 lifespan：ASGITransport 不会自动执行启动 / 关闭钩子，
    # 不这样做的话，数据库不会建表，app.state 上也不会有各个组件
    async with app.router.lifespan_context(app):
        import aiosqlite

        from app.migrate_config import import_keys

        async with aiosqlite.connect(config.database_url) as db:
            await import_keys(db, config)
            await db.commit()
        # ASGITransport：让 httpx 客户端直接调用 ASGI 应用；base_url 只是占位，不会真的解析这个域名
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://gateway.test") as client:
            yield client
    # 测试结束后关闭模拟上游客户端。它是外部传入的，UpstreamClient.close() 不会替我们关闭它
    await upstream_client.aclose()


# pytest fixture：提供带合法 API Key 的请求头，测试函数只要声明同名参数就会自动注入
@pytest.fixture
def auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer test-key"}
