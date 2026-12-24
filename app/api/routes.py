# ============================================================================
# 路由模块：定义网关对外暴露的全部 HTTP 接口。
#
# 接口分组：
#   - OpenAI 兼容接口：/v1/chat/completions、/v1/responses、/v1/models
#     客户端只要把 OpenAI SDK 的 base_url 改成网关地址就能直接使用
#   - Prompt 模板管理：/v1/prompts 系列接口（创建版本、列表、查询、渲染预览）
#   - 管理与排障：/admin/usage（用量）、/admin/routes（路由与熔断状态）、
#     /v1/streams/{request_id}/checkpoint（流式检查点）
#   - 健康检查：/healthz、/readyz（不需要鉴权）
#
# 本层只做“薄”处理：接收参数 → 调用 app.state 上的服务对象 → 包装响应。
# 业务逻辑都在 app/services 中，便于单独测试。
# ============================================================================

from __future__ import annotations

import hmac
import logging
import time
from datetime import datetime, timezone
from typing import Annotated, Any

import aiosqlite
from fastapi import APIRouter, Cookie, Depends, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, SecretStr

from app.config import GatewayConfig
from app.core.errors import GatewayError
from app.core.metrics import render_prometheus
from app.core.security import authenticate, authenticate_admin, key_fingerprint
from app.schemas import (
    ChatCompletionRequest,
    ModelList,
    ModelObject,
    PromptCreate,
    PromptRecord,
    PromptRender,
    ResponsesRequest,
)
from app.services.access import check_model

# 路由器对象，在 app/main.py 中通过 app.include_router(router) 挂载
router = APIRouter()

logger = logging.getLogger(__name__)


# 组合依赖：先鉴权，再限流。
# 参数：
#   request   当前请求
#   identity  authenticate 依赖返回的调用方身份指纹。
#             Annotated[str, Depends(authenticate)] 的意思是：
#             这个参数的类型是 str，它的值由 FastAPI 先调用 authenticate 计算出来
# 返回值：调用方身份指纹
# 可能抛出：GatewayError 401（鉴权失败）或 429（超出限流）
# 先鉴权后限流的原因：限流需要知道“是谁”，而且未通过鉴权的请求不应该消耗合法用户的令牌。
async def limited_identity(request: Request, identity: Annotated[str, Depends(authenticate)]) -> str:
    # 把身份指纹挂到 request.state，供访问日志中间件在响应阶段读取
    #（中间件无法直接拿到依赖的返回值，state 是唯一的传递通道）
    request.state.identity = identity
    await request.app.state.rate_limiter.check(identity)
    return identity


# 类型别名：接口参数声明为 Identity 类型，就会自动经过“鉴权 + 限流”。
# 不需要身份值的接口用 "_: Identity" 声明，只利用它的检查作用，丢弃返回值。
Identity = Annotated[str, Depends(limited_identity)]
AdminIdentity = Annotated[str, Depends(authenticate_admin)]


# Chat Completions 兼容接口，与 OpenAI 的 POST /v1/chat/completions 用法相同。
# 处理流程：
#   1. FastAPI 用 ChatCompletionRequest 校验请求体
#   2. prepare_body：如果请求里带了 gateway_prompt，渲染 Prompt 模板并注入 messages
#   3. stream=True 走流式（SSE）分支，否则走普通 JSON 分支
# 响应头 X-Request-ID：网关请求 ID，可以用来查用量记录或流式检查点
@router.post("/v1/chat/completions")
async def chat_completions(payload: ChatCompletionRequest, request: Request, identity: Identity):
    # 把模型别名挂到 request.state，供访问日志中间件读取（即使后续路由失败也有值）
    if "model" not in payload.model_fields_set:
        payload.model = request.app.state.config.default_model or ""
    check_model(request, payload.model)
    gateway = request.app.state.gateway
    request.state.model = payload.model
    # exclude_none=True：去掉值为 None 的字段，避免把客户端没填的参数以 null 形式发给上游
    # （有些供应商收到 "temperature": null 会报错）
    body, prompt_meta = await gateway.prepare_body(
        "chat", payload.model_dump(exclude_none=True), payload.gateway_prompt
    )
    if payload.stream:
        # stream() 返回一个异步生成器（还没开始执行）和请求 ID；
        # 生成器的代码要等 StreamingResponse 开始向客户端发送数据时才真正运行
        iterator, request_id = await gateway.stream(
            "chat", body, identity, prompt_meta, request
        )
        return StreamingResponse(
            iterator,
            # SSE（Server-Sent Events，服务器推送事件）的标准 MIME 类型
            media_type="text/event-stream",
            headers={
                "X-Request-ID": request_id,
                # 禁止客户端和中间代理缓存或改写（如压缩）流式内容
                "Cache-Control": "no-cache, no-transform",
                # 告诉 Nginx 不要缓冲响应。否则 Nginx 可能攒够一批数据才转发，
                # 客户端就看不到逐字输出的效果了
                "X-Accel-Buffering": "no",
            },
        )
    # 非流式：等上游返回完整结果（包括可能的重试、故障转移和结构化输出修复）后一次性返回
    # client_request 传给网关服务，让它把 request_id 回写到 request.state（访问日志用）
    result, request_id = await gateway.call_json(
        "chat", body, identity, prompt_meta, client_request=request
    )
    return JSONResponse(result, headers={"X-Request-ID": request_id})


