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


# 把 API Key（或客户端 IP）转成 16 位十六进制指纹。
# 参数 value：原始字符串；为空时返回 "anonymous"（匿名）
# 返回值：SHA-256 摘要的前 16 个十六进制字符
# 为什么不直接用原始 Key：数据库和日志里只保存指纹，即使数据库泄露也拿不到真实 Key；
# 同一个 Key 每次算出的指纹都相同，所以仍可以用来区分调用方、做限流和用量统计。
def key_fingerprint(value: str | None) -> str:
    if not value:
        return "anonymous"
    return hashlib.sha256(value.encode()).hexdigest()[:16]


# FastAPI 依赖函数：校验请求携带的 API Key。
# 参数：
#   request       当前请求，用来读取 app.state.config 里配置的合法 Key 列表和客户端地址
#   authorization 请求头 Authorization 的值；FastAPI 根据参数名自动读取对应请求头
#   x_api_key     请求头 x-api-key 的值；FastAPI 会自动把参数名里的下划线转成连字符
# 返回值：调用方身份指纹（字符串）
# 可能抛出：GatewayError（401，invalid_api_key），表示缺少 Key 或 Key 不正确
async def authenticate(
    request: Request,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> str:
    # 取出配置中所有非空的合法 Key（SecretStr 需要 get_secret_value() 才能拿到明文），
    # 过滤掉空串，避免 ${ENV:-} 展开成空值时被当成一个“空密码”放行
    configured = [
        item.get_secret_value() for item in request.app.state.config.api_keys if item.get_secret_value()
    ]
    # 没有配置任何 Key 时，表示网关不开启鉴权（适合本地开发）。
    # 这时用客户端 IP 的指纹作为身份，限流仍能按来源 IP 区分。
    if not configured:
        return key_fingerprint(request.client.host if request.client else None)

    # 默认取 x-api-key；如果同时带了 Bearer 形式的 Authorization 头，以 Authorization 为准
    supplied = x_api_key
    # lower() 让 "Bearer" / "bearer" 大小写都能识别；[7:] 去掉 "bearer " 这 7 个字符
    if authorization and authorization.lower().startswith("bearer "):
        supplied = authorization[7:].strip()

    # 管理会话 Cookie 通道（specs/003）：业务 Key 不匹配时，若请求携带有效的
    # 管理会话（gw_admin_session），以管理员会话身份通过业务鉴权——
    # 控制台的 Prompt 模板管理页需要读写 /v1/prompts（业务 Key 与管理 Key
    # 是两套体系，管理员不该为了用控制台再配一份业务 Key）。
    # 会话指纹进入用量记录，与普通调用方同口径可追溯。
    if not supplied or not any(hmac.compare_digest(supplied, candidate) for candidate in configured):
        store = getattr(request.app.state, "session_store", None)
        if store is not None:
            session_cookie = request.cookies.get("gw_admin_session")
            if session_cookie:
                fingerprint = store.validate(session_cookie)
                if fingerprint is not None:
                    return fingerprint
        raise GatewayError(
            "Invalid or missing API key",
            status_code=401,
            error_type="authentication_error",
            code="invalid_api_key",
        )
    return key_fingerprint(supplied)


async def authenticate_admin(
    request: Request,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> str:
    """Authenticate administrative endpoints with a separate key set.

    双通道（specs/002 R-8 顺序）：header（Bearer / x-api-key，脚本与监控通道，
    零破坏）优先；header 缺失时凭 Cookie gw_admin_session 走内存会话校验
    （浏览器通道，见 app/core/session.py）。
    """
    configured = [
        item.get_secret_value()
        for item in request.app.state.config.admin_api_keys
        if item.get_secret_value()
    ]
    supplied = x_api_key
    if authorization and authorization.lower().startswith("bearer "):
        supplied = authorization[7:].strip()
    if supplied and any(hmac.compare_digest(supplied, candidate) for candidate in configured):
        return key_fingerprint(supplied)

    # ── Cookie 会话通道（specs/002-console-react FR-005）──────────────
    # header 无效或缺失时尝试会话 Cookie；会话校验通过返回该会话
    # 关联的指纹（登录密钥的指纹）。store 不存在时（旧调用形态）跳过，
    # 保持既有行为——空 admin_api_keys 的开发模式分支在下方原样保留
    store = getattr(request.app.state, "session_store", None)
    if store is not None and not configured:
        # 开发模式且无管理密钥：沿用下方既有放行/503 逻辑
        pass
    elif store is not None:
        session_cookie = request.cookies.get("gw_admin_session")
        if session_cookie:
            fingerprint = store.validate(session_cookie)
            if fingerprint is not None:
                return fingerprint

    if not configured:
        if request.app.state.config.environment == "production":
            raise GatewayError(
                "Admin API is not configured",
                status_code=503,
                error_type="configuration_error",
                code="admin_auth_not_configured",
            )
        return await authenticate(request, authorization, x_api_key)
    if not supplied or not any(hmac.compare_digest(supplied, candidate) for candidate in configured):
        raise GatewayError(
            "Invalid or missing admin API key",
            status_code=401,
            error_type="authentication_error",
            code="invalid_admin_api_key",
        )
    return key_fingerprint(supplied)
