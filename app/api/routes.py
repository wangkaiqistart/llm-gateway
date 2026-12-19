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

import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse

from app.core.errors import GatewayError
from app.core.metrics import render_prometheus
from app.core.security import authenticate, authenticate_admin
from app.schemas import (
    ChatCompletionRequest,
    ModelList,
    ModelObject,
    PromptCreate,
    PromptRecord,
    PromptRender,
    ResponsesRequest,
)

# 路由器对象，在 app/main.py 中通过 app.include_router(router) 挂载
router = APIRouter()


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
    request.state.model = payload.model
    # exclude_none=True：去掉值为 None 的字段，避免把客户端没填的参数以 null 形式发给上游
    # （有些供应商收到 "temperature": null 会报错）
    body, prompt_meta = await request.app.state.gateway.prepare_body(
        "chat", payload.model_dump(exclude_none=True), payload.gateway_prompt
    )
    if payload.stream:
        # stream() 返回一个异步生成器（还没开始执行）和请求 ID；
        # 生成器的代码要等 StreamingResponse 开始向客户端发送数据时才真正运行
        iterator, request_id = await request.app.state.gateway.stream(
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
    result, request_id = await request.app.state.gateway.call_json(
        "chat", body, identity, prompt_meta, client_request=request
    )
    return JSONResponse(result, headers={"X-Request-ID": request_id})


# Responses API 兼容接口，与 OpenAI 的 POST /v1/responses 用法相同。
# 处理流程与 chat_completions 一致，区别只在于 api 参数是 "responses"：
# Prompt 模板注入 instructions 字段，上游路径也是 /v1/responses。
@router.post("/v1/responses")
async def responses(payload: ResponsesRequest, request: Request, identity: Identity):
    request.state.model = payload.model
    body, prompt_meta = await request.app.state.gateway.prepare_body(
        "responses", payload.model_dump(exclude_none=True), payload.gateway_prompt
    )
    if payload.stream:
        iterator, request_id = await request.app.state.gateway.stream(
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
    result, request_id = await request.app.state.gateway.call_json(
        "responses", body, identity, prompt_meta, client_request=request
    )
    return JSONResponse(result, headers={"X-Request-ID": request_id})


# 列出网关对外公开的模型别名（OpenAI GET /v1/models 兼容格式）。
# 只返回别名，不暴露背后的供应商和真实模型名；按名称排序，保证结果顺序稳定。
# created 取当前时间，因为别名来自配置文件，并没有真实的创建时间。
@router.get("/v1/models", response_model=ModelList)
async def models(request: Request, _: Identity) -> ModelList:
    now = int(time.time())
    data: list[ModelObject] = []
    for alias, route_config in sorted(request.app.state.config.models.items()):
        data.append(ModelObject(
            id=alias,
            created=now,
            gateway_alias=alias,
            api=sorted(
                {
                    api
                    for route in route_config.routes
                    for api in ([route.api] if route.api != "both" else ["chat", "responses"])
                }
            ),
            selectable=True,
        ))
        for route in route_config.routes:
            data.append(ModelObject(
                id=f"{alias}::{route.provider}::{route.model}",
                created=now,
                owned_by=route.provider,
                gateway_alias=alias,
                provider=route.provider,
                upstream_model=route.model,
                api=[route.api] if route.api != "both" else ["chat", "responses"],
                selectable=True,
            ))
    return ModelList(data=data)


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
):
    since_norm, until_norm = _validated_time_range(since, until)
    return {"data": await request.app.state.usage.recent(limit, since_norm, until_norm)}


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


# 管理接口：查看路由配置和各供应商的熔断状态，方便排查“请求为什么没打到某个供应商”。
# model_dump(mode="json") 把 Pydantic 模型转成可以 JSON 序列化的字典
@router.get("/admin/routes")
async def route_status(request: Request, _: AdminIdentity):
    return {
        "models": {
            alias: model.model_dump(mode="json") for alias, model in request.app.state.config.models.items()
        },
        "circuits": request.app.state.model_router.status(),
    }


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