# Responses API 兼容接口，与 OpenAI 的 POST /v1/responses 用法相同。
# 处理流程与 chat_completions 一致，区别只在于 api 参数是 "responses"：
# Prompt 模板注入 instructions 字段，上游路径也是 /v1/responses。
@router.post("/v1/responses")
async def responses(payload: ResponsesRequest, request: Request, identity: Identity):
    if "model" not in payload.model_fields_set:
        payload.model = request.app.state.config.default_model or ""
    check_model(request, payload.model)
    gateway = request.app.state.gateway
    request.state.model = payload.model
    body, prompt_meta = await gateway.prepare_body(
        "responses", payload.model_dump(exclude_none=True), payload.gateway_prompt
    )
    if payload.stream:
        iterator, request_id = await gateway.stream(
            "responses", body, identity, prompt_meta, request
        )
        return StreamingResponse(
            iterator,
            media_type="text/event-stream",
            headers={
                "X-Request-ID": request_id,
                "Cache-Control": "no-cache, no-transform",
                "X-Accel-Buffering": "no",
            },
        )
    result, request_id = await gateway.call_json(
        "responses", body, identity, prompt_meta, client_request=request
    )
    return JSONResponse(result, headers={"X-Request-ID": request_id})


# 列出网关对外公开的模型别名（OpenAI GET /v1/models 兼容格式）。
# 仅返回已授权且启用的别名与具体路由。能力按具体模型返回。
# created 取当前时间，因为别名来自配置文件，并没有真实的创建时间。
@router.get("/v1/models", response_model=ModelList)
async def models(request: Request, _: Identity) -> ModelList:
    now = int(time.time())
    data: list[ModelObject] = []
    allowed = getattr(request.state, "allowed_models", None)
    config: GatewayConfig = request.app.state.config
    for alias, route_config in sorted(config.models.items()):
        if allowed and alias not in allowed:
            continue
        routes=[r for r in route_config.routes if config.providers[r.provider].enabled
                and config.catalog[r.provider][r.model].enabled]
        if not routes:
            continue
        data.append(ModelObject(
            id=alias,
            created=now,
            gateway_alias=alias,
            api=sorted(
                {
                    api
                    for route in routes
                    for api in ([route.api] if route.api != "both" else ["chat", "responses"])
                }
            ),
            selectable=True,
        ))
        for route in routes:
            spec = config.catalog[route.provider][route.model]
            data.append(ModelObject(
                capabilities=sorted(spec.capabilities) if spec.capabilities is not None else None,
                context_window=spec.context_window,
                max_output_tokens=spec.max_output_tokens,
                id=f"{alias}::{route.provider}::{route.model}",
                created=now,
                owned_by=route.provider,
                gateway_alias=alias,
                provider=route.provider,
                upstream_model=route.model,
                api=[route.api] if route.api != "both" else ["chat", "responses"],
                selectable=True,
            ))
    return ModelList(data=data, default_model=next((m.id for m in data if m.id==config.default_model),None))


