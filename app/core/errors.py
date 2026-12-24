# ============================================================================
# 错误模块：定义网关统一的异常类型，以及把异常转换成 HTTP 响应的处理器。
#
# 设计要点：
#   - 网关对外宣称“OpenAI 兼容”，所以错误响应体也采用 OpenAI 的格式：
#       {"error": {"message": ..., "type": ..., "param": ..., "code": ...}}
#     这样客户端用 OpenAI SDK 调用网关时，SDK 能正确解析出错误信息并抛出对应异常。
#   - 业务代码只需要 raise GatewayError(...)，由 app/main.py 注册的 gateway_error_handler
#     统一转成 JSON 响应；流式场景下由 GatewayService._sse_error 转成 SSE 事件。
# ============================================================================

from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse


# 网关所有业务异常的基类。
# 参数：
#   message     人类可读的错误描述，对应 error.message
#   status_code 返回给客户端的 HTTP 状态码，默认 500
#   error_type  错误大类，对应 error.type，例如 invalid_request_error、authentication_error、
#               rate_limit_error、upstream_error
#   code        更细的机器可读错误码，对应 error.code，例如 model_not_found、invalid_api_key
#   param       导致错误的请求参数名，对应 error.param，例如 "model"
#   details     附加细节（任意可 JSON 序列化的对象），有值时放进 error.details，便于排查
# 参数列表中的 "*" 表示其后的参数必须用关键字传入，避免位置参数传错顺序。
class GatewayError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status_code: int = 500,
        error_type: str = "gateway_error",
        code: str | None = None,
        param: str | None = None,
        details: Any = None,
    ) -> None:
        # 调用父类构造函数，让 str(exc) 和日志里能显示 message
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_type = error_type
        self.code = code
        self.param = param
        self.details = details


# 上游供应商调用失败时抛出的异常（网络错误、超时、上游返回非 2xx 等）。
# 默认状态码 502 Bad Gateway，含义是“网关自身正常，但上游服务出了问题”。
# retryable 标记这次失败是否值得重试：
#   True  = 临时性故障（超时、429、5xx 等），GatewayService 会退避后重试同一路由
#   False = 重试也不会成功（如 400 参数错误、401 Key 错误），直接切换到下一条路由
class UpstreamError(GatewayError):
    def __init__(
        self, message: str, *, status_code: int = 502, retryable: bool = False, details: Any = None,
        upstream_status: int | None = None, reason: str = "invalid_response",
    ):
        self.upstream_status = upstream_status
        self.reason = reason
        super().__init__(message, status_code=status_code, error_type="upstream_error", details=details)
        self.retryable = retryable


# 结构化输出校验失败：模型返回的内容不是合法 JSON，或不符合请求里给定的 JSON Schema。
# 固定使用 422 Unprocessable Entity（无法处理的实体），表示上游调用成功了，但输出内容不合格。
# GatewayService.call_json 捕获它后，会在允许的修复次数内把错误反馈给模型重新生成。
class StructuredOutputError(GatewayError):
    def __init__(self, message: str, *, details: Any = None):
        super().__init__(
            message,
            status_code=422,
            error_type="structured_output_error",
            code="invalid_model_output",
            details=details,
        )


# 把 GatewayError 转成 OpenAI 风格的错误字典。
# 参数 error：任意 GatewayError 或其子类实例
# 返回值：形如 {"error": {"message", "type", "param", "code", ["details"]}} 的字典
# 普通 JSON 响应和 SSE 流式错误事件共用这个函数，保证两种场景下的错误格式一致。
def error_payload(error: GatewayError) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "error": {
            "message": error.message,
            "type": error.error_type,
            "param": error.param,
            "code": error.code,
        }
    }
    # details 是网关扩展字段，OpenAI 原生格式里没有，只在有值时才加，保持响应简洁
    if error.details is not None:
        payload["error"]["details"] = error.details
    return payload


# FastAPI 全局异常处理器：任何路由或依赖中抛出的 GatewayError 都会走到这里。
# 在 app/main.py 中通过 app.add_exception_handler(GatewayError, gateway_error_handler) 注册。
# 第一个参数是当前请求对象，这里用不到，所以命名为 "_"。
async def gateway_error_handler(_: Request, error: GatewayError) -> JSONResponse:
    # 429（请求过多）时附带 Retry-After 响应头，告诉客户端至少等 1 秒再重试；
    # OpenAI SDK 等客户端会读取这个头来决定自动重试的等待时间
    headers = {"Retry-After": "1"} if error.status_code == 429 else None
    return JSONResponse(error_payload(error), status_code=error.status_code, headers=headers)
