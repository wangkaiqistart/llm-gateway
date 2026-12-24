# ============================================================================
# 配置模块：网关的全部运行参数都在这里定义和加载。
#
# 在整体架构中的位置：
#   gateway.yaml ──(load_config)──► GatewayConfig 对象 ──► app.state.config
#   之后路由器（ModelRouter）、上游客户端、限流器、用量记录器都从这个对象读取参数。
#
# 主要职责：
#   1. 用 Pydantic 模型描述 YAML 配置的结构，并在启动时做类型与取值范围校验，
#      配置写错时服务直接启动失败，而不是运行到一半才出错（fail fast，快速失败）。
#   2. 支持在 YAML 里写 ${ENV_VAR} / ${ENV_VAR:-默认值}，把 API Key 等敏感信息
#      放在环境变量里，而不是明文写进配置文件。
#   3. 确定配置文件路径，并把数据库相对路径解析成绝对路径。
# ============================================================================

# 让类型注解延迟求值，这样类里的方法可以在返回值注解中引用类自己（如 -> ProviderConfig）
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Literal

# SecretStr：Pydantic 的“秘密字符串”类型，打印 / 记日志时显示为 '**********'，
# 防止 API Key 意外泄露；需要真实值时调用 .get_secret_value()
import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

# 匹配 ${VAR} 或 ${VAR:-default} 两种写法的正则：
#   - 第 1 个分组 ([A-Z_][A-Z0-9_]*)：环境变量名，只允许大写字母、数字、下划线，且不能以数字开头
#   - 第 2 个分组 (?::-([^}]*))?：可选的 ":-默认值" 部分，默认值是 "}" 之前的任意字符
# 这种语法沿用了 Shell 的参数展开习惯，例如 ${OPENAI_API_KEY:-}
_ENV_PATTERN = re.compile(r"\$\{([A-Z_][A-Z0-9_]*)(?::-([^}]*))?}")


# 递归展开配置中的环境变量占位符。
# 参数 value：yaml.safe_load 解析出的任意值（字符串 / 列表 / 字典 / 数字 / 布尔 / None）
# 返回值：结构不变，但所有字符串中的 ${...} 都已替换成实际值
# 之所以要递归，是因为 YAML 是嵌套结构，占位符可能出现在任意层级（如 providers.openai.api_key）。
def _expand_env(value: object) -> object:
    if isinstance(value, str):

        # re.sub 的回调：每匹配到一个占位符就调用一次，返回值用来替换该占位符
        # 取值优先级：环境变量的实际值 > 占位符里写的默认值 > 空字符串
        def replace(match: re.Match[str]) -> str:
            name, default = match.group(1), match.group(2)
            if name in os.environ:
                return os.environ[name]
            if default is not None:
                return default
            # 既没有环境变量也没有默认值时返回空串，而不是报错；
            # 例如某个未启用的供应商没配 Key，也不影响网关启动
            return ""

        return _ENV_PATTERN.sub(replace, value)
    # 列表：逐个元素递归展开
    if isinstance(value, list):
        return [_expand_env(item) for item in value]
    # 字典：只展开值，不展开键（键是配置项名称，不应该是变量）
    if isinstance(value, dict):
        return {key: _expand_env(item) for key, item in value.items()}
    # 数字、布尔、None 等非字符串标量原样返回
    return value