# 创建 Prompt 模板的新版本，返回 201 Created。
# 同一个 id 每调用一次，版本号加 1；activate 默认为 True，新版本立即成为激活版本。
@router.post("/v1/prompts", response_model=PromptRecord, status_code=201)
async def create_prompt(payload: PromptCreate, request: Request, _: Identity) -> PromptRecord:
    return await request.app.state.prompts.create_version(payload)


# 列出所有模板的所有版本
@router.get("/v1/prompts", response_model=list[PromptRecord])
async def list_prompts(request: Request, _: Identity) -> list[PromptRecord]:
    return await request.app.state.prompts.list()


# 查询单个模板。查询参数 ?version=N 指定版本，不传则返回激活版本；不存在时返回 404
@router.get("/v1/prompts/{prompt_id}", response_model=PromptRecord)
async def get_prompt(
    prompt_id: str, request: Request, _: Identity, version: int | None = None
) -> PromptRecord:
    return await request.app.state.prompts.get(prompt_id, version)


# 只渲染模板、不调用模型，用来预览或调试模板与变量的效果。
# 返回渲染后的文本，以及实际使用的版本号和消息角色
@router.post("/v1/prompts/{prompt_id}/render")
async def render_prompt(
    prompt_id: str, payload: PromptRender, request: Request, _: Identity
) -> dict[str, Any]:
    prompt, content = await request.app.state.prompts.render(prompt_id, payload.variables, payload.version)
    return {"id": prompt.id, "version": prompt.version, "role": prompt.role, "content": content}


# 激活指定历史版本（specs/003 FR-001）。幂等：重复激活同一版本状态不变。
# 契约：specs/003 contracts/prompt-management-api.md 端点 1
class PromptActivateRequest(BaseModel):
    version: int = Field(ge=1)


@router.post("/v1/prompts/{prompt_id}/activate", response_model=PromptRecord)
async def activate_prompt(
    prompt_id: str, payload: PromptActivateRequest, request: Request, _: Identity
) -> PromptRecord:
    return await request.app.state.prompts.activate(prompt_id, payload.version)


# 归档模板（软删除，specs/003 FR-002）：列表隐藏、按 ID 可查、建版本拒绝、
# 注入按不存在处理。幂等；不可逆（恢复 = 新建同内容模板）
@router.delete("/v1/prompts/{prompt_id}", status_code=204)
async def archive_prompt(prompt_id: str, request: Request, _: Identity) -> Response:
    await request.app.state.prompts.archive(prompt_id)
    return Response(status_code=204)


# 管理接口：查询最近的用量记录（Token、成本、延迟、重试等）。
# 查询参数：
#   limit  返回条数，默认 100，范围 1~1000，超出范围 FastAPI 会直接返回 422
#   since  可选起始时间（含），ISO 8601 格式
#   until  可选截止时间（不含），左闭右开区间
@router.get("/admin/usage")
async def usage(
    request: Request,
    _: AdminIdentity,
    limit: int = Query(default=100, ge=1, le=1000),
    since: str | None = Query(default=None),
    until: str | None = Query(default=None),
    offset: int = Query(default=0, ge=0, le=2_147_483_647),
    request_id: str = "",
    q: str = "",
    status: str = "",
    caller: str = "",
    model: str = "",
    provider: str = "",
):
    since_norm, until_norm = _validated_time_range(since, until)
    return {"data": await request.app.state.usage.recent(
        limit, since_norm, until_norm, offset=offset, request_id=request_id, q=q, status=status,
        caller=caller, model=model, provider=provider,
    )}


# 管理接口：用量分组聚合统计（请求数、错误率、Token、成本、延迟/TTFT 分位数）。
# group_by 必填：model（模型别名）/ provider（供应商）/ caller（调用方指纹）。
# provider 维度额外返回 unattributed_requests（所有路由都失败、记不下供应商的请求数）。
# 响应形状见 specs/001 data-model.md §2.3（UsageSummary）
@router.get("/admin/usage/summary")
async def usage_summary(
    request: Request,
    _: AdminIdentity,
    group_by: str = Query(pattern="^(model|provider|caller)$"),
    since: str | None = Query(default=None),
    until: str | None = Query(default=None),
):
    since_norm, until_norm = _validated_time_range(since, until)
    return await request.app.state.usage.summary(group_by, since_norm, until_norm)


