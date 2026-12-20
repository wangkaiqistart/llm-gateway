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

```bash
cp gateway.example.yaml gateway.yaml
cp .env.example .env

uv sync --extra dev
set -a
source .env
set +a

GATEWAY_CONFIG=gateway.yaml \
  uv run uvicorn app.main:app --reload --port 8000
```

启动后可以访问：

- OpenAPI 文档：<http://localhost:8000/docs>
- 存活检查：<http://localhost:8000/healthz>
- 就绪检查：<http://localhost:8000/readyz>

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
service_name: unified-llm-gateway
environment: production
api_keys:
  - ${GATEWAY_API_KEY}
admin_api_keys:
  - ${GATEWAY_ADMIN_API_KEY}
database_url: data/gateway.db

providers:
  openai:
    base_url: https://api.openai.com
    api_key: ${OPENAI_API_KEY}
  backup:
    base_url: https://backup.example.com
    api_key: ${BACKUP_API_KEY}

models:
  smart:
    strategy: priority
    routes:
      - provider: openai
        model: gpt-4o
        api: both
      - provider: backup
        model: backup-chat
        api: chat
```

生产环境必须显式配置 `GATEWAY_API_KEY` 和独立的 `GATEWAY_ADMIN_API_KEY`，不应依赖匿名开发模式。`environment: production` 时指标端点必须开启鉴权（`metrics.auth_required: true`），这是启动校验的第四条底线。多副本部署时，限流和熔断状态应迁移到 Redis，业务账本应迁移到 PostgreSQL 或独立用量服务。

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
- 模型路由（链式卡片 + 熔断徽标，只读）
- Prompt 模板（全功能：新建 / 版本历史 / 激活回滚 / 归档 / 渲染预览）
- 在线调试（SSE 流式对话；业务密钥仅存浏览器会话内存）
- 模型对比（三目标并行）
- 供应商 / 模型列表 / 系统设置（`/admin/config` 脱敏只读）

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

### 控制台相关边界

- 会话存于网关进程内存：重启即全员登出（重新登录即可）；多副本部署需迁
  Redis（与限流/熔断同边界）
- 趋势图与桑基图流量带基于最近 1000 条原始记录的客户端采样分桶/归组，
  为近似值（聚合端点无时间桶维度，待真实需求出现再扩展）
- 桑基图维度为「调用方指纹 → 模型别名 → 供应商」；「应用」实体依赖尚不
  存在的应用管理 API
- 在线调试与模型对比的业务密钥仅存浏览器 sessionStorage（标签页会话）；
  管理会话 Cookie 可通过业务端点鉴权（控制台管理 Prompt 的通道），会话指纹入账
- 归档模板不可逆：列表消失、按 ID 可查、建版本与激活被拒、请求引用按
  不存在处理（错误信息含归档提示）；恢复手段是新建同内容模板
- 镜像内前后端同源构建（同一构建上下文），无独立前端版本号
- SPA 回退仅限 /console 前缀的非文件路径，不影响任何 API
