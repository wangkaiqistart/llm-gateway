# Implementation Plan: 网关可观测性与用量分析

**Branch**: `001-observability-usage-analytics` | **Date**: 2026-12-20 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/001-observability-usage-analytics/spec.md`

## Summary

为网关补齐四块生产化基建：(1) `/metrics` Prometheus 文本格式指标端点 + 每请求访问日志中间件（进程内聚合，零新依赖）；(2) 用量聚合统计端点（时间范围过滤、三维度分组、p50/p95/p99 分位数）；(3) 数据保留策略与后台定时清理任务；(4) SQLite schema 版本化线性迁移机制。全部在现有单副本边界内实现，不引入 Redis/PostgreSQL/新外部组件。

## Technical Context

**Language/Version**: Python 3.10+（现有项目基线，见 pyproject.toml `requires-python = ">=3.10"`）

**Primary Dependencies**: FastAPI ≥0.115、Pydantic 2、httpx、aiosqlite、PyYAML（全部现有依赖，本特性**不新增任何运行时依赖**——指标端点手写 Prometheus 文本格式输出，不引入 prometheus-client，理由见 research.md R-1）

**Storage**: SQLite（现有 `usage_events` / `stream_checkpoints` / `prompts` 三表，新增 `schema_version` 表；新增组合索引；不引入新存储）

**Testing**: pytest + pytest-asyncio（asyncio_mode=auto）、httpx.MockTransport（上游侧）+ ASGITransport（网关侧）、覆盖率门禁 ≥85%；新增行为全部走真实 HTTP 接口路径的端到端测试（宪法 VI）

**Target Platform**: Linux 服务器 / Docker（现有 Dockerfile + compose 不变）

**Project Type**: web-service（FastAPI 应用）

**Performance Goals**:
- 指标聚合对业务请求的额外开销：微秒级（内存计数器自增），无锁竞争热点
- 指标端点渲染：10 万级累计计数时 < 50ms
- 聚合查询（10 万行）：秒级返回（SC-004）
- 访问日志：每请求一行、非阻塞输出到标准日志流

**Constraints**:
- 宪法原则 V：日志/数据库禁止明文 API Key，只允许指纹
- 宪法原则 VII：不引入超出单副本边界的复杂度（无 Redis、无预聚合表、无 Alembic）
- 指标内存占用有界：标签组合数受「接口数 × 模型别名数 × 供应商数」限制，不随请求数增长
- 清理任务失败不影响业务（safe 包装，沿用 `_record_usage_safely` 模式）

**Scale/Scope**:
- 新增 1 个模块 `app/core/metrics.py`（指标注册表）
- 新增 1 个模块 `app/core/migration.py`(schema 迁移)
- 新增 1 个模块 `app/services/retention.py`（清理任务）
- 新增 1 个中间件 `app/core/access_log.py`（访问日志）
- 扩展 `app/services/usage.py`（聚合查询 + 索引）、`app/api/routes.py`（新端点）、`app/config.py`（新配置段）、`app/main.py`（组装）
- 新增测试文件 1~2 个，预计 15+ 个新测试用例

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| 宪法原则 | 检查项 | 结论 |
|---|---|---|
| I. OpenAI 兼容优先 | 新端点（/metrics、/admin/usage/summary）不触碰 /v1/* 兼容面；metrics 属管理面非业务面 | ✅ 通过 |
| II. 透明转发 | 不修改任何转发路径行为；中间件只观测不改写请求/响应体 | ✅ 通过 |
| III. 配置 fail-fast + 生产底线 | 新配置段（metrics、retention）全部 `extra="forbid"` + Pydantic 校验非法值拒绝启动；`environment: production` 时指标端点强制鉴权（见 R-6） | ✅ 通过 |
| IV. 网关层内建可靠性 | 不改变重试/fallback/熔断行为；指标只是旁路观测 | ✅ 通过 |
| V. 每次调用可观测 | 本特性是该原则的直接落地；指标/日志/聚合数据源全部来自现有 UsageEvent 与请求处理路径；明文 Key 禁令覆盖新日志 | ✅ 通过（本特性即履约） |
| VI. 零真实网络测试 | 指标值通过 mock 上游请求后断言；清理任务用短周期配置触发；迁移测试用 tmp_path 老库 | ✅ 通过 |
| VII. 简单性与明确边界 | 手写 Prometheus 文本格式而非引入 prometheus-client（R-1）；线性迁移而非 Alembic（R-5）；进程内聚合而非预聚合表；全部在既有边界内 | ✅ 通过 |
| 安全硬性要求 | 访问日志只记录指纹（复用 key_fingerprint）；YAML 解析已 safe_load；/metrics 与 /admin 同级鉴权体系 | ✅ 通过 |
| 中文注释风格 | 新模块沿用「模块头注释块 + 逐行解释」高密度中文注释 | ✅ 通过 |
| 质量门禁 | 新行为端到端测试；README + CLAUDE.md + 「当前边界」同步更新（FR-023） | ✅ 通过 |

**门禁结论**：无违反项，无需 Complexity Tracking 表。设计后复核见文末。

## Project Structure

### Documentation (this feature)

```text
specs/001-observability-usage-analytics/
├── plan.md              # 本文件（/speckit-plan 输出）
├── research.md          # Phase 0 输出：技术决策记录（R-1 ~ R-7）
├── data-model.md        # Phase 1 输出：实体与数据结构
├── quickstart.md        # Phase 1 输出：端到端验证指南
├── contracts/           # Phase 1 输出：接口契约
│   ├── metrics-api.md   # /metrics 指标契约
│   └── usage-api.md     # 用量聚合端点契约
└── tasks.md             # Phase 2 输出（/speckit-tasks 生成，本命令不创建）
```

### Source Code (repository root)

```text
app/
├── api/
│   └── routes.py              # [扩展] 新增 GET /metrics、GET /admin/usage/summary；
│                              #        GET /admin/usage 增加 since/until 参数
├── core/
│   ├── access_log.py          # [新增] 访问日志中间件（BaseHTTPMiddleware，
│   │                          #         观测请求/响应元数据，不改写内容）
│   ├── metrics.py             # [新增] 进程内指标注册表：计数器 + 简化直方图 +
│   │                          #         熔断/供应商状态 gauge；render_prometheus()
│   ├── migration.py           # [新增] schema_version 表 + 线性迁移执行器
│   ├── rate_limit.py          # [不动]
│   └── security.py            # [不动]（/metrics 复用 authenticate_admin）
├── services/
│   ├── gateway.py             # [扩展] 在请求处理的关键点旁路上报指标
│   │                          # （请求完成、TTFT、重试、fallback、上游错误分类）
│   ├── retention.py           # [新增] 后台清理任务（asyncio.Task，周期删除过期行）
│   ├── router.py              # [不动] 熔断 gauge 由 metrics 渲染时从现有 status() 拉取（R-3）
│   ├── usage.py               # [扩展] summary() 聚合查询；新增组合索引；
│   │                          #         initialize() 改走 migration.py
│   └── prompts.py             # [扩展] initialize() 改走 migration.py
├── config.py                  # [扩展] 新增 metrics / retention 配置段
└── main.py                    # [扩展] lifespan 组装：迁移先行、清理任务启停、
                               #         中间件注册（排除噪音路径）
