# ============================================================================
# 应用入口模块：组装 FastAPI 应用，把各个组件创建出来并挂到 app.state 上。
#
# 启动方式：uvicorn app.main:app，uvicorn 会导入本模块底部的全局变量 app。
#
# 组件依赖关系（在 lifespan 中按顺序创建）：
#   GatewayConfig ─┬─► PromptRepository   Prompt 模板存储与渲染（SQLite）
#                  ├─► UsageRepository    用量 / 成本 / 流式检查点记录（SQLite，与上面共用一个库文件）
#                  ├─► ModelRouter        模型别名 → 候选路由，熔断状态
#                  ├─► UpstreamClient     调用上游供应商的 HTTP 客户端
#                  ├─► InMemoryRateLimiter 入口限流
#                  └─► GatewayService     核心编排，组合上面的组件完成一次请求
#
# create_app 做成工厂函数而不是直接创建全局应用，是为了让测试可以传入自定义配置和
# 模拟的 HTTP 客户端（httpx.MockTransport），不需要真的去请求上游供应商。
# ============================================================================

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app import __version__
from app.api import management, runtime
from app.api.routes import router
from app.config import GatewayConfig, RateLimitConfig, load_config
from app.core.access_log import AccessLogMiddleware
from app.core.errors import GatewayError, gateway_error_handler
from app.core.metrics import MetricsRegistry
from app.core.rate_limit import InMemoryRateLimiter
from app.core.session import AdminSessionStore
from app.services.gateway import GatewayService
from app.services.prompts import PromptRepository
from app.services.retention import RetentionService
from app.services.router import ModelRouter
from app.services.upstream import UpstreamClient
from app.services.usage import UsageRepository

# 全局日志配置：INFO 级别，格式为“时间 级别 日志器名称 消息”
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)