# 重试配置（对应 YAML 中的 retry 段）。
# 作用范围是“同一条路由”：同一个供应商 + 模型重试 N 次仍失败后，才切换到下一条路由（fallback，故障转移）。
# Field(ge=..., le=...) 是 Pydantic 的取值约束：ge 表示 >=，le 表示 <=，gt 表示 >，超出范围会在启动时报错。
class RetryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # 每条路由最多尝试几次（包含第一次），1 表示不重试；上限 5，防止重试过多拖慢请求
    max_attempts_per_route: int = Field(default=2, ge=1, le=5)
    # 指数退避（exponential backoff）的基础等待秒数：第 n 次重试大约等待 base * 2^(n-1) 秒
    base_delay_seconds: float = Field(default=0.25, ge=0, le=10)
    # 单次退避等待的上限秒数，避免指数增长导致等待过长
    max_delay_seconds: float = Field(default=4, ge=0, le=60)
    # 哪些上游 HTTP 状态码视为“临时故障、值得重试”：
    #   408 请求超时、409 冲突、429 限流、500/502/503/504 服务端或网关错误。
    # 400/401/404 这类客户端错误重试也不会成功，所以不在列表里。
    retry_statuses: set[int] = {408, 409, 429, 500, 502, 503, 504}


# 熔断器配置（circuit breaker：某个供应商连续失败太多次时，暂时“断开”不再请求它）。
# 状态切换逻辑在 app/services/router.py 的 ModelRouter 中实现。
class CircuitBreakerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # 同一供应商连续失败达到这个次数就打开熔断，期间路由会跳过它
    failure_threshold: int = Field(default=5, ge=1)
    # 熔断打开后的冷却秒数；冷却结束后自动恢复，重新允许请求该供应商
    cooldown_seconds: float = Field(default=30, ge=0)


# 网关入口限流配置（令牌桶算法，实现见 app/core/rate_limit.py）。
# 限流按调用方身份（API Key 的哈希指纹或客户端 IP）分别计数。
class RateLimitConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # 是否开启限流，本地调试时可关闭
    enabled: bool = True
    # 稳态速率：每分钟允许的请求数，即令牌补充速度为 requests_per_minute / 60 个每秒
    requests_per_minute: int = Field(default=60, ge=1)
    # 桶容量：允许短时间内突发（burst）的最大请求数
    burst: int = Field(default=10, ge=1)


# 流式检查点配置（stream checkpoint：在 SSE 流式输出过程中，定期把已生成的文本存进数据库）。
# 用途：客户端中途断线后，可以通过 GET /v1/streams/{request_id}/checkpoint 找回已生成的内容。
class StreamCheckpointConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # 默认关闭，因为每次落盘都有一次数据库写入开销
    enabled: bool = False
    # 两次落盘之间的最小间隔秒数，用来控制写库频率
    flush_interval_seconds: float = Field(default=1, ge=0.1, le=60)
    # 检查点最多保留的字符数；超出时只保留末尾这么多字符，防止超长输出撑爆数据库
    max_chars: int = Field(default=200_000, ge=1_000, le=10_000_000)


# 指标端点配置（/metrics，Prometheus 文本格式）。实现见 app/core/metrics.py。
# 指标全部在网关进程内聚合，不依赖任何外部存储或组件。
class MetricsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # 是否暴露 GET /metrics 路由；false 时该端点返回 404（等于功能下线）
    enabled: bool = True
    # 是否要求管理密钥鉴权（与 /admin/* 同一套 admin_api_keys）。
    # 内网部署 + 由反向代理控制可达性时可设 false，降低 Prometheus 抓取配置的摩擦；
    # 但 environment: production 时强制要求 true（见 GatewayConfig.validate_routes 的第四条底线），
    # 因为指标含模型别名、供应商名、调用量等业务敏感信息。
    auth_required: bool = False


# 数据保留与清理配置（retention）。后台清理任务实现见 app/services/retention.py。
# 注意：不提供“禁用清理”开关——长期不清理会让 SQLite 无限膨胀；
# 想等效禁用就把保留期设成极大值（如 100 年），意图更显式。
class RetentionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # usage_events 用量记录的保留天数；超过的行会被后台任务周期删除
    usage_retention_days: int = Field(default=90, ge=1)
    # stream_checkpoints 流式检查点的保留小时数；超过的行会被后台任务周期删除。
    # 检查点只是断线找回用的临时内容，保留期通常远短于用量记录
    checkpoint_retention_hours: int = Field(default=24, ge=1)
    # 后台清理任务的执行间隔秒数；下限 0.1 秒（允许测试快速触发），
    # 生产环境应保持小时级（默认 3600），避免无谓的数据库轮询
    cleanup_interval_seconds: float = Field(default=3600, ge=0.1)


