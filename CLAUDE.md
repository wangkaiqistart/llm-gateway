# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 项目概述

统一 LLM 网关：对客户端暴露 OpenAI 兼容 API，内部负责供应商路由（模型别名）、重试与故障转移、熔断、限流、SSE 流式转发、结构化输出校验与自动修复、Prompt 模板版本管理和用量/成本记账。技术栈为 Python 3.10+ / FastAPI / Pydantic 2 / httpx / aiosqlite。

**语言约定：所有代码注释和文档使用中文。** 现有代码采用「模块头注释块 + 逐行解释」的高密度中文注释风格，说明每个模块在整体架构中的位置和设计决策，新代码应保持这一风格。

## 常用命令

```bash
# 安装依赖（使用 uv 管理）
uv sync --extra dev

# 首次配置
cp gateway.example.yaml gateway.yaml   # 或直接用自带的 example 配置启动
cp .env.example .env                   # 填入 GATEWAY_API_KEY / 上游供应商 Key

# 本地运行
GATEWAY_CONFIG=gateway.yaml uv run uvicorn app.main:app --reload --port 8000

# 测试（全部测试都不访问真实网络；含覆盖率门禁 ≥ 85%）
uv run pytest -q

# 运行单个测试
uv run pytest tests/test_gateway.py::test_chat_retries_then_falls_back_and_records_usage -q --no-cov

# Lint（ruff，行宽 110，规则 E/F/I/B/UP）
uv run ruff check .

# 类型检查（pyright basic，含 app 和 tests）
uv run pyright

# Docker
docker compose up --build

# 抓取指标（Prometheus 文本格式；metrics.auth_required: true 时需带管理 Key）
curl -s http://localhost:8000/metrics

# 以上命令都有 make 别名：make install / run / test / lint / typecheck / check / docker
# CI 同款全套门禁一把梭
make check
```

启动后访问 `http://localhost:8000/docs`（OpenAPI）、`/healthz`、`/readyz`、`/metrics`。

## 工程化约定

- **变更记录**：显著变更写入 `CHANGELOG.md`「未发布」章节，发布时定版；版本号语义化（SemVer）。
- **本地挂钩**：`uv run pre-commit install` 启用 commit 前 ruff + 文件卫生检查（配置在 `.pre-commit-config.yaml`，规则与 CI 一致）。
- **许可证**：Apache-2.0（`LICENSE`），新文件无需逐个加协议头，但保留既有声明。

启动后访问 `http://localhost:8000/docs`（OpenAPI）、`/healthz`、`/readyz`。

## 架构

### 组件组装（app/main.py）

`create_app()` 是工厂函数，组件在 lifespan 中按序创建并挂到 `app.state` 上（单例 + 简单依赖注入）：

```
GatewayConfig ─┬─► run_migrations    schema 版本化迁移（core/migration.py，版本表 + 线性迁移）
               ├─► PromptRepository   Prompt 模板存储与渲染（SQLite + Jinja2 沙箱）
               ├─► UsageRepository    用量/成本/流式检查点/聚合统计（SQLite，与上面共用库文件）
               ├─► ModelRouter        别名 → 候选路由排序，维护按供应商的熔断状态
               ├─► UpstreamClient     上游 HTTP 客户端（共享连接池）
               ├─► InMemoryRateLimiter 入口令牌桶限流
               ├─► MetricsRegistry    进程内指标聚合（core/metrics.py，/metrics 渲染）
               ├─► RetentionService   后台数据保留清理（services/retention.py，asyncio 任务）
               └─► GatewayService     核心编排（构造函数注入以上全部，含可选 metrics）
```

`create_app(config, http_client=...)` 的两个可选参数是测试的关键注入点（见下）。注意：模块级 `app = create_app()` 在导入时就会执行 `load_config()`，没有 `gateway.yaml` 时自动回退到 `gateway.example.yaml`。

### 请求处理流程

`app/api/routes.py` 是薄路由层（鉴权 → 限流 → 调用服务 → 包装响应），业务逻辑全部在 `app/services/`：

- **GatewayService（gateway.py）**：核心编排。非流式 `call_json` 流程：取候选路由 → 每条路由内重试（仅 retryable 错误，指数退避+抖动）→ 失败切下一条路由（fallback）→ 成功后本地 JSON Schema 校验 → 校验失败把错误输出+修复提示追加进对话重试（最多 `structured_output_retries` 次）→ finally 中无论如何都写用量记录。
- **流式关键约束**：向客户端发出第一个字节后就**不能再切换路由**（否则输出前后不连贯），所以重试和 fallback 只发生在首字节之前；边转发边解析 SSE 提取 usage 和检查点文本；每转发一块前检查客户端断开。
- **ModelRouter（router.py）**：`candidates()` 返回有序路由列表。策略：`priority`（按序尝试）和 `weighted_round_robin`（加权轮询分摊流量，其余路由仍为备选）。熔断为简化版：连续失败达阈值 → 打开并跳过该供应商 → 冷却后直接恢复（无半开状态）。熔断状态在进程内存中。
- **模型选择**：客户端传别名（如 `smart`）；也可传 `别名::供应商::真实模型名`（如 `smart::openai::gpt-4o`）锁定具体路由，此时不切换 fallback。
- **UpstreamClient（upstream.py）**：只发一次请求，不负责重试。错误分两类：超时/网络错误/retry_statuses 状态码 → `retryable=True`；其他 HTTP 错误 → `retryable=False`（直接换路由）。
- **错误体系（core/errors.py）**：所有业务异常继承 `GatewayError`，统一转成 OpenAI 风格错误体 `{"error": {message, type, param, code}}`，保证 OpenAI SDK 能解析。`UpstreamError.retryable` 决定重试行为；`StructuredOutputError` 表示结构化输出修复次数用尽。
- **鉴权（core/security.py）**：`Authorization: Bearer` 或 `x-api-key`；Key 只存 SHA-256 前 16 位指纹（用于限流和记账，不存明文）。`api_keys` 配置为空 = 开发模式（不鉴权，按 IP 指纹限流）。管理接口（`/admin/*`）用独立的 `admin_api_keys`。
- **Prompt 注入**：请求中网关私有字段 `gateway_prompt` 引用模板，`prepare_body` 渲染后注入（Chat → messages 首/尾；Responses → instructions 拼接），随后删掉该字段再转发上游。

