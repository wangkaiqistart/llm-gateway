# Unified LLM Gateway

一个面向 Agent 平台的统一大模型网关。上层应用只需要对接一个 OpenAI Compatible API，网关负责供应商路由、模型别名、重试与故障转移、流式转发、结构化输出、Prompt 模板、鉴权、限流以及用量和成本记录。

本仓库用于完整复刻一个可本地运行、可测试、可逐步扩展到生产环境的 Python/FastAPI LLM Gateway。

## 目标

- 为客户端提供兼容 OpenAI SDK 的统一入口。
- 通过模型别名屏蔽不同供应商的真实模型名称。
- 支持多个 OpenAI-compatible 上游供应商和备用路由。
- 在网关层统一处理重试、指数退避、熔断和限流。
- 支持 Chat Completions、Responses API 和 SSE 流式响应。
- 支持 JSON Schema 结构化输出校验和自动修复。
- 管理可版本化的 Prompt 模板，并在请求中自动注入。
- 记录 Token、成本、延迟、TTFT、重试和 fallback 信息。

## 架构

![Unified LLM Gateway architecture](docs/images/architecture.svg)

请求处理流程：

![LLM Gateway request flow](docs/images/request-flow.svg)

## 计划实现的能力

### OpenAI Compatible API

- `POST /v1/chat/completions`
- `POST /v1/responses`
- `GET /v1/models`

`/v1/models` 同时返回网关模型别名和可直接选择的具体路由模型。别名适合日常调用；具体模型 ID 的格式为 `别名::供应商::真实模型名`，例如：

```json
{
  "model": "smart::openai::gpt-4o"
}
```

选择具体模型后仍会经过网关鉴权、限流、用量记录和能力校验，但只会调用指定的供应商和真实模型，不会切换到其他 fallback 路由。

### Prompt 管理

- `POST /v1/prompts`：创建模板版本
- `GET /v1/prompts`：查询模板版本
- `GET /v1/prompts/{prompt_id}`：查询指定版本或激活版本
- `POST /v1/prompts/{prompt_id}/render`：渲染预览
- 在 Chat 请求中通过 `gateway_prompt` 注入 system/developer 消息
- 在 Responses 请求中注入 `instructions`

### 路由与可靠性

- `priority` 优先级路由
- `weighted_round_robin` 加权轮询
- 同一路由重试
- 供应商 fallback
- 指数退避和随机抖动
- 按供应商熔断
- SSE 首个数据块之前允许重试和切换路由

### 安全与治理

- `Authorization: Bearer <key>`
- `X-API-Key: <key>`
- API Key 只保存不可逆指纹
- 进程内令牌桶限流
- OpenAI 风格错误响应
- 管理接口和业务接口可独立扩展权限

### 用量与成本

记录以下字段：

- 请求 ID、入口协议、调用方指纹
- 请求模型别名、真实模型和供应商
- 输入、输出、缓存 Token
- 成本、总延迟、流式 TTFT
- 重试次数、fallback 次数
- Prompt ID 和版本
- 错误类型、错误信息和 HTTP 状态码

## 预期目录结构

```text
llm-gateway/
├── app/
│   ├── api/routes.py              # HTTP 接口
│   ├── config.py                  # YAML 和环境变量配置
│   ├── schemas.py                 # Pydantic 请求模型
│   ├── main.py                    # FastAPI 应用和生命周期
│   ├── core/
│   │   ├── errors.py              # 统一错误
│   │   ├── security.py            # API Key 鉴权
│   │   └── rate_limit.py          # 令牌桶限流
│   └── services/
│       ├── gateway.py             # 请求编排
│       ├── router.py              # 模型路由和熔断
│       ├── upstream.py             # 上游 HTTP 调用
│       ├── structured.py           # JSON Schema 校验
│       ├── prompts.py              # Prompt 仓库和渲染
│       └── usage.py                # 用量、成本和检查点
├── tests/
├── gateway.example.yaml
├── docker-compose.yml
├── Dockerfile
├── Makefile
└── pyproject.toml
```

## 技术栈

- Python 3.10+
- FastAPI
- Pydantic 2
- httpx
- aiosqlite
- Jinja2 Sandbox
- jsonschema
- PyYAML
- pytest、pytest-asyncio、ruff

## 本地开发

以下命令用于新安装。已有部署先按下方步骤迁移，保留原主密钥。

