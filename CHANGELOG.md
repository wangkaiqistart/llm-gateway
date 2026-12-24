# 更新日志（Changelog）

本项目所有显著变更都记录在此文件中。

格式基于 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [语义化版本（SemVer）](https://semver.org/lang/zh-CN/)：
MAJOR 表示不兼容的 API 变更，MINOR 表示向下兼容的功能新增，PATCH 表示向下兼容的缺陷修复。

发布日期采用 ISO 格式（YYYY-MM-DD）。新条目追加到「未发布」章节，
每次发布时把该章节改写为对应版本号并注明日期。

## [未发布（Unreleased）]

### 新增

- M5 应用管理、模型授权、应用限流和月预算，支持托管业务密钥签发、启停、轮换和撤销。
- M6.1–M6.5 支持供应商管理与连接测试、模型发现和独立定价、默认模型和拖拽路由、配置导入导出与回滚、模型能力校验。SQLite 升级至 v4，控制台托管凭据使用 GATEWAY_MASTER_KEY 加密。
- M6.6–M6.10 模型列表支持单测和批量测试、定向调试、快捷管理及批量定价。路由页新增最近命中与切换记录，动态配置支持保存和恢复标签页草稿。
- M6.11 支持空库初始化和离线凭据迁移。**升级前请按 README 迁移旧密钥**。生成接口仅接受应用托管密钥，所有环境均关闭匿名调用和无密钥管理登录。

- **可观测性基建**（spec `specs/001-observability-usage-analytics/`）：
  - `GET /metrics` Prometheus 文本格式指标端点：13 个指标族（请求计数/错误分类/时延与
    TTFT 直方图/熔断状态/重试与 fallback/上游错误分类/结构化修复），进程内聚合、
    零新依赖；`metrics.auth_required` 可配置，`environment: production` 强制开启鉴权
    （成为启动校验第四条底线）。
  - 访问日志中间件：每个业务请求一行 key=value 日志（request_id/身份指纹/模型别名/
    路径/状态码/耗时），排除健康检查与指标端点，永不记录明文 API Key。
  - `GET /admin/usage/summary` 用量分组聚合：按模型别名/供应商/调用方分组，返回请求数、
    成功/失败/取消、错误率、Token 与成本汇总、时延与 TTFT 的 p50/p95/p99（最近秩法）；
    `GET /admin/usage` 新增 `since`/`until` 时间过滤。
  - 数据保留清理：`retention` 配置段（用量 90 天/检查点 24 小时/每小时一轮），后台
    asyncio 任务自动删除过期数据，进程关闭时优雅取消。
  - Schema 版本化迁移：`schema_version` 表 + 线性迁移执行器（`app/core/migration.py`），
    存量库无损识别为 v0 收编，新增 provider/caller × created_at 聚合索引；两个仓储的
    `initialize()` 薄壳化。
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
