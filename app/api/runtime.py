"""运行时版本、独立模型目录、配置导入导出与连接测试。"""

from __future__ import annotations

import asyncio
import json
import math
import time
import uuid
from typing import Annotated

import aiosqlite
import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from starlette.datastructures import State

from app.api.management import administrator
from app.config import (
    CatalogModel,
    CircuitBreakerConfig,
    GatewayConfig,
    ModelRouteConfig,
    PriceConfig,
    RateLimitConfig,
    RetryConfig,
)
from app.core.errors import GatewayError, StructuredOutputError, UpstreamError
from app.services.access import now_iso
from app.services.gateway import GatewayService
from app.services.providers import ProviderPolicy, resolve_provider
from app.services.structured import content_from_response
from app.services.upstream import UpstreamClient
from app.services.usage import UsageEvent, UsageRepository, usage_from_payload

router = APIRouter(prefix="/admin/config", dependencies=[Depends(administrator)])


class Runtime(BaseModel):
    model_config = ConfigDict(extra="forbid")
    providers: dict[str, ProviderPolicy]
    models: dict[str, ModelRouteConfig]
    catalog: dict[str, dict[str, CatalogModel]] = Field(default_factory=dict)
    default_model: str = ""
    pricing: dict[str, PriceConfig]
    retry: RetryConfig
    rate_limit: RateLimitConfig
    circuit_breaker: CircuitBreakerConfig
    structured_output_retries: int = Field(ge=0, le=3)