# 管理控制台配置（console）。会话存储实现见 app/core/session.py，
# 登录端点见 app/api/routes.py 的 /admin/session 三端点，
# SPA 静态托管见 app/api/spa.py（/console 前缀 + 深链接回退）。
class ConsoleConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # SPA 静态托管开关：false 时不注册 /console 挂载路由（404）；
    # true 但构建产物缺失时降级为 404 + 启动告警，不影响网关 API（FR-013）
    enabled: bool = True
    # 管理会话有效期秒数；下限 60 秒防止误配成“登录即过期”。
    # 会话存在进程内存（重启即全员登出，重新登录即可——单副本边界，与限流/熔断同约定）
    session_ttl_seconds: int = Field(default=86400, ge=60)
    # 登录端点防爆破限速：每分钟每来源 IP 允许的登录尝试次数。
    # 同时作为登录令牌桶的 burst（允许 N 次瞬时突发后进入分钟速率）
    login_rate_per_minute: int = Field(default=5, ge=1)


# 单个上游供应商（provider，如 OpenAI、DeepSeek、本地 vLLM）的连接配置。
# 对应 YAML 中 providers.<名称> 段；要求供应商提供 OpenAI 兼容（OpenAI-compatible）的接口。
class ProviderConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # 接口根地址，例如 https://api.openai.com/v1，网关会在后面拼接 /chat/completions 等路径
    base_url: str
    # 供应商的 API Key，用 SecretStr 包裹防止被打印到日志；为空时请求不带 Authorization 头
    api_key: SecretStr = SecretStr("")
    # 设为 False 时路由器会跳过该供应商，相当于临时下线，不用删除配置
    enabled: bool = True
    # 整个请求的超时秒数；大模型生成较慢，所以默认值给得比较宽松（120 秒）
    timeout_seconds: float = Field(default=120, gt=0)
    # 建立 TCP 连接的超时秒数；连不上应尽快失败，好让网关切到备用路由
    connect_timeout_seconds: float = Field(default=10, gt=0)
    # 额外附加的请求头，例如某些供应商要求的组织 ID、自定义鉴权头
    extra_headers: dict[str, str] = Field(default_factory=dict)
    # 由控制台新建或更改地址的外部连接，在建立连接前进行地址检查。
    public_only: bool = False

    # mode="after" 表示在字段全部校验完成后执行，此时 self 已是完整对象，可以直接修改字段
    @model_validator(mode="after")
    def normalize_url(self) -> ProviderConfig:
        # 去掉末尾的 "/"，避免拼接路径时出现 ".../v1//chat/completions" 这种双斜杠
        self.base_url = self.base_url.rstrip("/")
        return self


# 一条具体路由：把对外的模型别名映射到“某个供应商上的某个真实模型”。
class RouteTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # 供应商名称，必须是 providers 中已定义的键（由 GatewayConfig.validate_routes 校验）
    provider: str
    # 发给上游的真实模型名，例如 gpt-4o-mini、deepseek-chat
    model: str
    # 加权轮询时的权重；权重 3 的路由被选为首选的概率是权重 1 的 3 倍
    weight: int = Field(default=1, ge=1)
    # 这条路由支持哪种 API：
    #   chat = 只支持 /v1/chat/completions，responses = 只支持 /v1/responses，both = 两者都支持。
    # 有些供应商还没实现 Responses API，用这个字段过滤掉不支持的路由。
    api: Literal["chat", "responses", "both"] = "both"