@router.get("/admin/usage/analytics")
def usage_analytics(
    request: Request, _: AdminIdentity, since: str, until: str,
    bucket_hours: int = Query(default=1, ge=1, le=24),
) -> dict[str, Any]:
    from app.services.analytics import analytics

    start, end = _validated_time_range(since, until)
    if not start or not end:
        raise GatewayError("请提供开始和结束时间", status_code=422)
    return analytics(request.app.state.usage.database_path, start, end, bucket_hours)


# 时间参数的统一校验入口：解析 + 归一化 + since<=until 检查。
# 返回值：(归一化后的 since, 归一化后的 until)；非法格式或空区间抛 422
def _validated_time_range(since: str | None, until: str | None) -> tuple[str | None, str | None]:
    from app.services.usage import parse_time_param

    since_norm = parse_time_param(since, param_name="since") if since else None
    until_norm = parse_time_param(until, param_name="until") if until else None
    # since > until 是配置错误而不是空结果：提前拒绝，避免调用方误以为没数据
    if since_norm and until_norm and since_norm > until_norm:
        from app.core.errors import GatewayError as _GatewayError

        raise _GatewayError(
            "since must not be later than until",
            status_code=422,
            error_type="invalid_request_error",
            code="invalid_time_range",
        )
    return since_norm, until_norm


# ============================================================================
# 管理控制台会话三端点（specs/002-console-react US1）。
# 契约：specs/002-console-react/contracts/session-api.md（单一真源）。
# 安全要点（宪法 V / FR-007）：登录密钥用后即弃——只记来源指纹与结果码，
# 请求体（含密钥）不出现在任何日志路径；Cookie 属性 HttpOnly + SameSite=Strict。
# ============================================================================

# Cookie 名是前后端共享常量（前端无需读值——HttpOnly 也读不到）
SESSION_COOKIE = "gw_admin_session"


# 登录请求体：key 用 SecretStr 包裹防止被意外打印（str() 只显示 ***）
class SessionLoginRequest(BaseModel):
    key: SecretStr


# 内部工具：取登录端点的来源标识（IP 指纹，用于限速与日志）。
# 测试里 ASGITransport 的 client.host 是 "126.0.0.1" 之类的占位值，够用
def _client_fingerprint(request: Request) -> str:
    return key_fingerprint(request.client.host if request.client else None)


# 内部工具：与既有 authenticate_admin 相同的常数时间比对，
# 返回 (是否通过, 匹配密钥明文)。比对逻辑独立一份是因为登录端点
# 需要拿到「通过与否」而不是直接抛 401（还要叠加限速语义）
def _match_admin_key(supplied: str, request: Request) -> bool:
    configured = [
        item.get_secret_value()
        for item in request.app.state.config.admin_api_keys
        if item.get_secret_value()
    ]
    if not configured:
        return False
    return any(hmac.compare_digest(supplied, candidate) for candidate in configured)


# 端点 1：登录（创建会话）。
# 不挂 authenticate_admin 依赖——它就是认证入口；受独立限速器保护（FR-006）。
@router.post("/admin/session")
async def session_login(payload: SessionLoginRequest, request: Request) -> JSONResponse:
    source = _client_fingerprint(request)
    # 防爆破限速：只影响登录端点，不影响已建立的会话（独立令牌桶，按来源计数）
    await request.app.state.login_limiter.check(source)

    supplied = payload.key.get_secret_value()
    config = request.app.state.config
    configured = [item for item in config.admin_api_keys if item.get_secret_value()]

    if configured:
        # 正常模式：常数时间比对（密钥错误统一 401，不提示哪个字段错）
        if not _match_admin_key(supplied, request):
            logger.info("admin login rejected source=%s", source)  # 只记指纹与结果
            raise GatewayError(
                "Invalid or missing admin API key",
                status_code=401,
                error_type="authentication_error",
                code="invalid_admin_api_key",
            )
        fingerprint = key_fingerprint(supplied)
    else:
        raise GatewayError("请先配置管理员密钥", status_code=503,
                           error_type="configuration_error", code="admin_auth_not_configured")

    # 签发会话并下发 Cookie（属性见契约端点 1；Max-Age 跟随 TTL 配置）
    store = request.app.state.session_store
    token, expires_at = store.sign_in(fingerprint)
    logger.info("admin login ok source=%s", source)
    response = JSONResponse(
        {
            "name": "管理员",  # 单角色固定文案（多管理员命名属 M5+）
            "role": "admin",
            "fingerprint": fingerprint,
            "expires_at": datetime.fromtimestamp(expires_at, tz=timezone.utc).isoformat(),
        }
    )
    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        samesite="strict",
        path="/",
        max_age=config.console.session_ttl_seconds,
    )
    return response


