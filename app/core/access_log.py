# ============================================================================
# 访问日志中间件：为每个业务请求输出一行结构化访问日志。
#
# 在整体架构中的位置：
#   在 app/main.py 的 create_app 中通过 app.add_middleware 注册，包裹全部路由。
#   请求进入时记下开始时间，响应返回后输出一行：
#     request_id=... identity=... model=... path=... status=... duration_ms=...
#   其中 request_id / identity / model 由路由层和 GatewayService 写入
#   request.state（见 app/api/routes.py 与 app/services/gateway.py），
#   中间件只负责读取和计时，不解析请求体。
#
# 设计决策（research.md R-4）：
#   - BaseHTTPMiddleware 是 Starlette 官方中间件形态，不引入新抽象层
#   - key=value 单行日志贴合仓库现有 logging 配置（不引入 JSON 日志依赖），
#     运维复用同一套日志管道
#   - 噪音路径（健康/就绪/指标探针）直接放行不记日志，避免高频探针刷屏
#   - 流式请求的日志在流真正结束后输出（BaseHTTPMiddleware 的
#     call_next 在响应体全部发送后才返回）
#
# 安全（宪法原则 V 硬性要求）：
#   日志字段中只有身份指纹（SHA-256 前 16 位），任何情况下都不出现明文
#   API Key——指纹在 app/core/security.py 的鉴权阶段就已生成，中间件
#   从 request.state 读到的天然是指纹。
# ============================================================================

from __future__ import annotations

import logging
import time

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

logger = logging.getLogger(__name__)

# 不记录访问日志的路径：健康/就绪探针和指标端点自身。
# 探针通常按秒级频率访问，记录它们只会淹没有价值的业务日志
QUIET_PATHS = {"/healthz", "/readyz", "/metrics"}


class AccessLogMiddleware(BaseHTTPMiddleware):
    # dispatch 是 BaseHTTPMiddleware 的扩展点：每个请求经过这里一次。
    # 参数：
    #   request  当前请求
    #   call_next 调用下一层（路由）的函数，返回响应
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.url.path in QUIET_PATHS:
            return await call_next(request)
        # perf_counter 高精度计时，不受系统时间调整影响
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            # 路由层抛出的未处理异常（理论上 GatewayError 都被全局处理器接住，
            # 这里兜底服务器内部错误）：仍然记一行日志再向上抛，
            # 保证“每个请求都有日志”的排障承诺
            duration_ms = round((time.perf_counter() - started) * 1000, 3)
            logger.info(
                "access request_id=%s identity=%s model=%s path=%s status=%s duration_ms=%s",
                getattr(request.state, "request_id", "-"),
                getattr(request.state, "identity", "-"),
                getattr(request.state, "model", "-"),
                request.url.path,
                500,
                duration_ms,
            )
            raise
        duration_ms = round((time.perf_counter() - started) * 1000, 3)
        # request.state 上的值由业务层写入（鉴权依赖写 identity，路由写 model，
        # GatewayService 写 request_id）；鉴权失败等早期退出的请求拿不到，
        # 用 "-" 占位保证字段位置稳定，便于日志解析
        logger.info(
            "access request_id=%s identity=%s model=%s path=%s status=%s duration_ms=%s",
            getattr(request.state, "request_id", "-"),
            getattr(request.state, "identity", "-"),
            getattr(request.state, "model", "-"),
            request.url.path,
            response.status_code,
            duration_ms,
        )
        return response