```bash
uv sync --extra dev
cp -n gateway.example.yaml gateway.yaml
# 仅当 .env 不存在时生成两个独立密钥，不在终端输出。
(umask 077 && uv run python - <<'PY'
from cryptography.fernet import Fernet
from secrets import token_urlsafe
with open(".env", "x") as f:
    print("GATEWAY_ADMIN_API_KEY=" + token_urlsafe(32), file=f)
    print("GATEWAY_MASTER_KEY=" + Fernet.generate_key().decode(), file=f)
PY
)
make run
```

在另一个终端执行 `make console-install && make console-dev`，打开 [管理控制台](http://localhost:5173/console/)，用 `GATEWAY_ADMIN_API_KEY` 登录。首次启动目录为空，在「动态配置」中添加供应商、发现或手动登记模型，再新增路由别名并发布。第一个别名自动设为默认。进入「应用管理」创建应用，在「API 密钥」签发业务密钥供 SDK 和在线调试使用。

`make run` 加载项目根目录的 `.env`，已导出的环境变量优先。修改启动配置后需重启。健康检查使用 `/healthz` 和 `/readyz`，两者均不探测上游。

### 从旧版部署配置迁移

1. 停止网关，备份旧版 SQLite、YAML 和环境文件。保持原数据库路径、管理员密钥和主密钥不变。若从未配置主密钥，先生成一次 Fernet 密钥并设置 `GATEWAY_MASTER_KEY`。
2. 保留原文件和供应商凭据，运行 `uv run python -m app.migrate_config` 演练。演练需要已建表的 v4 数据库。确认记录数后执行 `uv run python -m app.migrate_config --apply`，提交前会验证每个已发布版本。
3. 迁移会加密部署凭据与自定义请求头，更新各历史版本的凭据引用，保留版本号和说明。没有已发布版本时从旧 YAML 建立首版。旧业务密钥按摘要导入独立应用，保留全部模型权限，已撤销或停用的密钥不会重新启用。
4. 精简启动配置时保留部署所需的非默认参数。重启并核对版本、应用、密钥和路由。恢复旧版程序时一并还原备份的配置和数据库。

## Docker

```bash
docker compose up --build
```

默认将本地 `./data` 挂载到容器内 `/app/data`，用于保存开发环境数据库。

## OpenAI SDK 示例

```python
from openai import OpenAI

client = OpenAI(
    base_url="http://localhost:8000/v1",
    api_key="replace-with-a-long-random-secret",
)

response = client.chat.completions.create(
    model="smart",
    messages=[{"role": "user", "content": "解释什么是 Agent Loop"}],
    temperature=0.2,
)

print(response.choices[0].message.content)
```

## 配置示例

```yaml
# 启动配置。供应商、模型、路由和业务密钥在控制台维护。
service_name: unified-llm-gateway
environment: ${GATEWAY_ENV:-development}
database_url: data/gateway.db
admin_api_keys:
  - ${GATEWAY_ADMIN_API_KEY}
metrics:
  auth_required: true
```

生产环境设置 `GATEWAY_ENV=production`，必须配置管理员密钥、启用限流并保护已启用的指标端点。未配置管理员密钥时登录和管理接口返回 503。

## 可观测性

### 指标端点（Prometheus）

`GET /metrics` 输出 Prometheus 文本格式，进程内聚合、零外部依赖：

```bash
curl -s http://localhost:8000/metrics
# 需要鉴权时（metrics.auth_required: true）：
curl -s http://localhost:8000/metrics -H "Authorization: Bearer <admin-key>"
```

指标族（13 个）覆盖：请求总数 / 错误数 / 时延直方图（按接口、模型别名）、流式 TTFT 直方图、每供应商熔断状态与连续失败、重试与 fallback 累计、上游错误按可重试性分类、结构化修复次数。抓取配置：

```yaml
# prometheus.yml
scrape_configs:
  - job_name: llm-gateway
    static_configs: [{ targets: ["网关地址:8000"] }]
    authorization: { credentials: "<管理密钥>" }   # auth_required: true 时需要
```

### 访问日志

每个业务请求一行结构化日志（`request_id` / 身份指纹 / 模型别名 / 路径 / 状态码 / 耗时），健康检查与指标端点不产生日志；日志中只有 SHA-256 指纹，永不出现明文 API Key。流式请求的访问日志在流结束后输出。

### 用量聚合统计

```bash
# 按模型别名分组（也可 group_by=provider / caller），支持 since/until 时间过滤
curl -s "http://localhost:8000/admin/usage/summary?group_by=model&since=2026-12-13T00:00:00Z" \
  -H "Authorization: Bearer <admin-key>"

# 原始记录查询同样支持时间过滤
curl -s "http://localhost:8000/admin/usage?since=2026-12-13T00:00:00Z" -H "Authorization: Bearer <admin-key>"
```

每组返回请求数、成功/失败/取消数、错误率、Token 汇总、成本汇总、时延与 TTFT 的 p50/p95/p99（进程内最近秩法）。`group_by=provider` 额外返回 `unattributed_requests`（所有路由都失败、无法归属供应商的请求数）。这是管理控制台「运行概览 / 趋势图」的数据源。

### 数据保留与清理

`retention` 配置段控制（默认：用量记录保留 90 天、流式检查点保留 24 小时、每小时清理一轮）。后台任务自动删除过期数据，不提供禁用开关——想等效禁用就把保留期设成极大值。

### Schema 迁移

数据库结构由 `schema_version` 表版本化管理，启动时自动应用缺失的迁移步骤；存量库（迁移机制之前建出的）识别为版本 0 无损收编，版本高于代码时拒绝启动。

## 测试与质量门禁

```bash
uv run pytest -q
uv run ruff check .
```

重点测试范围：

- 鉴权和错误格式
- 模型别名和 API 能力过滤
- 重试、退避、fallback 和熔断
- Chat / Responses 非流式请求
- SSE 流式转发、断开和用量提取
- JSON Schema 校验和自动修复
- Prompt 版本、变量渲染和注入
- 限流和用量成本记录
- 指标端点、访问日志与用量聚合
- 数据保留清理与 schema 迁移

## 复刻实施顺序

1. 初始化 Python 项目和 FastAPI 应用。
2. 实现配置模型、环境变量展开和启动校验。
3. 实现 OpenAI Compatible Chat 接口。
4. 实现上游客户端、模型别名和优先级路由。
5. 增加重试、fallback、熔断和限流。
6. 增加 SSE 流式转发和客户端断开处理。
7. 增加 Responses API。
8. 增加 JSON Schema 校验和结构化输出修复。
9. 增加 Prompt 模板版本管理。
10. 增加 SQLite 用量账本、成本计算和流式检查点。
11. 补齐自动化测试、Docker 和运行文档。

## 当前边界

本项目第一阶段以“行为复刻和本地可运行”为目标；指标、日志、用量聚合、数据保留与
schema 迁移等可观测性基建已落地。当前已知边界：

- Redis 分布式限流和熔断（多副本时状态各实例独立）
- PostgreSQL 用量账本
- 上游供应商健康检查
- 流式 checkpoint 的加密、过期策略与租户隔离（保留期清理已实现）
- 指标为 Prometheus 文本协议子集：支持 counter/gauge/直方图桶/标签转义，
  不支持 exemplars、native histograms、OpenMetrics 元数据
- 指标与熔断状态随进程重启归零（Prometheus counter 语义，靠 `rate()` 处理）；
  多副本部署各实例独立暴露，由抓取端按 instance 标签聚合
- 保留清理只删除数据释放空间供复用，SQLite 文件体积不会自动缩小
  （需要 VACUUM，会锁库，暂不引入）
- 聚合分位数对查询范围内的数据即时计算（最近秩法，精确值）；
  指标侧直方图为桶插值近似，两者口径不同
- 访问日志为 key=value 单行文本（非 JSON 结构化日志），流式请求的
  日志在流结束后输出

## 管理控制台（console/）

React 单页应用（`console/` 目录，独立 npm 包）。全部页面已就位：

- 运行概览 / 调用日志 / 用量与成本（真实数据，specs/002）
- 模型路由展示候选顺序、权重与熔断状态，支持进入动态配置编辑。
- Prompt 模板（全功能：新建 / 版本历史 / 激活回滚 / 归档 / 渲染预览）
- 在线调试支持多会话、System Prompt、模板、Temperature、Top P 和最大输出 Token，可切换 SSE 或 JSON。每轮可查看请求和响应，复制 cURL、Python 或 Java 示例。示例通过环境变量 `GATEWAY_API_KEY` 读取密钥，复制前请检查消息和模板变量。
- 模型对比支持最多三个目标并行，独立展示结果和错误。按请求 ID 查询命中模型、费用和用量，端到端输出速度按输出 Token 除以总秒数计算。
- 供应商、模型列表、系统设置可查看脱敏配置并进入动态配置。
- 应用管理和 API 密钥支持业务接入、授权、轮换、费用追踪和停用。

部署形态：**单镜像**（Dockerfile 两阶段：node 构建前端 → python 运行时），
`docker compose up --build` 后访问 `http://localhost:8000/console/` 即完整控制台；
源码运行需先 `make console-build`（SPA 托管探测仓库 `console/dist`），
深链接（如 `/console/logs?model=x`）刷新不 404，`console.enabled: false`
可整体下线。

### 开发形态

```bash
# 终端 1：网关（8000）
make run

# 终端 2：前端 dev server（5173，/v1 与 /admin 代理到 8000，同源 Cookie）
make console-install   # 首次
make console-dev

# 无后端纯前端开发（mock 数据层，不起网关）
cd console && VITE_API_MODE=mock npm run dev
```

登录：`POST /admin/session` 验证管理密钥后签发 `HttpOnly + SameSite=Strict`
会话 Cookie（有效期 `console.session_ttl_seconds`，默认 24 小时）；登录端点
按来源限速防爆破（`console.login_rate_per_minute`，默认 5 次/分钟）。既有
`Authorization: Bearer` / `x-api-key` 管理接口调用方式不受影响（双通道并存）。

### M5 应用与密钥管理

新接口需要配置独立管理密钥。首次启动自动迁移至 SQLite v4，新增应用、托管密钥、配置版本和供应商加密凭据表，不改写历史用量。升级前请备份数据库，旧版程序会拒绝打开较高版本的库。

1. 在「应用管理」新建应用，勾选允许访问的模型别名。空列表允许全部别名，含未来新增的别名。锁定目标仍受别名授权限制。
2. 在「API 密钥」选择应用，签发密钥并立即保存。密钥仅在签发或轮换时展示，库中只存完整 SHA-256 摘要及用于关联账本的短指纹。托管密钥仅可访问模型列表、Chat 和 Responses。
3. 停用可恢复，撤销不可恢复。直接轮换会立即撤销原密钥并沿用过期时间。需要无中断切换时，先另行签发，等调用方更新后再撤销旧密钥。
4. 应用级令牌桶由该应用全部密钥共享，每分钟补充量与桶容量相同。网关原有限流仍单独生效。月预算按 UTC 自然月内保留的已入账费用计算，达到预算返回 429。未定价、账本缺失、保留期不足或并发在途请求均会影响实际费用控制。

管理接口包括 `GET/POST /admin/apps`、`PUT /admin/apps/{id}`、`GET/POST /admin/keys` 和 `POST /admin/keys/{fingerprint}/{enable|disable|rotate|revoke}`。旧版 YAML 的 `api_keys` 仅供离线迁移使用。没有可用托管密钥时，匿名请求和无效业务密钥均返回 401。

### M6 动态配置管理

从「系统设置」或供应商、模型、路由页进入「动态配置」。修改后核对差异，填写变更说明并确认发布。发布时自动校验，也可以先单独校验。版本历史可载入旧版或当前部署文件的策略作为草稿，重新发布后产生新版本。发布仅作用于新请求，已开始的调用沿用原网关与价格表。

- **初始化**　`GET /admin/config/runtime` 返回当前配置、版本和发布历史。版本 0 来自部署 YAML，按供应商和模型 ID 从已有路由补齐独立目录。未指定默认模型时优先选择可用的 `smart`，其次选择首个可用的聊天别名。单进程运行，重启自动恢复最新发布版本。管理身份和数据库路径仍在部署侧维护。精简后的版本 0 为空目录，恢复旧业务配置请选已发布版本。
- **供应商**　可新增、编辑、停用和删除，删除前先清除关联路由与目录。控制台新增或变更的地址限公网 HTTPS，内网服务通过 YAML 配置。只有供应商名和地址均匹配部署配置时才能沿用部署凭据及自定义头。`POST /admin/config/discover` 使用草稿请求上游 `GET /v1/models`，可勾选批量导入。测试只验证目录接口，不发起生成请求。
- **凭据**　使用控制台托管密钥前，为每个部署生成一次 Fernet 主密钥（Python 的 `cryptography.fernet.Fernet.generate_key().decode()`），通过环境变量 `GATEWAY_MASTER_KEY` 注入并重启。将主密钥与数据库分开安全备份，不要在重启时重新生成。供应商密钥加密后单独入库，历史版本仅保存引用。丢失主密钥会导致引用这些凭据的版本无法恢复。
- **模型和路由**　模型目录支持手工维护接口、启停、能力及独立价格。同名模型优先使用供应商下的价格，缺省时沿用全局价。路由可拖动排序、配置权重、指定默认别名。Chat 和 Responses 请求省略 `model` 时仍按默认别名检查应用授权与接口兼容性。
- **兼容性**　未限定能力时保持旧行为。显式声明后按流式、工具、视觉、结构化输出、Temperature 和 Top P 筛选候选。最大输出参数不得超过模型输出上限，未设上限时参考上下文窗口。未计算完整输入 Token 数。所有候选均不兼容时返回 422。
- **校验和发布**　`POST /admin/config/validate` 检查配置、引用、应用授权和环境约束，不验证上游密钥有效性。`PUT /admin/config/runtime` 提交 `version`、`note`、`config` 及可选的 `secrets`。并发冲突返回 409，需重新加载合并。可用 `GET /admin/config/versions/{version}` 载入历史草稿，确认后重新发布以回滚。
- **迁移配置**　`GET /admin/config/export` 导出当前发布配置（JSON，`gateway-config-1`），不含密钥。`POST /admin/config/import` 只加载草稿，托管凭据须重新填写，校验后再发布。
- 这两组功能使用真实后端。纯前端 mock 模式未模拟管理写入。运行 `cd console && npm test` 时，若仓库已有 `.venv`，管理联调用例会自动启动独立网关、临时数据库和模拟上游。

### 模型测试与快捷操作

- 在「模型列表」单测或勾选后批量测试。管理员确认后，前端逐个调用 `POST /admin/config/test-model`，传入当前版本、供应商和模型 ID。仅允许已发布且启用的模型。每个模型仅发送一次固定的非流式请求，双接口优先 Chat，仅支持 Responses 时使用 Responses。测试要求返回非空文本，输出上限最多 32 Token。推理模型可能耗尽额度而没有文本，需在调试页复核。
- 测试可能产生真实费用，按管理员指纹写入调用日志，点击耗时查看详情。不重试、不切换供应商，不影响熔断状态。停止批量测试会取消后续请求，已发出的请求仍可能计费。
- 「调试」打开新会话并锁定具体 Chat 目标，沿用业务密钥及其授权。「编辑」定位到对应供应商并将所选模型置顶。启停、设为默认和批量定价均需确认并发布新版本。停用后保留路由，默认别名必须有可用目标。设为默认优先复用独立别名，没有时可新建同名独立路由。
- 勾选「仅看未定价」可筛选既无独立价格又无全局价格的模型。批量定价会覆盖所选模型的独立价格，缓存输入留空时沿用输入价格。未定价按零费用入账，补价不回算历史费用。
- 「模型路由」从最近 100 条网关记录中展示每个别名的最近成功命中与最近一次故障切换，展开可查看尝试顺序、耗时与失败原因，完整记录见调用日志。
- 「动态配置」可将通过校验的草稿保存至当前标签页，刷新后手动恢复。新密钥不写入草稿，恢复后需重新填写。已发布版本发生变化时禁止直接恢复旧草稿。动态配置发布成功或退出登录时清除草稿。

### 控制台相关边界

- 会话存于网关进程内存：重启即全员登出（重新登录即可）；多副本部署需迁
  Redis（与限流/熔断同边界）
- 趋势图和桑基图通过 `GET /admin/usage/analytics` 统计所选窗口内的全部账本记录。
  `since` 含起点，`until` 不含终点，`bucket_hours` 为 1 至 24 的整数，最多返回 744 个桶。
  总耗时和流式首包耗时（TTFT）按最近秩计算 P50、P95、P99。流式生成速度按有输出用量且首包后耗时为正的成功请求估算，用输出 Token 总数除以首包后总秒数。
- 供应商成功率、超时率和转移率按尝试次数计算。下一次尝试换供应商计一次转移，同供应商重试不计转移。
  请求切换比例按发生过转移的请求数除以有轨迹的请求数计算。旧记录缺少尝试轨迹时仅参与请求总量、流向和已有耗时等统计。
- 在线调试按标签页保存草稿、参数、会话和报文，退出登录或检测到会话失效时清除。每次发送最多附带此前 9 轮成功对话。浏览器存储不可用或超出限额时页面会提示。
- 桑基图按调用方指纹、模型别名和最终供应商展示。应用管理按关联密钥指纹汇总月用量，保留轮换和撤销前的记录。
- 在线调试与模型对比的业务密钥仅存浏览器 sessionStorage（标签页会话）；
  管理员会话可查看模型目录、管理 Prompt 和读取流式检查点，无法替代调用 Chat 或 Responses 所需的业务密钥。
- 归档模板不可逆：列表消失、按 ID 可查、建版本与激活被拒、请求引用按
  不存在处理（错误信息含归档提示）；恢复手段是新建同内容模板
- 镜像内前后端同源构建（同一构建上下文），无独立前端版本号
- SPA 回退仅限 /console 前缀的非文件路径，不影响任何 API