# 端点 2：探活（whoami）。凭 Cookie 校验会话；不挂 authenticate_admin——
# 它回答的就是「这个 Cookie 还有效吗」（本端点不接受 header，见契约端点 2）
@router.get("/admin/session")
async def session_whoami(
    request: Request, gw_admin_session: str | None = Cookie(default=None)
) -> JSONResponse:
    if not gw_admin_session:
        raise GatewayError(
            "Session is invalid", status_code=401, error_type="authentication_error", code="session_invalid"
        )
    fingerprint = request.app.state.session_store.validate(gw_admin_session)
    if fingerprint is None:
        raise GatewayError(
            "Session is invalid", status_code=401, error_type="authentication_error", code="session_invalid"
        )
    # 返回体形状与登录成功一致；过期时间从 store 侧重新查询
    return JSONResponse({"name": "管理员", "role": "admin", "fingerprint": fingerprint})


# 端点 3：登出（销毁会话）。幂等——无效 Cookie 也 204（登出不该因会话已死而报错）
@router.delete("/admin/session")
async def session_logout(
    request: Request, gw_admin_session: str | None = Cookie(default=None)
) -> Response:
    if gw_admin_session:
        request.app.state.session_store.revoke(gw_admin_session)
    response = Response(status_code=204)
    # 清除 Cookie：同名同路径同属性 + Max-Age=0
    response.set_cookie(
        SESSION_COOKIE, "", httponly=True, samesite="strict", path="/", max_age=0
    )
    return response


# 管理接口：查看路由配置和各供应商的熔断状态，方便排查“请求为什么没打到某个供应商”。
# model_dump(mode="json") 把 Pydantic 模型转成可以 JSON 序列化的字典
@router.get("/admin/routes")
async def route_status(request: Request, _: AdminIdentity):
    return {
        "models": {
            alias: model.model_dump(mode="json") for alias, model in request.app.state.config.models.items()
        },
        "circuits": request.app.state.model_router.status(),
        "default_model": request.app.state.config.default_model,
    }


# ============================================================================
# 只读配置端点（specs/003 FR-010）：脱敏白名单投影。
# 安全模型（R-4 / 宪法 V）：响应模型显式声明全部字段——新增配置字段
# 默认不进响应（漏配 = 不暴露而非全暴露）；密钥只留 ***尾4位 / 数量。
# 契约：specs/003 contracts/config-api.md（SC-003：明文密钥零命中）。
# ============================================================================


class SanitizedProvider(BaseModel):
    base_url: str
    enabled: bool
    timeout_seconds: float
    api_key_masked: str


class SanitizedConfig(BaseModel):
    service_name: str
    environment: str
    api_key_count: int
    admin_api_key_count: int
    providers: dict[str, SanitizedProvider]
    models: dict[str, dict[str, object]]
    pricing: dict[str, dict[str, object]]
    rate_limit: dict[str, object]
    retry: dict[str, object]
    circuit_breaker: dict[str, object]
    retention: dict[str, object]
    console: dict[str, object]
    metrics: dict[str, object]


def _mask_secret(secret: object) -> str:
    """SecretStr → 空串（未配置）或 ***+尾4位（业界惯例：尾缀风险可接受）"""
    # 只处理两种形态：SecretStr（有 get_secret_value）或普通 str
    raw = getattr(secret, "get_secret_value", None)
    fetched: object = raw() if callable(raw) else (secret if isinstance(secret, str) else "")
    value = fetched if isinstance(fetched, str) else ""
    if not value:
        return ""
    return f"***{value[-4:]}" if len(value) > 4 else "***"


@router.get("/admin/providers/{name}/check")
async def check_provider(name: str, request: Request, _: AdminIdentity) -> dict[str, list[str]]:
    config: GatewayConfig = request.app.state.config
    if name not in config.providers or not config.providers[name].enabled:
        raise GatewayError("供应商不存在或未启用", status_code=404)
    configured = set(config.catalog.get(name, {}))
    available = await request.app.state.upstream.available_models(name)
    return {"listed": sorted(configured & available), "missing": sorted(configured - available)}