### 可观测性（core/metrics.py、core/access_log.py、services/retention.py、core/migration.py）

- **指标（/metrics）**：`MetricsRegistry` 手写 Prometheus 文本格式（零新依赖），Counter + 固定桶直方图；GatewayService 在关键点旁路上报（try/except 兜底，观测失败不影响业务）；熔断 gauge 渲染时直接从 `ModelRouter.status()` 拉取（单一真值）。`metrics.auth_required` 可配置，production 强制 true。
- **访问日志（AccessLogMiddleware）**：每个业务请求一行 key=value 日志；request_id/identity/model 通过 `request.state` 从路由层和 GatewayService 传递；噪音路径（/healthz /readyz /metrics）不记录；只记指纹不记明文 Key。
- **用量聚合（/admin/usage/summary）**：SQL GROUP BY 聚合 + 分位数进程内最近秩法；`/admin/usage` 支持 since/until（ISO 8601，query 里未编码的时区 `+` 被还原容忍）；时间解析归一化在 `usage.parse_time_param`。
- **数据保留（RetentionService）**：lifespan 中 create_task 启动、关闭时 cancel + gather 优雅取消；单轮失败记日志下轮重试；不提供禁用开关。
- **Schema 迁移（core/migration.py）**：`MIGRATIONS` 线性版本列表，已发布的迁移永不修改；`schema_version` 单行表，无表/无行视为 v0（存量库识别）；每步单独 commit，失败即启动中止；版本高于代码拒绝迁移。两个 Repository 的 `initialize()` 已薄壳化为调用 `run_migrations`。

### 配置（app/config.py）

- YAML + `${ENV_VAR}` / `${ENV_VAR:-默认值}` 环境变量展开（密钥放 .env，不进配置文件）。
- 所有配置模型 `extra="forbid"`，启动时 Pydantic 校验失败直接拒绝启动（fail fast）。
- 跨字段校验在 `model_validator(mode="after")`：路由引用的 provider 必须已定义；`environment: production` 强制要求非空 api_keys/admin_api_keys、开启限流，且 `metrics.enabled` 时 `metrics.auth_required=true`（第四条底线）。
- `database_url` 相对路径以**配置文件所在目录**为基准解析（不是工作目录）。
- 保留策略默认值：用量 90 天 / 检查点 24 小时 / 每小时清理（`retention` 段）。

### 请求模型（app/schemas.py）

OpenAI 参数太多无法逐一声明，所以请求模型继承 `FlexibleModel`（`extra="allow"`），未声明的字段（tools、seed 等）原样透传上游；转发时用 `model_dump(exclude_none=True)` 避免 null 字段触发上游报错。只有网关需要读取/校验的字段（model、messages、stream、gateway_prompt 等）才显式声明。

## 测试方式（tests/）

测试**零真实网络**，两段都用 mock：

1. **上游侧**：`httpx.MockTransport(handler)` 拦截网关发往上游的请求，由测试里的 handler 函数伪造响应（模拟 429、错误 JSON、SSE 流等），通过 `create_app(config, http_client=...)` 注入。
2. **网关侧**：`httpx.ASGITransport` 进程内直连 FastAPI 应用，不启动端口。

`tests/conftest.py` 的 `make_config(database, **overrides)` 构造测试配置（退避为 0 让测试跑得快、默认关限流、primary/fallback 双供应商），`gateway_client(config, handler)` 是异步上下文管理器产出测试客户端。新增测试沿用这套设施，数据库一律用 `tmp_path`。

## 其他注意点

- 用量记录写入失败只记日志不影响业务结果（`_record_usage_safely` 包装）。
- 状态码 499 表示客户端中途断开（Nginx 惯例）。
- 多副本部署的已知边界（README「当前边界」）：限流/熔断在进程内存，需迁 Redis；SQLite 账本需迁 PostgreSQL。
- `docs/console/` 是管理控制台的纯前端原型（模拟数据，不连 FastAPI），接入点见 `docs/console/README.md`。
- `.specify/` 是 speckit 工作流脚手架，`.specify/memory/constitution.md` 是项目宪法
  （最高治理文档，含七条核心原则），开发时应遵守。
- CI（`.github/workflows/ci.yml`）在 PR 和 push main 时强制执行 ruff → pyright → pytest+覆盖率。
- 项目宪法定义了不可违反的约束（OpenAI 兼容、透明转发、fail-fast 配置等），
  详见 `.specify/memory/constitution.md`。