# 一个模型别名的路由配置（对应 YAML 中 models.<别名> 段）。
# 客户端请求里写的 model 是别名（如 "smart"），网关再决定实际调用哪个供应商的哪个模型。
class ModelRouteConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # 路由策略：
    #   priority             = 优先级：按 routes 列表顺序尝试，前一个失败再试下一个
    #   weighted_round_robin = 加权轮询：按权重轮流选首选路由，用来分摊流量，其余路由仍作为备用
    strategy: Literal["priority", "weighted_round_robin"] = "priority"
    # 候选路由列表，至少一条（min_length=1），否则别名无路可走
    routes: list[RouteTarget] = Field(min_length=1)


# 单个真实模型的价格配置，用于计算每次请求的成本（cost）。
# 单位都是“每 100 万 Token 的价格”，与各大厂商官网的标价方式一致。
class PriceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # 输入（prompt）Token 单价
    input_per_million: float = Field(default=0, ge=0)
    # 输出（completion）Token 单价
    output_per_million: float = Field(default=0, ge=0)
    # 命中提示词缓存（prompt cache）的输入 Token 单价，通常比普通输入便宜；
    # 为 None 表示没有单独定价，计费时按普通输入单价算（见 app/services/usage.py）
    cached_input_per_million: float | None = Field(default=None, ge=0)


class CatalogModel(BaseModel):
    """按供应商和上游模型 ID 独立管理。未标注能力时保持原有透传行为。"""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    api: Literal["chat", "responses", "both"] = "both"
    capabilities: set[
        Literal["stream", "tools", "vision", "structured", "temperature", "top_p"]
    ] | None = None
    context_window: int | None = Field(default=None, ge=1)
    max_output_tokens: int | None = Field(default=None, ge=1)
    price: PriceConfig | None = None


# 网关总配置：对应整个 gateway.yaml 文件的顶层结构。
# 子配置都用 default_factory 生成默认实例，YAML 里不写对应段落时会自动使用默认值。
class GatewayConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # 服务名，会出现在就绪检查接口 /readyz 的返回中，便于区分多个部署实例
    service_name: str = "llm-gateway"
    environment: Literal["development", "test", "staging", "production"] = "development"
    # 旧版业务密钥仅用于离线迁移，运行时鉴权只读取托管密钥表。
    api_keys: list[SecretStr] = Field(default_factory=list)
    admin_api_keys: list[SecretStr] = Field(default_factory=list)
    # SQLite 数据库文件路径；相对路径以配置文件所在目录为基准（见 load_config）
    database_url: str = "data/gateway.db"
    # 结构化输出校验失败后，让模型自我修复的最大次数；0 表示不修复，直接返回 422 错误
    structured_output_retries: int = Field(default=1, ge=0, le=3)
    retry: RetryConfig = Field(default_factory=RetryConfig)
    circuit_breaker: CircuitBreakerConfig = Field(default_factory=CircuitBreakerConfig)
    rate_limit: RateLimitConfig = Field(default_factory=RateLimitConfig)
    stream_checkpoint: StreamCheckpointConfig = Field(default_factory=StreamCheckpointConfig)
    metrics: MetricsConfig = Field(default_factory=MetricsConfig)
    retention: RetentionConfig = Field(default_factory=RetentionConfig)
    console: ConsoleConfig = Field(default_factory=ConsoleConfig)
    # 供应商字典：键是供应商名称（在 routes 中引用），值是连接配置。首次启动可留空。
    providers: dict[str, ProviderConfig] = Field(default_factory=dict)
    # 模型别名字典：键是对外暴露的模型名，值是该别名的路由配置。首次启动可留空。
    models: dict[str, ModelRouteConfig] = Field(default_factory=dict)
    # 价格表：键是上游真实模型名（RouteTarget.model），不是对外别名；没配价格的模型成本记为 0
    pricing: dict[str, PriceConfig] = Field(default_factory=dict)
    catalog: dict[str, dict[str, CatalogModel]] = Field(default_factory=dict)
    default_model: str | None = None

    # 跨字段校验：所有路由引用的供应商都必须在 providers 中定义过。
    # 单个字段的校验发现不了这类“引用不存在”的错误，所以要在整个模型校验完成后（mode="after"）检查。
    @model_validator(mode="after")
    def validate_routes(self) -> GatewayConfig:
        # 用集合推导式收集所有找不到的供应商名，集合会自动去重
        unknown = {
            route.provider
            for model in self.models.values()
            for route in model.routes
            if route.provider not in self.providers
        }
        if unknown:
            # 在 model_validator 中抛 ValueError，Pydantic 会把它包装成 ValidationError，服务启动失败
            # sorted 让报错信息顺序固定，方便阅读和测试断言
            raise ValueError(f"Routes reference unknown providers: {sorted(unknown)}")
        if self.environment == "production":
            if not any(key.get_secret_value() for key in self.admin_api_keys):
                raise ValueError("Production requires at least one non-empty admin_api_keys value")
            if not self.rate_limit.enabled:
                raise ValueError("Production requires rate_limit.enabled=true")
            # 第四条生产底线：指标端点开启时必须要求管理密钥鉴权，
            # 因为 /metrics 暴露模型别名、供应商名、调用量等业务敏感信息
            if self.metrics.enabled and not self.metrics.auth_required:
                raise ValueError("Production requires metrics.auth_required=true when metrics.enabled")
        return self