tests/
├── conftest.py                # [不动]（make_config 通过 overrides 注入新配置段）
├── test_observability.py      # [新增] 指标端点 + 访问日志 + 聚合 + 保留清理测试
└── test_migration.py          # [新增] schema 迁移测试（全新库 / 存量库 / 高版本库）
```

**Structure Decision**: 沿用现有单项目 `app/` 布局。新能力按现有分层归位：横切观测能力（指标、访问日志、迁移）放 `app/core/`，有状态后台任务（清理）放 `app/services/`，HTTP 面向使用者的入口仍集中在 `app/api/routes.py`。不新建顶层目录、不拆子包——与宪法 VII 的简单性要求一致。

## Complexity Tracking

> 无宪法违反项需要辩护，本表留空。

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|-------------------------------------|
| — | — | — |

---

## Constitution Check（Phase 1 设计后复核）

| 原则 | 复核点 | 结论 |
|---|---|---|
| I | contracts/ 中所有新端点均不在 /v1/* 业务面；错误响应沿用 OpenAI 风格错误体 | ✅ |
| II | access_log 中间件只读取 request.state / 响应头与状态码，不触碰请求体、响应体与转发路径 | ✅ |
| III | MetricsConfig/RetentionConfig 均 `extra="forbid"`；production 强制 metrics.auth_required=true（R-6）；retention_days=0（禁用清理）与负值在 ge 约束下拒绝 | ✅ |
| V | 指标标签仅含别名/供应商/接口/错误分类等非敏感维度；访问日志字段集固定为 6 项且含指纹不含 Key；聚合端点响应只含既有账本字段派生值 | ✅ |
| VII | 无新运行时依赖（R-1 手写文本格式）；直方图用简化桶方案（R-2）；迁移为单文件线性脚本（R-5）；清理任务复用 aiosqlite 每次开连的既有模式 | ✅ |
| 测试边界 | quickstart.md 的全部验证场景均可由零网络测试覆盖，SC-007 登记在成功标准中 | ✅ |

**最终门禁结论**：通过，可进入 `/speckit-tasks`。
