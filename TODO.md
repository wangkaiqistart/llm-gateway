# TODO：待完善事项清单

> 基于 2026-12-20 对仓库的差距分析整理。完成一项就勾掉一项；
> 优先级按梯队排列，同一梯队内可并行。宪法约束见 `.specify/memory/constitution.md`，
> 新能力落地时需同步更新 README「当前边界」章节（宪法原则 VII）。

## 现状基线

第一阶段核心目标已完成并通过 CI 门禁（ruff / pyright / pytest 覆盖率 ≥ 85%）：

- OpenAI 兼容接口（chat / responses / models，含 SSE 流式）
- 模型别名路由（priority / weighted_round_robin / `别名::供应商::模型` 锁定）
- 可靠性（重试+指数退避、fallback、熔断、令牌桶限流）
- 结构化输出校验与自动修复
- Prompt 模板版本管理与注入
- 用量记账（23 列账本、成本计算、TTFT、流式检查点）
- 鉴权（SHA-256 指纹、admin 独立 Key）
- Docker + compose + CI

---

## 第一梯队：补全现有承诺，价值最高

### 1. 可观测性（上生产的前提）

README「当前边界」已明确列出，但尚未实现：

- [ ] `GET /metrics` Prometheus 格式指标端点（挂在 `/admin` 鉴权或独立暴露）
  - 请求总数 / 错误率 / 延迟分布（按接口、按模型别名、按供应商维度）
  - TTFT 分布（流式）
  - 每供应商熔断状态、连续失败计数
  - 重试 / fallback 次数累计
  - 上游错误分类计数（retryable vs non-retryable）
  - 实现提示：进程内聚合（与限流/熔断同级），不引入新存储，注意宪法原则 V
- [ ] 访问日志中间件
  - 每个请求一行结构化日志：request_id、身份指纹、模型别名、接口、状态码、耗时
  - 排除 `/healthz`、`/readyz`、`/metrics` 噪音
  - 日志中禁止出现明文 API Key（宪法原则 V 硬性要求）

### 2. 用量聚合统计 API（控制台接入的硬前提）

当前 `GET /admin/usage` 只有 `recent(limit)` 拉原始行（`app/services/usage.py`）：

- [ ] 时间范围过滤（`since` / `until` 查询参数）
- [ ] 分组聚合端点（如 `GET /admin/usage/summary`）：
  - 按模型别名 / 供应商 / 调用方分组
  - 汇总请求数、成功/失败/取消数、错误率
  - 汇总 tokens（输入/输出/缓存）与成本
  - 延迟与 TTFT 的 p50 / p95 / p99（SQLite 可拉聚合行后进程内计算分位数）
- [ ] 为聚合查询补索引（如 `api_key_hash + created_at` 组合索引），避免全表扫描
- [ ] 端到端测试：写入若干记录后验证聚合数值正确

### 3. 数据保留与清理

`usage_events` / `stream_checkpoints` 只增不删，长期运行 SQLite 无限膨胀：

- [ ] 配置项：`retention_days`（usage_events）与 `checkpoint_retention_hours`（stream_checkpoints）
- [ ] 后台定时清理任务（在 `app/main.py` lifespan 中启动 asyncio 任务，关闭时优雅取消）
- [ ] README「当前边界」同步登记该能力

### 4. SQLite schema 迁移机制

当前只有 `CREATE TABLE IF NOT EXISTS`，将来加列老库直接崩：

- [ ] 新增 `schema_version` 表，记录当前库结构版本
- [ ] 启动时按版本顺序执行迁移脚本（最简单的线性迁移，不引入 Alembic 级复杂度，宪法原则 VII）
- [ ] 将现有两张表（usage_events / stream_checkpoints / prompts）的建表纳入版本 1

---

## 第二梯队：控制台闭环 + Prompt 管理

### 5. 控制台接入真实 API

`docs/console/` 原型目前全是浏览器内模拟数据，接入依赖第 2 项完成：

- [ ] CORS 配置（或把 `docs/console` 构建产物挂成 FastAPI 静态文件）
- [ ] 优先接入：`/admin/usage`（原始 + 聚合）、`/admin/routes`
- [ ] 运行概览 / 趋势图 / 流向图改读真实聚合数据
- [ ] 评估是否需要新增写接口：供应商开关、路由权重（需谨慎：热更新配置 vs 重启生效，先出方案再动手）
- [ ] 控制台 README 的「后续接入」章节同步更新

### 6. Prompt 管理缺口

`app/services/prompts.py` 头注释中自己登记的限制：

- [ ] 激活指定历史版本（`POST /v1/prompts/{id}/activate` 或在 create 之外加独立接口）
- [ ] 删除 / 归档模板（软删除，保留历史用量记录的关联）
- [ ] 对应端到端测试

---

## 第三梯队：功能扩展

### 7. `/v1/embeddings` 转发

Agent 平台标配（RAG、记忆检索），转发逻辑比 chat 简单（无流式、无结构化修复）：

- [ ] 路由配置扩展：`api` 字段增加 `embeddings` 支持
- [ ] 请求模型 `EmbeddingRequest`（继承 FlexibleModel）
- [ ] 用量记账：embedding 的 usage 字段（prompt_tokens）同样进账本
- [ ] 定价表支持按 embedding 计价（输入单价复用 `input_per_million`）

### 8. 上游主动健康检查

当前熔断完全被动（失败才计数）：

- [ ] 可选的周期探测任务（对启用的供应商发轻量请求），刷新健康状态
- [ ] `/admin/routes` 与 `/readyz` 反映真实健康度
- [ ] 默认关闭，配置项开启（避免给上游添无谓流量）

### 9. 预算 / 配额

Agent 失控烧钱是真实风险，账本里数据都有，缺入口检查：

- [ ] 每调用方（按指纹）的日 / 月花费上限配置
- [ ] 超限返回 402 或 429（需定 OpenAI 风格错误码）
- [ ] 与限流一样先做进程内实现，多副本一致性列入边界文档

---

## 第四梯队：工程化收尾

- [x] LICENSE 文件（Apache-2.0，pyproject.toml 同步声明 license 字段）
- [x] CHANGELOG.md（Keep a Changelog 格式，补记 0.1.0 发布）
- [x] Makefile 与 uv 工作流对齐（install/run/test/lint 全部走 uv，新增 check/typecheck/test-one/clean 目标）
- [x] CI 增加 Docker 镜像构建 / 发布（ghcr.io 多平台，PR 只验构建、push main 推送）
- [x] pre-commit 配置（ruff --fix + 文件卫生检查，`uv run pre-commit install` 启用）

---

## 明确不做（宪法原则 VII 约束）

以下事项宪法明确「MUST NOT 提前构建」，保持登记在 README「当前边界」，
待真有多副本 / 生产规模化需求时按宪法修订流程再评估：

- Redis 分布式限流与熔断
- PostgreSQL 用量账本
- 多副本状态一致性
- 熔断半开（half-open）状态
- 流式 checkpoint 的加密与租户隔离