# 创建并返回 FastAPI 应用。
# 参数：
#   config       网关配置；不传则调用 load_config() 从 YAML 文件加载
#   http_client  可选的 httpx.AsyncClient；测试时传入带 MockTransport 的客户端，
#                生产环境不传，由 UpstreamClient 自己创建
# 返回值：配置好路由、异常处理器和生命周期钩子的 FastAPI 实例
def create_app(
    config: GatewayConfig | None = None,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> FastAPI:
    # 配置在创建应用时就加载，配置错误会在导入阶段直接报错（快速失败）
    gateway_config = config or load_config()

    # lifespan（生命周期）钩子：yield 之前的代码在服务启动时执行，yield 之后的代码在服务关闭时执行。
    # 数据库初始化、HTTP 连接池创建这类异步资源都应该放在这里，而不是模块导入时执行。
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        database_path = Path(gateway_config.database_url)
        # 确保数据库所在目录存在（例如 data/），否则 SQLite 无法创建库文件
        database_path.parent.mkdir(parents=True, exist_ok=True)
        prompts = PromptRepository(str(database_path))
        usage = UsageRepository(str(database_path), gateway_config)
        # 建表（CREATE TABLE IF NOT EXISTS），重复启动不会出错
        await prompts.initialize()
        await usage.initialize()
        model_router = ModelRouter(gateway_config)
        upstream = UpstreamClient(gateway_config, http_client)
        # 后台数据保留清理任务：周期删除过期用量记录与流式检查点（FR-018）
        retention_task = asyncio.create_task(
            RetentionService(str(database_path), gateway_config).run()
        )

        # 把组件挂到 app.state 上，路由函数和依赖通过 request.app.state.xxx 取用。
        # 这是一种简单的依赖注入方式：整个应用共享同一份实例（单例）
        app.state.config = gateway_config
        app.state.prompts = prompts
        app.state.usage = usage
        app.state.model_router = model_router
        app.state.upstream = upstream
        app.state.rate_limiter = InMemoryRateLimiter(gateway_config.rate_limit)
        # 指标注册表：进程内聚合，与限流/熔断同级的轻量组件（宪法原则 V）
        app.state.metrics = MetricsRegistry()
        # 管理控制台会话存储（/admin/session 三端点读写）与登录限速器：
        # 会话在进程内存（重启即全员登出，单副本边界）；登录限速复用业务
        # 限流器的令牌桶，但独立实例、按来源 IP 指纹计数，只保护登录端点
        app.state.session_store = AdminSessionStore(gateway_config.console.session_ttl_seconds)
        app.state.login_limiter = InMemoryRateLimiter(
            RateLimitConfig(
                requests_per_minute=gateway_config.console.login_rate_per_minute,
                # burst 与分钟速率同值：允许 N 次瞬时突发后进入分钟速率
                burst=gateway_config.console.login_rate_per_minute,
            )
        )
        app.state.gateway = GatewayService(
            gateway_config, model_router, upstream, prompts, usage, metrics=app.state.metrics
        )
        app.state.app_limiter = InMemoryRateLimiter(RateLimitConfig())
        await runtime.restore(app.state)
        # 服务运行期间停在这里
        yield
        # 关闭顺序：先取消后台任务（清理任务可能正在删行，等它退出再关连接池），
        # gather + return_exceptions=True 吞掉取消引发的 CancelledError，实现优雅退出
        retention_task.cancel()
        await asyncio.gather(retention_task, return_exceptions=True)
        # 服务关闭时释放上游 HTTP 连接池
        await upstream.close()

    app = FastAPI(
        title="Unified LLM Gateway",
        version=__version__,
        description="OpenAI-compatible multi-model gateway for Agent Engineering Platforms.",
        lifespan=lifespan,
    )
    # 注册全局异常处理器：所有 GatewayError 统一转成 OpenAI 风格的错误 JSON。
    # 类型忽略说明：Starlette 的 ExceptionHandler 联合类型要求处理函数同时兼容
    # Request / WebSocket 两种入口，网关只服务 HTTP，按 HTTP 形态实现即可
    app.add_exception_handler(GatewayError, gateway_error_handler)  # type: ignore[arg-type]

    # 访问日志中间件：每个业务请求一行结构化日志（宪法原则 V：
    # 只记指纹不记明文 Key；噪音路径排除见 app/core/access_log.py）
    app.add_middleware(AccessLogMiddleware)

    # 请求体校验失败时（Pydantic 校验不通过，例如缺少 model 字段），FastAPI 默认返回
    # {"detail": [...]} 格式。这里改写成 OpenAI 风格的错误对象，让客户端 SDK 能统一解析；
    # 原始的校验错误列表放在 details 字段里，方便定位是哪个字段出错。
    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        if request.url.path.startswith(("/admin/config/", "/admin/apps", "/admin/keys")):
            field = ".".join(map(str, exc.errors()[0]["loc"]))
            return JSONResponse({"error": {"message": f"请检查字段 {field} 的格式和取值"}}, status_code=422)
        return JSONResponse(
            {
                "error": {
                    "message": "Invalid request",
                    "type": "invalid_request_error",
                    "param": None,
                    "code": "validation_error",
                    "details": exc.errors(),
                }
            },
            status_code=422,
        )

    # 挂载 app/api/routes.py 中定义的全部接口。
    # /metrics 的 enabled / auth_required 开关在路由函数内部检查
    # （新版 FastAPI 的 include_router 打包 _IncludedRouter，路由表层面无法条件摘除）
    app.include_router(router)
    app.include_router(management.router)
    app.include_router(runtime.router)

    # SPA 静态托管（specs/003）：必须在 API 路由之后注册——
    # catch-all 只兜 /console 前缀，/v1、/admin、/metrics 永不被吞（R-6）。
    # enabled=false 时不注册（/console 404）；产物缺失在运行时降级 404 + 告警
    from app.api.spa import register_spa

    register_spa(app, enabled=gateway_config.console.enabled)
    return app


# 模块级应用实例，供 uvicorn app.main:app 使用。
# 注意：导入本模块时就会执行 load_config()，所以导入前需要确保配置文件可用
# （找不到 gateway.yaml 时会兜底使用 gateway.example.yaml，见 app/config.py）。
app = create_app()
