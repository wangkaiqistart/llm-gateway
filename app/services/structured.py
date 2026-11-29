# ============================================================================
# 结构化输出模块：校验模型输出是否符合客户端要求的 JSON Schema。
#
# 背景：客户端可以要求模型按指定的 JSON Schema（描述 JSON 结构的规范）输出，写法有两种：
#   - Chat Completions API：response_format = {"type": "json_schema", "json_schema": {"schema": {...}}}
#   - Responses API：      text = {"format": {"type": "json_schema", "schema": {...}}}
# 网关会把这些参数原样透传给上游；但并非所有供应商都严格遵守 Schema，
# 所以拿到结果后，网关在本地再做一次“二次校验”，确保返回给客户端的一定是合格的 JSON。
#
# 在整体架构中的位置：
#   GatewayService.call_json（仅非流式请求）调用 schema_from_request 取 Schema，
#   拿到上游结果后调用 validate_response 校验；校验失败时，用 repair_instruction 生成修复提示，
#   连同模型上一次的错误输出一起发回给模型重新生成。
# ============================================================================

from __future__ import annotations

import json
import re
from typing import Any

# jsonschema 是 Python 的 JSON Schema 校验库；validate 在不符合时抛出 ValidationError
from jsonschema import ValidationError, validate

from app.core.errors import StructuredOutputError

# 匹配被 Markdown 代码块包裹的内容，例如：
#   ```json
#   {"a": 1}
#   ```
# 有些模型即使被要求只输出 JSON，也会习惯性地加上 ``` 代码块围栏（fence），这里用来剥掉它。
#   (?:json)?     可选的语言标记 json
#   (.*?)         非贪婪匹配，捕获代码块里的正文
#   re.DOTALL     让 "." 也能匹配换行符，以支持多行 JSON
#   re.IGNORECASE 让 ```JSON 这种大写写法也能匹配
_FENCE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)


# 从请求体中取出客户端要求的 JSON Schema。
# 参数：
#   api   "chat" 或 "responses"，两种 API 存放 Schema 的位置不同
#   body  客户端请求体（字典）
# 返回值：Schema 字典；请求没有要求 json_schema 格式时返回 None（表示不需要校验）
# 注意：type 为 "json_object"（只要求是 JSON、不限定结构）时同样返回 None，不做本地校验。
def schema_from_request(api: str, body: dict[str, Any]) -> dict[str, Any] | None:
    if api == "chat":
        # "or {}" 处理字段缺失或显式传 null 的情况，避免对 None 调用 .get 报错
        response_format = body.get("response_format") or {}
        if response_format.get("type") != "json_schema":
            return None
        return (response_format.get("json_schema") or {}).get("schema")
    # Responses API：Schema 位于 text.format.schema
    text_format = (body.get("text") or {}).get("format") or {}
    if text_format.get("type") != "json_schema":
        return None
    return text_format.get("schema")


# 从上游响应中提取模型输出的文本内容。
# 参数：
#   api      "chat" 或 "responses"
#   payload  上游返回的 JSON 响应体
# 返回值：模型输出的文本字符串
# 可能抛出：StructuredOutputError，找不到任何文本输出时（例如模型只返回了工具调用）
def content_from_response(api: str, payload: dict[str, Any]) -> str:
    try:
        if api == "chat":
            # Chat Completions 的输出位置：choices[0].message.content
            content = payload["choices"][0]["message"]["content"]
            if isinstance(content, str):
                return content
        else:
            # Responses API 优先使用便捷字段 output_text（部分实现会直接提供合并好的文本）
            if isinstance(payload.get("output_text"), str):
                return payload["output_text"]
            # 否则遍历 output 列表，找到第一个文本类型的内容块
            for output in payload.get("output", []):
                for item in output.get("content", []):
                    if item.get("type") in {"output_text", "text"} and isinstance(item.get("text"), str):
                        return item["text"]
    # 响应结构不符合预期（缺字段、空列表、类型不对）时不在这里报错，统一落到下面抛出业务异常
    except (KeyError, IndexError, TypeError):
        pass
    raise StructuredOutputError("Could not find textual model output to validate")


# 校验模型输出是否为合法 JSON 且符合 Schema。
# 参数：
#   api      "chat" 或 "responses"
#   payload  上游响应体
#   schema   客户端要求的 JSON Schema
# 返回值：解析后的 JSON 对象（GatewayService 目前只用它做校验，返回给客户端的仍是原始响应）
# 可能抛出：StructuredOutputError，details 中带有具体错误位置，后续会写进修复提示，帮助模型改正
def validate_response(api: str, payload: dict[str, Any], schema: dict[str, Any]) -> Any:
    content = content_from_response(api, payload)
    # 输出被 Markdown 代码块包裹时，只取代码块里的正文
    fenced = _FENCE.match(content)
    if fenced:
        content = fenced.group(1)
    # 第一层校验：是不是合法 JSON
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as exc:
        raise StructuredOutputError(
            "Model output is not valid JSON",
            # 记录出错的行号、列号和原因，方便模型定位语法错误
            details={"line": exc.lineno, "column": exc.colno, "message": exc.msg},
        ) from exc
    # 第二层校验：JSON 结构是否符合 Schema（必填字段、类型、枚举值等）
    try:
        validate(instance=parsed, schema=schema)
    except ValidationError as exc:
        raise StructuredOutputError(
            "Model output does not match the requested JSON Schema",
            # absolute_path 是出错字段在 JSON 中的路径，例如 ["items", 0, "price"]
            details={"path": list(exc.absolute_path), "message": exc.message},
        ) from exc
    return parsed


# 生成发给模型的修复提示词（英文，因为大多数模型对英文指令遵循得更稳定）。
# 参数：
#   error   上一次校验失败的异常，包含错误描述和细节
#   schema  要求的 JSON Schema
# 返回值：提示词字符串。大意是：“你上次的回复没通过 JSON Schema 校验。只返回修正后的 JSON，
#         不要 Markdown 代码块，也不要解释。校验错误：……；要求的 Schema：……”
# 把具体错误和完整 Schema 都告诉模型，模型才能有针对性地修正，而不是盲目重试。
def repair_instruction(error: StructuredOutputError, schema: dict[str, Any]) -> str:
    return (
        "Your previous response failed JSON Schema validation. Return only corrected JSON, "
        "with no Markdown fences or explanation.\n"
        # ensure_ascii=False 让中文等非 ASCII 字符原样输出，不转成 \uXXXX，模型更容易读懂
        f"Validation error: {error.message}; details={json.dumps(error.details, ensure_ascii=False)}\n"
        f"Required schema: {json.dumps(schema, ensure_ascii=False)}"
    )
