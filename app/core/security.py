# ============================================================================
# 鉴权模块：校验调用方的 API Key，并为每个调用方生成一个不可逆的身份指纹。
#
# 在整体架构中的位置：
#   authenticate 作为 FastAPI 依赖（Depends）注入到 app/api/routes.py 的各个接口中，
#   返回的身份指纹会继续交给限流器（按身份计数）和用量记录（usage_events.api_key_hash 字段）。
#
# 支持两种传 Key 的方式，兼容不同客户端：
#   - Authorization: Bearer <key>   （OpenAI SDK 的默认方式）
#   - x-api-key: <key>              （Anthropic 等风格的客户端常用）
# ============================================================================

from __future__ import annotations

import hashlib
import hmac

from fastapi import Header, Request

from app.core.errors import GatewayError
from app.services.access import managed_identity


# 把 API Key（或客户端 IP）转成 16 位十六进制指纹。
# 参数 value：原始字符串；为空时返回 "anonymous"（匿名）
# 返回值：SHA-256 摘要的前 16 个十六进制字符
# 为什么不直接用原始 Key：数据库和日志里只保存指纹，即使数据库泄露也拿不到真实 Key；
# 同一个 Key 每次算出的指纹都相同，所以仍可以用来区分调用方、做限流和用量统计。
def key_fingerprint(value: str | None) -> str:
    if not value:
        return "anonymous"
    return hashlib.sha256(value.encode()).hexdigest()[:16]


def supplied_key(authorization: str | None, x_api_key: str | None) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return x_api_key


async def authenticate(
    request: Request,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> str:
    """业务调用一律验证托管密钥，控制台会话只用于读取目录和管理模板。"""
    key = supplied_key(authorization, x_api_key)
    path = request.url.path
    if path.startswith(("/v1/prompts", "/v1/streams/")):
        if not key or any(
            hmac.compare_digest(key, k.get_secret_value()) for k in request.app.state.config.admin_api_keys
        ):
            return await authenticate_admin(request, authorization, x_api_key)
    if key:
        return await managed_identity(request, key)
    if path == "/v1/models" and not authorization and x_api_key is None:
        cookie = request.cookies.get("gw_admin_session")
        if cookie:
            identity = request.app.state.session_store.validate(cookie)
            if identity:
                return identity
    raise GatewayError(
        "Invalid or missing API key",
        status_code=401,
        error_type="authentication_error",
        code="invalid_api_key",
    )


async def authenticate_admin(
    request: Request,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> str:
    configured = [
        k.get_secret_value() for k in request.app.state.config.admin_api_keys if k.get_secret_value()
    ]
    if not configured:
        raise GatewayError(
            "请先配置管理员密钥",
            status_code=503,
            error_type="configuration_error",
            code="admin_auth_not_configured",
        )
    key = supplied_key(authorization, x_api_key)
    if key and any(hmac.compare_digest(key, candidate) for candidate in configured):
        return key_fingerprint(key)
    if authorization is None and x_api_key is None:
        cookie = request.cookies.get("gw_admin_session")
        if cookie:
            identity = request.app.state.session_store.validate(cookie)
            if identity:
                return identity
    raise GatewayError(
        "Invalid or missing admin API key",
        status_code=401,
        error_type="authentication_error",
        code="invalid_admin_api_key",
    )
