"""只校验显式声明的能力。候选筛选同时用于流式预检与每一轮故障转移。"""

from __future__ import annotations

from typing import Any

from app.config import CatalogModel, GatewayConfig, RouteTarget
from app.core.errors import GatewayError


def required(body: dict[str, Any]) -> set[str]:
    caps = {key for key in ("temperature", "top_p") if body.get(key) is not None}
    if body.get("stream"):
        caps.add("stream")
    if body.get("tools") or body.get("functions") or body.get("tool_choice") not in (None, "none"):
        caps.add("tools")
    text = body.get("text")
    fmt = body.get("response_format") or (text.get("format") if isinstance(text, dict) else None)
    if isinstance(fmt, dict) and fmt.get("type") in ("json_schema", "json_object"):
        caps.add("structured")
    messages = body.get("messages", body.get("input"))
    if isinstance(messages, list):
        for item in messages:
            if not isinstance(item, dict):
                continue
            parts = item.get("content")
            for part in parts if isinstance(parts, list) else [item]:
                if isinstance(part, dict) and part.get("type") in ("image_url", "input_image", "image"):
                    caps.add("vision")
    return caps


def filter_targets(
    config: GatewayConfig, targets: list[RouteTarget], api: str, body: dict[str, Any]
) -> list[RouteTarget]:
    needed = required(body)
    limits = [body[k] for k in ("max_tokens", "max_completion_tokens", "max_output_tokens") if k in body]
    if len(limits) > 1 or any(type(n) is not int or n < 1 for n in limits):
        raise GatewayError("请使用一个有效的最大输出 Token 参数", status_code=422, code="invalid_token_limit")
    reasons = set()
    compatible = []
    for target in targets:
        spec = config.catalog.get(target.provider, {}).get(target.model, CatalogModel())
        if not spec.enabled or spec.api not in (api, "both"):
            reasons.add("目标模型已停用或接口不匹配")
            continue
        missing = needed - set(spec.capabilities) if spec.capabilities is not None else set()
        if missing:
            reasons.add("不支持 " + ", ".join(sorted(missing)))
            continue
        maximum = spec.max_output_tokens or spec.context_window
        if limits and maximum and limits[0] > maximum:
            reasons.add(f"最大输出上限为 {maximum} Token")
            continue
        compatible.append(target)
    if targets and not compatible:
        raise GatewayError(
            "没有兼容的候选模型，" + "，".join(sorted(reasons)),
            status_code=422,
            code="incompatible_model",
            error_type="invalid_request_error",
        )
    return compatible
