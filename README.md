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

生产环境必须显式配置 `GATEWAY_API_KEY` 和独立的 `GATEWAY_ADMIN_API_KEY`，不应依赖匿名开发模式。多副本部署时，限流和熔断状态应迁移到 Redis，业务账本应迁移到 PostgreSQL 或独立用量服务。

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

本项目第一阶段以“行为复刻和本地可运行”为目标，后续再处理生产化增强，包括：

- Redis 分布式限流和熔断
- PostgreSQL 用量账本
- 管理员独立权限
- 指标、日志和 Trace
- 上游供应商健康检查
- 流式 checkpoint 的加密、过期和租户隔离
- 更严格的配置字段校验