class Publish(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    version: int = Field(ge=0)
    note: str = Field(min_length=1, max_length=180)
    config: Runtime
    secrets: dict[str, SecretStr] = Field(default_factory=dict)


def project(config: GatewayConfig) -> Runtime:
    catalog = {name: dict(config.catalog.get(name, {})) for name in config.providers}
    for m in config.models.values():
        for r in m.routes:
            if r.model in config.catalog.get(r.provider, {}):
                continue
            old = catalog[r.provider].get(r.model)
            catalog[r.provider][r.model] = CatalogModel(api="both" if old and old.api != r.api else r.api)
    available = [
        a
        for a, m in config.models.items()
        if any(
            config.providers[r.provider].enabled
            and catalog[r.provider][r.model].enabled
            and r.api != "responses"
            for r in m.routes
        )
    ]
    default = config.default_model or (
        "smart" if "smart" in available else next(iter(available or config.models), "")
    )
    return Runtime(
        catalog=catalog,
        default_model=default,
        providers={
            name: ProviderPolicy.model_validate(p, from_attributes=True)
            for name, p in config.providers.items()
        },
        models=config.models,
        pricing=config.pricing,
        retry=config.retry,
        rate_limit=config.rate_limit,
        circuit_breaker=config.circuit_breaker,
        structured_output_retries=config.structured_output_retries,
    )


def upgrade(base: GatewayConfig, draft: Runtime) -> Runtime:
    # v3 及更早的版本没有独立目录与地址，沿用当时的部署文件映射。
    if "catalog" not in draft.model_fields_set:
        for k, p in draft.providers.items():
            if k not in base.providers:
                raise GatewayError("部署文件缺少历史供应商", status_code=422)
            p.base_url = base.providers[k].base_url
        providers = {
            name: base.providers[name].model_copy(update={"enabled": policy.enabled})
            for name, policy in draft.providers.items()
        }
        if any(r.provider not in providers for model in draft.models.values() for r in model.routes):
            raise GatewayError("历史路由引用了未知供应商", status_code=422)
        legacy = project(
            base.model_copy(update={"models": draft.models, "providers": providers, "default_model": ""})
        )
        draft.catalog = legacy.catalog
        draft.default_model = legacy.default_model
    return draft


async def build(
    db: aiosqlite.Connection,
    base: GatewayConfig,
    draft: Runtime,
    secrets: dict[str, SecretStr] | None = None,
    version: int | None = None,
    validate_only: bool = False,
) -> GatewayConfig:
    if draft.catalog.keys() - draft.providers.keys():
        raise GatewayError("模型目录引用了不存在的供应商", status_code=422)
    for items in draft.catalog.values():
        for name, item in items.items():
            if not name.strip() or name != name.strip() or "::" in name:
                raise GatewayError("模型 ID 不能为空、带首尾空格或包含双冒号", status_code=422)
            if (
                item.max_output_tokens
                and item.context_window
                and item.max_output_tokens > item.context_window
            ):
                raise GatewayError("模型最大输出不能超过上下文窗口", status_code=422)
            if item.price and any(
                v is not None and not math.isfinite(v) for v in item.price.model_dump().values()
            ):
                raise GatewayError("价格必须为有限数值", status_code=422)
    providers = {
        name: await resolve_provider(db, base, name, p, (secrets or {}).get(name), version, validate_only)
        for name, p in draft.providers.items()
    }
    usable = set()
    for alias, model in draft.models.items():
        if not alias.strip() or alias != alias.strip() or "::" in alias:
            raise GatewayError("模型别名不能为空、带首尾空格或包含双冒号", status_code=422)
        for route in model.routes:
            if not route.model.strip() or "::" in route.model or route.weight > 10000:
                raise GatewayError("请检查模型名和路由权重（1 到 10000）", status_code=422)
            if route.provider not in draft.providers:
                raise GatewayError("路由引用了未知供应商", status_code=422)
            spec = draft.catalog.get(route.provider, {}).get(route.model)
            if spec is None:
                raise GatewayError(f"{alias} 引用了未登记模型 {route.model}", status_code=422)
            if spec.api != "both" and spec.api != route.api:
                raise GatewayError(f"{route.model} 不支持所选接口", status_code=422)
        if len({(t.provider, t.model) for t in model.routes}) != len(model.routes):
            raise GatewayError(f"{alias} 存在重复目标", status_code=422)
        # 允许部署文件原样保留停用的本地模型。
        if any(
            draft.providers[r.provider].enabled and draft.catalog[r.provider][r.model].enabled
            for r in model.routes
        ):
            usable.add(alias)
        elif all(not draft.catalog[r.provider][r.model].enabled for r in model.routes):
            # 保留用户主动停用的模型与路由，重新启用时无需重建。默认别名仍须可用。
            continue
        elif all(
            not providers[r.provider].enabled
            and not providers[r.provider].public_only
            and draft.providers[r.provider].credential.startswith("v")
            for r in model.routes
        ):
            # 迁移后原 YAML 中停用的本地连接仍可保留。
            continue
        elif base.models.get(alias) != model or any(base.providers[r.provider].enabled for r in model.routes):
            raise GatewayError(f"模型 {alias} 没有启用的候选供应商", status_code=422)
    if (draft.models or draft.default_model) and draft.default_model not in usable:
        raise GatewayError("请选择可用的默认模型别名", status_code=422)
    if any(not 100 <= status <= 599 for status in draft.retry.retry_statuses):
        raise GatewayError("重试状态码无效", status_code=422)
    if not math.isfinite(draft.circuit_breaker.cooldown_seconds) or any(
        not name.strip() or any(v is not None and not math.isfinite(v) for v in p.model_dump().values())
        for name, p in draft.pricing.items()
    ):
        raise GatewayError("价格或熔断时间无效", status_code=422)
    data = base.model_dump()
    data.update(draft.model_dump(exclude={"providers"}))
    data["providers"] = providers
    try:
        return GatewayConfig.model_validate(data)
    except ValidationError as exc:
        raise GatewayError("配置未通过环境校验，生产环境须开启限流", status_code=422) from exc


def activate(state: State, config: GatewayConfig, version: int) -> None:
    # 不跨 await 切换整个实例。旧请求继续持有旧网关和价格表，共享原 HTTP 连接池。
    upstream = UpstreamClient(config, state.upstream.client)
    usage = UsageRepository(config.database_url, config)
    model_router = state.model_router.reconfigured(config)
    gateway = GatewayService(config, model_router, upstream, state.prompts, usage, metrics=state.metrics)
    state.gateway = gateway
    state.model_router = model_router
    state.usage = usage
    state.upstream = upstream
    state.rate_limiter.config = config.rate_limit
    state.config = config
    state.version = version


async def restore(state: State) -> None:
    state.version = 0
    state.base_config = state.config
    state.publish_lock = asyncio.Lock()
    async with aiosqlite.connect(state.config.database_url) as db:
        row = await (
            await db.execute("SELECT version,payload FROM config_versions ORDER BY version DESC LIMIT 1")
        ).fetchone()
        if row:
            draft = upgrade(state.base_config, Runtime.model_validate_json(row[1]))
            candidate = await build(db, state.base_config, draft)
            activate(state, candidate, row[0])
        else:
            draft = project(state.base_config)
            state.config.catalog = draft.catalog
            state.config.default_model = draft.default_model
        state.runtime = draft


@router.get("/runtime")
async def current(request: Request):
    state = request.app.state
    async with state.publish_lock:
        async with aiosqlite.connect(state.config.database_url) as db:
            db.row_factory = aiosqlite.Row
            rows = await db.execute_fetchall(
                "SELECT version,note,actor,created_at FROM config_versions ORDER BY version DESC"
            )
            return {
                "version": state.version,
                "config": state.runtime,
                "history": [dict(r) for r in rows],
            }


@router.get("/versions/{version}")
async def historical(request: Request, version: int):
    state = request.app.state
    if version == 0:
        return project(state.base_config)
    async with aiosqlite.connect(state.config.database_url) as db:
        row = await (
            await db.execute("SELECT payload FROM config_versions WHERE version=?", (version,))
        ).fetchone()
        if not row:
            raise GatewayError("配置版本不存在", status_code=404)
        return upgrade(state.base_config, Runtime.model_validate_json(row[0]))


async def check_grants(db: aiosqlite.Connection, config: GatewayConfig) -> None:
    for application in await db.execute_fetchall("SELECT models FROM applications"):
        if set(json.loads(application[0])) - config.models.keys():
            raise GatewayError("有应用仍授权了被删除的模型，请先调整授权", status_code=409)


@router.post("/validate")
async def validate(request: Request, config: Runtime):
    base = request.app.state.base_config
    async with aiosqlite.connect(base.database_url) as db:
        candidate = await build(db, base, config, validate_only=True)
        await check_grants(db, candidate)
    return config


@router.put("/runtime")
async def publish(request: Request, payload: Publish, actor: Annotated[str, Depends(administrator)]):
    state = request.app.state
    async with state.publish_lock:
        async with aiosqlite.connect(state.config.database_url) as db:
            await db.execute("BEGIN IMMEDIATE")
            row = await (await db.execute("SELECT COALESCE(MAX(version),0) FROM config_versions")).fetchone()
            if not row or row[0] != payload.version or state.version != payload.version:
                raise GatewayError("版本已变化，请重新加载配置后编辑", status_code=409)
            version = payload.version + 1
            config = await build(db, state.base_config, payload.config, payload.secrets, version)
            await check_grants(db, config)
            await db.execute(
                "INSERT INTO config_versions(version,payload,actor,note,created_at) VALUES(?,?,?,?,?)",
                (version, payload.config.model_dump_json(), actor, payload.note, now_iso()),
            )
            await db.commit()
            activate(state, config, version)
            state.runtime = payload.config
            return {"version": version}


class Probe(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    provider: ProviderPolicy
    secret: SecretStr | None = None


@router.post("/discover")
async def discover(request: Request, payload: Probe):
    """仅请求目录，允许测试未发布的草稿，不写密钥或版本。"""
    state = request.app.state
    async with aiosqlite.connect(state.config.database_url) as db:
        provider = await resolve_provider(
            db, state.base_config, payload.name, payload.provider, payload.secret
        )
    test = state.config.model_copy(update={"providers": {payload.name: provider}})
    models = await UpstreamClient(test, state.upstream.client).available_models(payload.name)
    return {"models": sorted(models)}


@router.get("/export")
async def export_config(request: Request):
    draft = request.app.state.runtime.model_copy(deep=True)
    for p in draft.providers.values():
        if p.credential.startswith("v"):
            p.credential = "replace"
    return {"format": "gateway-config-1", "config": draft}


class ImportConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: str
    config: Runtime


@router.post("/import")
async def import_config(request: Request, payload: ImportConfig):
    """导入只返回草稿，不写库，不允许通过文件选择历史凭据。"""
    if payload.format != "gateway-config-1":
        raise GatewayError("不支持的配置格式", status_code=422)
    state = request.app.state
    for name, p in payload.config.providers.items():
        if p.credential.startswith("v"):
            raise GatewayError("配置文件不能指定历史凭据", status_code=422)
        original = state.base_config.providers.get(name)
        if p.credential == "deployment" and (not original or original.base_url != p.base_url):
            p.credential = "replace"
    return payload.config


class ModelTest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int
    provider: str
    model: str


@router.post("/test-model")
async def test_model(request: Request, payload: ModelTest, actor: Annotated[str, Depends(administrator)]):
    """仅向指定已发布模型发出一次固定请求，避免重试或切换掩盖故障。"""
    state = request.app.state
    if state.version != payload.version:
        raise GatewayError("配置已变更，请刷新后重试", status_code=409)
    name, model = payload.provider, payload.model
    spec = state.config.catalog.get(name, {}).get(model)
    if not spec or not spec.enabled or not state.config.providers[name].enabled:
        raise GatewayError("模型未登记或已停用", status_code=422)
    usage = state.usage
    api = "responses" if spec.api == "responses" else "chat"
    limit = min(32, spec.max_output_tokens or spec.context_window or 32)
    prompt = "Reply only OK"
    if api == "chat":
        path = "/v1/chat/completions"
        body = {"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": limit}
    else:
        path = "/v1/responses"
        body = {"model": model, "input": prompt, "max_output_tokens": limit}
    event = UsageEvent(
        request_id="req_" + uuid.uuid4().hex,
        api_key_hash=actor,
        endpoint=path,
        requested_model=f"测试::{name}::{model}",
        provider=name,
        upstream_model=model,
    )
    start = time.monotonic()
    error = None
    reason = "invalid_response"
    status = None
    try:
        result = await state.upstream.request_json(name, path, body, event.request_id)
        event.input_tokens, event.output_tokens, event.cached_tokens = usage_from_payload(result)
        event.cost_usd = usage.calculate_cost(
            model, event.input_tokens, event.output_tokens, event.cached_tokens, provider=name
        )
        if result.get("error") or result.get("status") in ("failed", "cancelled"):
            error = "上游返回失败状态"
        elif not content_from_response(api, result).strip():
            error = "未返回文本，可能已达到测试输出上限"
    except UpstreamError as exc:
        reason, status = exc.reason, exc.upstream_status
        if status:
            label = {
                400: "参数不兼容",
                401: "认证失败",
                403: "无权访问",
                404: "模型或接口不存在",
                429: "上游限流",
            }.get(status, "上游请求失败")
            error = f"HTTP {status} · {label}"
        else:
            error = {"network": "上游网络异常", "timeout": "上游超时"}.get(reason, "上游响应无效")
    except httpx.HTTPError:
        reason, error = "network", "上游连接异常"
    except (StructuredOutputError, TypeError, ValueError, AttributeError, OverflowError):
        error = "上游响应格式异常或无文本输出"
    event.latency_ms = round((time.monotonic() - start) * 1000, 3)
    if error:
        event.status, event.status_code = "error", status or 502
        event.error_type, event.error_message = reason, error
    event.metadata = {
        "attempts": [
            {
                "provider": name,
                "model": model,
                "elapsed_ms": event.latency_ms,
                "result": reason if error else "success",
                "http_status": status,
            }
        ]
    }
    await usage.record(event)
    return {
        "ok": not error,
        "error": error,
        "latency_ms": event.latency_ms,
        "api": api,
        "request_id": event.request_id,
    }