# 加载并校验网关配置。
# 参数 path：配置文件路径；不传时读取环境变量 GATEWAY_CONFIG，再不行就用当前目录下的 gateway.yaml
# 返回值：校验通过的 GatewayConfig 对象，其中 database_url 已解析为绝对路径
# 可能抛出：FileNotFoundError（文件不存在）、yaml.YAMLError（YAML 语法错误）、
#           pydantic.ValidationError（字段类型 / 取值不合法，或路由引用了未定义的供应商）
def load_config(path: str | Path | None = None) -> GatewayConfig:
    # 路径优先级：函数参数 > 环境变量 GATEWAY_CONFIG > 默认文件名 gateway.yaml
    config_path = Path(path or os.getenv("GATEWAY_CONFIG", "gateway.yaml"))
    # 相对路径以当前工作目录为基准
    if not config_path.is_absolute():
        config_path = Path.cwd() / config_path
    # 兜底：用户既没传路径、也没设环境变量，且当前目录没有 gateway.yaml 时，
    # 改用项目自带的 gateway.example.yaml，让服务开箱即可启动（例如直接跑测试或演示）。
    # 只要用户明确指定了路径，就不做兜底，文件不存在时直接报错，避免悄悄用错配置。
    environment = os.getenv("GATEWAY_ENV", "development").lower()
    if not config_path.exists() and path is None and "GATEWAY_CONFIG" not in os.environ:
        if environment == "production":
            raise FileNotFoundError(
                f"Production configuration not found: {config_path}. Set GATEWAY_CONFIG explicitly."
            )
        # __file__ 是 app/config.py，parent.parent 即项目根目录
        bundled_example = Path(__file__).resolve().parent.parent / "gateway.example.yaml"
        if bundled_example.exists():
            config_path = bundled_example
    # 用 safe_load 而不是 load：safe_load 只构造基础类型，不会执行 YAML 里的任意 Python 对象标签，更安全。
    # 空文件解析结果是 None，用 "or {}" 转成空字典，交给 Pydantic 报出“缺少必填字段”这样更清楚的错误。
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    # 先展开 ${ENV} 占位符，再交给 Pydantic 做类型转换和校验
    expanded = _expand_env(raw)
    if isinstance(expanded, dict) and "environment" not in expanded:
        expanded["environment"] = environment
    config = GatewayConfig.model_validate(expanded)
    # 数据库相对路径以“配置文件所在目录”为基准，而不是当前工作目录。
    # 这样无论从哪个目录启动服务，同一份配置总是指向同一个数据库文件。
    db_path = Path(config.database_url)
    if not db_path.is_absolute():
        config.database_url = str((config_path.parent / db_path).resolve())
    return config
