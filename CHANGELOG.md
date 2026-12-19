# 更新日志（Changelog）

本项目所有显著变更都记录在此文件中。

格式基于 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [语义化版本（SemVer）](https://semver.org/lang/zh-CN/)：
MAJOR 表示不兼容的 API 变更，MINOR 表示向下兼容的功能新增，PATCH 表示向下兼容的缺陷修复。

发布日期采用 ISO 格式（YYYY-MM-DD）。新条目追加到「未发布」章节，
每次发布时把该章节改写为对应版本号并注明日期。

## [未发布（Unreleased）]

### 新增

- 项目治理：`LICENSE`（Apache-2.0）、`CHANGELOG.md`、pre-commit 本地质量挂钩。
- CI 新增 Docker 镜像构建任务（多平台构建，推送 main 时更新 latest 标签）。
- Makefile 全面对齐 uv 工作流（`make install` 改用 `uv sync`，run/test/lint 统一走 `uv run`）。

## [0.1.0] - 2026-12-19

首个可用版本。核心目标：对客户端暴露 OpenAI 兼容 API，网关内部完成供应商路由与可靠性保障。

### 新增

- **OpenAI 兼容接口**
  - `POST /v1/chat/completions`（含 SSE 流式转发）
  - `POST /v1/responses`（含 SSE 流式转发）
  - `GET /v1/models`（按调用方可见的模型别名列表）
- **模型别名路由**
  - `priority`（按序故障转移）与 `weighted_round_robin`（加权轮询）两种策略
  - `别名::供应商::真实模型名` 语法锁定具体路由（跳过 fallback）
  - 按供应商的熔断（连续失败达阈值后跳过，冷却后恢复）
- **可靠性**
  - 路由内重试（仅 retryable 错误，指数退避 + 抖动）
  - 跨路由 fallback；流式请求在首字节后锁定路由
  - 入口令牌桶限流（进程内）
- **结构化输出**
  - 响应 JSON Schema 本地校验，失败自动追加修复提示重试（次数可配）
- **Prompt 模板**
  - 版本化模板（SQLite 存储 + Jinja2 沙箱渲染）
  - 请求私有字段 `gateway_prompt` 引用并自动注入
- **用量与成本记账**
  - 23 列账本：tokens（输入/输出/缓存）、成本、延迟、TTFT、重试/fallback 次数
  - 流式检查点（断线重连恢复上下文）
  - `GET /admin/usage` 原始记录查询、`GET /admin/routes` 路由与熔断状态
- **安全**
  - Bearer / x-api-key 鉴权，Key 只存 SHA-256 前 16 位指纹
  - 管理接口独立 `admin_api_keys`；`environment: production` 启动强校验
- **部署与工程化**
  - Docker + docker compose
  - CI：ruff → pyright → pytest（覆盖率门禁 ≥ 85%）
  - 管理控制台纯前端原型（`docs/console/`，模拟数据）
