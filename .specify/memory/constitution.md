# Unified LLM Gateway Constitution

## Core Principles

### I. OpenAI 兼容优先（OpenAI Compatibility First）

对外契约 MUST 与 OpenAI API 保持兼容，这是网关存在的根基：

- 对外接口（`/v1/chat/completions`、`/v1/responses`、`/v1/models`）的语义与
  OpenAI 对应接口对齐；客户端只需替换 `base_url` 即可用 OpenAI SDK 调用网关。
- 所有错误响应 MUST 使用 OpenAI 风格错误体
  `{"error": {"message", "type", "param", "code"}}`，包括 422 请求校验失败，
  保证 OpenAI SDK 能统一解析错误并抛出对应异常。
- 任何破坏 OpenAI 兼容性的接口改动属于 MAJOR 级治理变更（见 Governance），
  MUST 先评审迁移方案再实施。

### II. 透明转发（Transparent Pass-through）

网关是代理，不是终审者。OpenAI 参数庞大且持续新增，网关无法逐一建模：

- 网关未显式声明的请求字段（tools、seed、logprobs 等）MUST 原样透传上游
  （请求模型继承 `FlexibleModel`，`extra="allow"`）。
- 转发前 MUST 剥离网关私有扩展字段（如 `gateway_prompt`），否则部分上游会因
  未知参数返回 400。
- 序列化时 MUST 使用 `exclude_none=True`，不向上游注入客户端未填写的 null 字段。

### III. 配置快速失败与生产安全底线（Fail-Fast Configuration & Production Safety）

- 全部配置模型 MUST `extra="forbid"` 并在启动时经 Pydantic 校验；非法配置
  （含路由引用未定义供应商等跨字段错误）MUST 拒绝启动，而不是运行到一半才出错。
- 密钥 MUST 通过 `${ENV_VAR}` / `${ENV_VAR:-默认值}` 占位符从环境变量注入，
  不明文落盘到配置文件；运行时用 `SecretStr` 防止意外打印。
- `environment: production` MUST 同时满足：至少一个非空 `api_keys`、独立的
  非空 `admin_api_keys`、`rate_limit.enabled=true`。

### IV. 网关层内建可靠性（Built-in Gateway Reliability）

重试、故障转移、熔断、限流是网关的职责，MUST NOT 下放给客户端：

- 只有 `retryable` 的上游错误（超时、网络错误、429/5xx 等临时故障）才在
  同一路由内重试，重试 MUST 带指数退避与随机抖动；确定性失败（400/401 等）
  MUST 直接切换下一条路由（fallback）。
- 流式请求一旦向客户端发出第一个字节，MUST NOT 再切换路由（否则输出前后
  不连贯）；重试与 fallback 只允许发生在首字节之前。
- 结构化输出 MUST 在网关本地做二次 JSON Schema 校验，校验失败按配置的修复
  次数让模型自我修复，次数用尽才返回错误。

### V. 每次调用可观测（Per-Call Observability）

- 每个请求 MUST 写入用量记录，无论成功、失败还是客户端中途断开（在
  `finally` 中完成）；记录含请求 ID、入口、模型别名与真实模型、供应商、
  Token 细分、成本、延迟、TTFT、重试与 fallback 次数、Prompt 版本。
- 用量写入失败 MUST NOT 影响已产生或正在产生的业务结果（safe 包装只记日志）。
- 日志与数据库中 MUST NOT 出现明文 API Key，只允许 SHA-256 指纹。

### VI. 零真实网络测试（Zero-Network Testing）

- 测试 MUST NOT 访问真实上游供应商：上游用 `httpx.MockTransport` 模拟，
  网关用 `httpx.ASGITransport` 在进程内调用，不启动真实端口。
- 每个测试的 SQLite 数据库 MUST 放在独立的 `tmp_path` 下，互不干扰。
- 测试配置 MUST 将重试退避置 0、默认关闭限流，保证测试快速且稳定。

### VII. 简单性与明确边界（Simplicity & Explicit Boundaries）

- YAGNI：进程内限流与熔断、SQLite 账本是第一阶段明确接受的边界，多副本
  方案（Redis 分布式状态、PostgreSQL 账本）列为后续演进，MUST NOT 提前构建。
- 引入超出当前边界的复杂度（新中间件、新抽象层）MUST 在评审中说明必要性。
- 已知边界 SHOULD 在 README「当前边界」章节中显式登记，新能力落地时同步更新。

## 技术栈与安全约束

- 技术栈固定为：Python >= 3.10、FastAPI、Pydantic 2、httpx、aiosqlite、
  Jinja2（沙箱）、jsonschema、PyYAML。
- 依赖管理与工具链：uv（`uv sync --extra dev`）、ruff（line-length 110，
  规则 E/F/I/B/UP）、pytest + pytest-asyncio（`asyncio_mode = "auto"`）。
- 安全硬性要求：
  - Prompt 模板属于不可信输入，渲染 MUST 使用 `SandboxedEnvironment` +
    `StrictUndefined`（防服务端模板注入 SSTI），`autoescape=False` 仅在
    输出纯文本提示词的场景下允许。
  - YAML MUST 用 `safe_load` 解析。
  - 调用方 Key 与上游 Key 分离；管理接口（`/admin/*`）使用独立的
    `admin_api_keys` 鉴权。
- 代码注释与文档语言为中文，遵循仓库现有的高密度中文注释风格
  （模块头注释块说明架构位置 + 关键行内解释），详见 CLAUDE.md。

## 开发工作流与质量门禁

- 合并前 MUST 通过 `uv run pytest -q` 与 `uv run ruff check .`。
- 新增或修改的网关行为 MUST 有对应的端到端测试（经由真实 HTTP 接口路径，
  上游 mock），不允许只测内部函数。
- 重点回归范围（与 README「测试与质量门禁」一致）：
  - 鉴权和 OpenAI 风格错误格式
  - 模型别名、`别名::供应商::模型` 锁定路由与 API 能力过滤
  - 重试、退避、fallback 和熔断
  - Chat / Responses 非流式请求
  - SSE 流式转发、客户端断开和用量提取
  - JSON Schema 校验和自动修复
  - Prompt 版本、变量渲染和注入
  - 限流和用量成本记录
- 面向使用者的行为变更 MUST 同步更新 README 与 CLAUDE.md。

## Governance

- 本宪法是仓库最高治理文档；与之冲突的代码、文档或实践以宪法为准，
  除非按下方流程完成修订。
- 修订流程：提出修订（说明动机）→ 评审通过 → 更新本文件与版本行 →
  评估存量代码是否需要迁移，并在 PR 中附迁移计划。
- 版本语义：MAJOR = 删除原则或不兼容的原则重定义；MINOR = 新增原则或
  章节、实质性扩展既有指引；PATCH = 措辞澄清、笔误修正等非语义调整。
- 合规检查在代码评审中执行：评审者 MUST 核对改动是否违反任一原则，
  尤其是兼容性破坏（原则 I）、字段透传（原则 II）与安全底线（原则 III）。
- 运行时开发指引（命令、架构导航）见仓库根目录 CLAUDE.md；宪法与 CLAUDE.md
  冲突时以宪法为准，并应尽快修正 CLAUDE.md。
- 文件顶部的 Sync Impact Report 是临时审查材料，提交（commit）前 MUST 删除。

**Version**: 1.0.0 | **Ratified**: 2026-12-19 | **Last Amended**: 2026-12-19