@router.get("/admin/config")
async def admin_config(request: Request, _: AdminIdentity) -> SanitizedConfig:
    config = request.app.state.config
    async with aiosqlite.connect(config.database_url) as db:
        count = list(await db.execute_fetchall("SELECT COUNT(*) FROM managed_keys WHERE revoked_at IS NULL"))
    return SanitizedConfig(
        service_name=config.service_name,
        environment=config.environment,
        api_key_count=count[0][0],
        admin_api_key_count=sum(bool(k.get_secret_value()) for k in config.admin_api_keys),
        providers={
            name: SanitizedProvider(
                base_url=p.base_url,
                enabled=p.enabled,
                timeout_seconds=p.timeout_seconds,
                api_key_masked=_mask_secret(p.api_key),
            )
            for name, p in config.providers.items()
        },
        models={alias: m.model_dump(mode="json") for alias, m in config.models.items()},
        pricing={name: p.model_dump(mode="json") for name, p in config.pricing.items()},
        rate_limit=config.rate_limit.model_dump(mode="json"),
        retry=config.retry.model_dump(mode="json"),
        circuit_breaker=config.circuit_breaker.model_dump(mode="json"),
        retention=config.retention.model_dump(mode="json"),
        console=config.console.model_dump(mode="json"),
        metrics=config.metrics.model_dump(mode="json"),
    )


# 指标端点：输出 Prometheus 文本格式，供监控系统抓取（FR-001~007）。
# 配置在函数内部检查（新版 FastAPI 的 include_router 把子路由器打包成
# _IncludedRouter，无法在 app.router.routes 层面按 path 条件摘除）：
#   - metrics.enabled=false → 404，等于功能下线
#   - metrics.auth_required=true → 要求管理密钥（生产环境启动校验强制开启）；
#     手动调用鉴权依赖而不是声明 AdminIdentity 参数，两种模式共用一个函数
# 响应体由 render_prometheus 生成：指标计数来自进程内注册表，
# 熔断 gauge 直接从路由器状态拉取（research.md R-3）。
@router.get("/metrics")
async def metrics(request: Request) -> PlainTextResponse:
    config = request.app.state.config.metrics
    if not config.enabled:
        raise GatewayError(
            "Metrics endpoint is disabled",
            status_code=404,
            error_type="invalid_request_error",
            code="metrics_disabled",
        )
    if config.auth_required:
        # 复用管理密钥鉴权（宪法安全要求：调用方 Key 与管理 Key 分离）
        await authenticate_admin(
            request,
            authorization=request.headers.get("authorization"),
            x_api_key=request.headers.get("x-api-key"),
        )
    return PlainTextResponse(
        render_prometheus(request.app.state.metrics, request.app.state.model_router.status()),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


# 查询流式检查点：客户端在流式输出中途断开后，可以用响应头里的 X-Request-ID 找回已生成的内容。
# 只有在配置中开启 stream_checkpoint.enabled 时才会有数据；找不到时返回 404。
@router.get("/v1/streams/{request_id}/checkpoint")
async def stream_checkpoint(request_id: str, request: Request, _: Identity):
    checkpoint = await request.app.state.usage.get_checkpoint(request_id)
    if checkpoint is None:
        raise GatewayError(
            f"Stream checkpoint {request_id!r} was not found",
            status_code=404,
            error_type="invalid_request_error",
            code="checkpoint_not_found",
        )
    return checkpoint


# 存活检查（liveness probe）：只要进程能响应就返回 ok。
# 供 Docker / Kubernetes 健康检查使用，所以不需要鉴权，也不受限流影响；
# include_in_schema=False 表示不在 OpenAPI 文档中显示
@router.get("/healthz", include_in_schema=False)
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


# 就绪检查（readiness probe）：确认应用已完成启动（lifespan 已把配置挂到 app.state 上），
# 可以开始接收流量。启动完成前访问 app.state.config 会出错，探针也就不会通过
@router.get("/readyz", include_in_schema=False)
async def readyz(request: Request) -> dict[str, str]:
    return {"status": "ready", "service": request.app.state.config.service_name}
