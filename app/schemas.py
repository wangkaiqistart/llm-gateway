# ============================================================================
# 数据模型模块：定义 HTTP 接口的请求体和响应体结构（Pydantic 模型）。
#
# 作用：
#   - FastAPI 根据这些模型自动校验请求体，校验失败返回 422（格式见 app/main.py）
#   - 自动生成 OpenAPI 文档（/docs 页面中的参数说明）
#
# 兼容性设计：OpenAI 接口参数非常多且一直在新增（tools、seed、logprobs 等），
# 网关不可能逐一定义。所以请求模型继承 FlexibleModel，允许携带未声明的字段，
# 这些字段会原样透传给上游。这里只显式声明网关需要读取或校验的字段。
# ============================================================================

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


# 宽松模型基类：extra="allow" 表示接收并保留未声明的字段。
# Pydantic 默认会丢弃未声明字段，那样 tools、tool_choice 等参数就无法透传给上游了。
class FlexibleModel(BaseModel):
    model_config = ConfigDict(extra="allow")


# Chat Completions 中的一条消息
class ChatMessage(FlexibleModel):
    # 消息角色：system/developer 是系统指令（developer 是 OpenAI 新模型对 system 的替代叫法），
    # user 是用户，assistant 是模型，tool/function 是工具调用的返回结果（function 是旧版写法）
    role: Literal["system", "developer", "user", "assistant", "tool", "function"]
    # 内容类型用 Any：可能是字符串，也可能是多模态内容列表（文本 + 图片），
    # assistant 只发起工具调用时还可能是 None
    content: Any = None
    # 可选的发言者名称
    name: str | None = None
    # role 为 tool 时，标明这条消息是哪一次工具调用的返回结果
    tool_call_id: str | None = None


# 网关扩展字段 gateway_prompt：引用网关里存储的 Prompt 模板。
# 网关会先渲染模板，再把结果注入请求（实现见 GatewayService.prepare_body），然后才发给上游。
class PromptReference(FlexibleModel):
    # 模板 ID
    id: str
    # 模板版本号；不传则使用当前激活的版本
    version: int | None = Field(default=None, ge=1)
    # 传给 Jinja2 模板的变量
    variables: dict[str, Any] = Field(default_factory=dict)
    # Chat API 中渲染结果插入的位置：prepend 插到 messages 最前面，append 追加到末尾
    position: Literal["prepend", "append"] = "prepend"


# POST /v1/chat/completions 的请求体
class ChatCompletionRequest(FlexibleModel):
    # 模型别名（不是上游真实模型名），由 ModelRouter 解析
    model: str = ""
    messages: list[ChatMessage]
    # 是否使用 SSE 流式返回
    stream: bool = False
    # 采样温度，数值越高输出越随机
    temperature: float | None = None
    # 核采样（nucleus sampling）概率阈值
    top_p: float | None = None
    # 最大输出 Token 数（旧参数名）
    max_tokens: int | None = Field(default=None, ge=1)
    # 最大输出 Token 数（OpenAI 新参数名，推理模型使用这个）
    max_completion_tokens: int | None = Field(default=None, ge=1)
    # 输出格式；type 为 json_schema 时，网关会在本地做 Schema 二次校验
    response_format: dict[str, Any] | None = None
    # 网关扩展：引用 Prompt 模板。发给上游前会从请求体中删除，不会透传
    gateway_prompt: PromptReference | None = None


# POST /v1/responses 的请求体（OpenAI Responses API）
class ResponsesRequest(FlexibleModel):
    model: str = ""
    # 输入：可以是一个字符串，也可以是消息 / 内容项组成的列表，所以用 Any
    input: Any
    stream: bool = False
    temperature: float | None = None
    top_p: float | None = None
    max_output_tokens: int | None = Field(default=None, ge=1)
    # 文本输出配置；text.format.type 为 json_schema 时触发本地 Schema 校验
    text: dict[str, Any] | None = None
    # 网关扩展：在 Responses API 中，渲染结果会拼接到 instructions 字段前面
    gateway_prompt: PromptReference | None = None


# POST /v1/prompts 的请求体：创建 Prompt 模板的一个新版本。
# 这里继承 BaseModel 而不是 FlexibleModel，表示多余字段会被忽略，不会写入数据库。
class PromptCreate(BaseModel):
    # 模板 ID：以字母或数字开头，后面可以跟字母、数字、下划线、点、连字符，总长 1~128 个字符。
    # 限制字符集是因为 ID 会出现在 URL 路径 /v1/prompts/{prompt_id} 中
    id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")
    # 模板显示名称
    name: str = Field(min_length=1, max_length=200)
    # Jinja2 模板正文，不能为空
    content: str = Field(min_length=1)
    description: str | None = None
    # 渲染结果注入 Chat 请求时使用的消息角色，只允许系统级角色
    role: Literal["system", "developer"] = "system"
    # 是否把新版本设为激活版本；默认 True，即发布新版本后立即生效
    activate: bool = True


# POST /v1/prompts/{prompt_id}/render 的请求体：只渲染模板、不调用模型，用于预览和调试
class PromptRender(BaseModel):
    # 不传则渲染当前激活版本
    version: int | None = Field(default=None, ge=1)
    variables: dict[str, Any] = Field(default_factory=dict)


# Prompt 模板的一个版本（数据库中的一行记录），作为 /v1/prompts 相关接口的响应
class PromptRecord(BaseModel):
    id: str
    # 版本号，同一个 id 从 1 开始递增
    version: int
    name: str
    description: str | None
    role: str
    content: str
    # 是否是该 id 当前激活的版本；数据库里存 0/1，Pydantic 会自动转成布尔值
    is_active: bool
    # 创建时间（ISO 8601 格式的 UTC 时间字符串）
    created_at: str
    # 模板级归档标记（specs/003）：list 恒为 false（后端已过滤），
    # get 按 ID 查询归档模板时为 true。旧客户端忽略该字段无害
    archived: bool = False


# GET /v1/models 列表中的单个模型，字段与 OpenAI 的 Model 对象保持一致
class ModelObject(BaseModel):
    # 模型别名
    id: str
    object: str = "model"
    # Unix 时间戳（秒）
    created: int
    owned_by: str = "llm-gateway"
    gateway_alias: str | None = None
    provider: str | None = None
    upstream_model: str | None = None
    api: list[str] = Field(default_factory=list)
    selectable: bool = True
    capabilities: list[str] | None = None
    max_output_tokens: int | None = None
    context_window: int | None = None


# GET /v1/models 的响应体，OpenAI 列表格式：{"object": "list", "data": [...]}
class ModelList(BaseModel):
    object: str = "list"
    data: list[ModelObject]
    default_model: str | None = None


# OpenAI 风格错误对象的结构说明。
# 实际返回错误时用的是 app/core/errors.py 的 error_payload（返回普通字典），
# 这两个模型主要用于描述格式，以及给文档 / 类型提示用
class ErrorDetail(BaseModel):
    message: str
    type: str
    param: str | None = None
    code: str | None = None


class ErrorResponse(BaseModel):
    error: ErrorDetail
