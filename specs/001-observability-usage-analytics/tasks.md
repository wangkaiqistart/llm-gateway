# Tasks: 网关可观测性与用量分析

**Input**: Design documents from `/specs/001-observability-usage-analytics/`

**Prerequisites**: plan.md ✅, spec.md ✅, research.md ✅, data-model.md ✅, contracts/ ✅, quickstart.md ✅

**Tests**: 宪法「开发工作流与质量门禁」明确要求新增网关行为必须有端到端测试，本特性含测试任务（先写失败测试）。

**Organization**: 按 spec.md 的 5 个用户故事（P1×2、P2×1、P3×2）组织。

## Format: `[ID] [P?] [Story] Description`

- **[P]**: 可并行（不同文件、无未完成依赖）
- **[Story]**: 所属用户故事（US1~US5）
- 所有路径相对仓库根目录；`app/` 与 `tests/` 单项目布局

---

## Phase 1: Setup（共享基础设施）

**Purpose**: 新配置段 + 指标注册表骨架，全特性的地基

- [x] T001 在 app/config.py 新增 `MetricsConfig`（`enabled: bool = True`、`auth_required: bool = False`，`extra="forbid"`）与 `RetentionConfig`（`usage_retention_days: int = Field(default=90, ge=1)`、`checkpoint_retention_hours: int = Field(default=24, ge=1)`、`cleanup_interval_seconds: float = Field(default=3600, ge=1)`，`extra="forbid"`），挂到 `GatewayConfig.metrics` / `.retention`（default_factory）。字段约束引用 data-model.md §2.5 MetricsConfig / §2.4 RetentionPolicy（代码类名 RetentionConfig 即该实体）
- [x] T002 在 app/config.py 的 `GatewayConfig.validate_routes` 追加生产校验：`environment=production 且 metrics.enabled 且非 metrics.auth_required` → 抛 ValueError 拒绝启动（research.md R-6）
- [x] T003 [P] 在 gateway.example.yaml 追加 `metrics:` 与 `retention:` 两个配置段（含中文注释说明各字段语义、默认值与生产环境要求，风格对齐现有段落注释）

**Checkpoint**: 配置可用且 fail-fast；`uv run pytest -q` 既有测试全绿（默认值不改变现状）。

---

## Phase 2: Foundational（阻塞性前置）

**Purpose**: 指标注册表与埋点注入点——US1/US2/US3 的公共依赖

**⚠️ CRITICAL**: 本阶段完成前不得开始用户故事实现

- [x] T004 新建 app/core/metrics.py：实现 `MetricsRegistry` 进程内指标注册表——Counter / Gauge / 简化直方图三类原语的存储（`dict[(name, 标签元组)] -> 数值`）、`inc_counter(name, **labels)`、`observe_histogram(name, value, **labels)`、桶边界常量（延迟 [10,50,100,250,500,1000,2500,5000,10000]ms、TTFT [10,25,50,100,250,500,1000,2500,5000]ms，data-model.md §2.1）、标签值转义（`\` `"` 换行）。模块头按仓库风格写高密度中文注释块（模块在架构中的位置 + 设计决策引用 research.md R-1/R-2）
- [x] T005 在 app/core/metrics.py 实现 `render_prometheus(registry, router_status) -> str`：输出 Prometheus 文本格式（`# HELP` / `# TYPE` / 样本行），直方图展开为 `_bucket{le=...}` + `_sum` + `_count`，熔断 gauge（`gateway_circuit_open` / `gateway_circuit_failures`）从传入的 `router_status`（即 `ModelRouter.status()` 返回的 `{provider: {failures, open}}`）拉取生成。指标名与标签严格对照 contracts/metrics-api.md 指标清单（13 项）
- [x] T006 在 app/main.py 的 lifespan 中创建 `MetricsRegistry` 并挂到 `app.state.metrics`；`GatewayService` 构造函数追加 `metrics: MetricsRegistry | None = None` 可选参数（保持既有调用兼容），在 call_json / stream 的关键点旁路上报：请求结束（endpoint/model/status + 延迟计入直方图；endpoint 标签取值枚举 {chat, responses} 短名形态，data-model.md §2.1）、错误（error_type）、重试（provider/model）、**fallback：每次路由切换 +1**（与 UsageEvent.fallbacks 候选下标口径独立，contracts/metrics-api.md 行为契约第 6 条）、上游错误分类（provider/retryable，从 `UpstreamError.retryable` 取）、结构化修复（model）、流式 TTFT（首字节时计入，model 维度）。上报调用用 try/except 兜底，观测失败只记日志不影响业务（research.md R-3；埋点位置对照 app/services/gateway.py 现有 event 字段更新点）

**Checkpoint**: `app.state.metrics` 可用；`uv run pytest -q` 全绿（埋点静默生效，无行为变化）。

---

## Phase 3: User Story 1 - Prometheus 指标端点（Priority: P1）🎯 MVP

**Goal**: 运维可从 `/metrics` 抓取全部 13 项指标（FR-001~007）

**Independent Test**: 发起若干已知请求（成功/失败/流式/触发重试）后 GET /metrics，逐指标断言名称、标签、数值（quickstart.md 场景 1）

### Tests for User Story 1（先写、确认失败）

- [x] T007 [P] [US1] 在 tests/test_observability.py 写指标端点测试（沿用 conftest 的 gateway_client + MockTransport）：(a) 成功+失败+流式请求后 /metrics 文本包含 gateway_requests_total 各状态计数且数值正确；(b) 流式请求后 gateway_ttft_ms_count ≥ 1；(c) 模拟上游 429 重试后 gateway_retries_total / gateway_upstream_errors_total{retryable="true"} 计数正确；(d) 熔断打开后 gateway_circuit_open{provider}=1；(e) metrics.auth_required=true 时无 admin key 返回 401；(f) metrics.enabled=false 时 404。对照 contracts/metrics-api.md 行为契约
- [x] T008 [P] [US1] 在 tests/test_observability.py 写配置校验测试：environment=production + metrics.enabled + auth_required=false 的 GatewayConfig 校验抛 ValidationError（对照 T002）

### Implementation for User Story 1

- [x] T009 [US1] 在 app/api/routes.py 新增 `GET /metrics`：`metrics.enabled=false` 时不注册（实现方式：路由注册放在 main.py 组装时按配置条件挂载，或在路由内返回 404——选前者，组装逻辑清晰）；auth_required=true 时挂 `AdminIdentity` 依赖、否则无鉴权；响应 `PlainTextResponse(media_type="text/plain; version=0.0.4; charset=utf-8")`，内容 `render_prometheus(request.app.state.metrics, request.app.state.model_router.status())`
- [x] T010 [US1] 运行 US1 测试至全绿；`uv run pytest -q` 全量回归（覆盖率门禁 ≥85% 保持）

**Checkpoint**: US1 独立可验收——quickstart.md 场景 1 人工复现通过。

---

## Phase 4: User Story 2 - 访问日志中间件（Priority: P1）

**Goal**: 每业务请求一行结构化日志，噪音路径排除，零明文 Key（FR-008~010）

**Independent Test**: 发起成功/失败/鉴权失败/healthz 请求后检查日志行字段、排除项、密钥零命中（quickstart.md 场景 2）

### Tests for User Story 2（先写、确认失败）

- [x] T011 [P] [US2] 在 tests/test_observability.py 写访问日志测试（用 caplog 捕获 logging）：(a) 业务请求产生一行含 request_id/identity(指纹)/model/path/status/duration_ms 的 access 日志；(b) /healthz、/readyz、/metrics 访问零日志；(c) 日志全文以明文 test-key 检索零命中、以 sha256 指纹检索命中；(d) 流式请求断开后日志仍记录最终状态（对照 spec US2 验收场景 4）

### Implementation for User Story 2

- [x] T012 [US2] 新建 app/core/access_log.py：`AccessLogMiddleware(BaseHTTPMiddleware)`——噪音路径集合 {/healthz, /readyz, /metrics} 直接放行；业务请求挂开始时间到 request.state；响应后从 request.state 读 request_id/identity/model（缺失时填 "-"），`logger.info("access request_id=%s identity=%s model=%s path=%s status=%s duration_ms=%s", ...)` 输出单行。模块头中文注释块（research.md R-4）
- [x] T013 [US2] 在 app/api/routes.py 的 chat_completions / responses 路由函数开头把 identity、payload.model 写入 `request.state`（routes 层薄写入，不改 GatewayService 签名）；request_id 由 GatewayService 在 call_json / stream 内部回写 `client_request.state.request_id`（stream 分支已有 client_request；call_json 分支在生成 request_id 后同步回写——需给 call_json 追加可选的 request 参数或在 routes 层先预生成——采用前者：`call_json(..., client_request=None)` 可选参数，默认 None 保持既有调用兼容）；在 app/main.py 的 create_app 中 `app.add_middleware(AccessLogMiddleware)`
- [x] T014 [US2] 运行 US2 测试至全绿；全量回归

**Checkpoint**: US1+US2 均独立可验收；可观测性基座完成。

---

## Phase 5: User Story 3 - 用量聚合统计端点（Priority: P2）

**Goal**: `/admin/usage/summary` 三维分组聚合 + since/until 过滤 + 分位数（FR-011~016）

**Independent Test**: 灌入已知记录后聚合，各汇总值与分位数对照手工计算（quickstart.md 场景 3）

### Tests for User Story 3（先写、确认失败）

- [x] T015 [P] [US3] 在 tests/test_observability.py 写聚合端点测试：(a) 灌入跨模型的已知记录（含 success/error/cancelled、含/不含 first_token_ms）后按 group_by=model 查询，断言 requests/success/error/cancelled/error_rate/tokens/cost_usd/latency 分位数/ttft 分位数全部与手工计算一致（分位数按最近秩法，data-model.md §2.3 计算规则）；(b) since/until 过滤——范围外行不参与；(c) group_by=model 与 group_by=caller 的 Σ requests 相等；(d) group_by=provider 时 provider 为 NULL 的行计入 unattributed_requests；(e) 空范围返回 groups=[]；(f) 非 admin key → 401；(g) group_by 非法值 / since>until / 时间格式非法 → 422 OpenAI 风格错误体。对照 contracts/usage-api.md
- [x] T016 [P] [US3] 在 tests/test_observability.py 写 recent() 时间过滤测试：/admin/usage?since=...&until=... 只返回范围内行

### Implementation for User Story 3

- [x] T017 [US3] 在 app/services/usage.py 实现 `summary(group_by, since, until) -> dict`：分组列映射（model→requested_model / provider→provider / caller→api_key_hash）、SQL `GROUP BY + COUNT/SUM` 聚合、分位数进程内最近秩法计算（`sorted[ceil(k/100×n)-1]`）、provider 为 NULL 行丢弃并返回 unattributed_requests、响应形状对照 data-model.md §2.3（since/until 回显、groups 按 key 字典序）。时间参数解析与归一化为 UTC 的辅助函数（非法格式抛 GatewayError 422 code=invalid_time_range）
- [x] T018 [US3] 扩展 app/services/usage.py 的 `recent(limit)` → `recent(limit, since=None, until=None)`：WHERE 子句拼接（左闭右开）
- [x] T019 [US3] 在 app/api/routes.py 新增 `GET /admin/usage/summary`（AdminIdentity 鉴权，Query 参数 group_by 必填枚举 + since/until 可选）；扩展既有 `GET /admin/usage` 路由签名透传 since/until。注：FR-016 的组合索引由 T028（US5）交付——本任务先以无新索引形态运行，正确性不受影响，仅大表性能依赖既有 idx_usage_created
- [x] T020 [US3] 运行 US3 测试至全绿；全量回归。附加性能冒烟（对应 SC-004）：向 tmp 库批量灌入 10 万行已知用量记录后调用 `/admin/usage/summary`，断言耗时 < 10s（用 `time.perf_counter` 计时；标记 `@pytest.mark.slow`，CI 可选跳过但本地交付前必跑）

**Checkpoint**: 控制台数据端点齐备（TODO 第 5 项解锁）。

---

## Phase 6: User Story 4 - 数据保留与清理（Priority: P3）

**Goal**: 后台周期清理过期 usage_events / stream_checkpoints（FR-017~019）

**Independent Test**: 灌入新旧时间戳记录 + 短周期配置，一个周期后过期行消失、保留行完好（quickstart.md 场景 4）

### Tests for User Story 4（先写、确认失败）

- [x] T021 [P] [US4] 在 tests/test_observability.py 写清理测试（make_config 注入 retention={"usage_retention_days": 1, "checkpoint_retention_hours": 1, "cleanup_interval_seconds": 0.1}）：(a) created_at 为 3 天前的 usage 行与 updated_at 为 2 小时前的 checkpoint 行被删；(b) 保留期内行完好；(c) 清理期间业务请求正常（并发发起 chat 请求无异常）；(d) lifespan 退出后无悬挂任务告警（asyncio 任务取消干净）
- [x] T022 [P] [US4] 在 tests/test_observability.py 写配置校验测试：retention_days=0 / checkpoint_retention_hours=0 / interval=0 均抛 ValidationError（FR-017 fail-fast）

### Implementation for User Story 4

- [x] T023 [US4] 新建 app/services/retention.py：`RetentionService`——`run()` 为 `while True: await 清理; await asyncio.sleep(interval)` 循环；每轮两条 DELETE（usage_events 按 created_at、stream_checkpoints 按 updated_at，阈值用 `datetime.now(timezone.utc) - timedelta(...)` 的 isoformat 生成，与存储格式同构可字符串比较）；单轮失败 logger.exception 后继续下轮（research.md R-7）。模块头中文注释块
- [x] T024 [US4] 在 app/main.py 的 lifespan 中 `asyncio.create_task` 启动 RetentionService，保存 task 引用；关闭分支 `task.cancel()` + `await asyncio.gather(task, return_exceptions=True)` 优雅取消
- [x] T025 [US4] 运行 US4 测试至全绿；全量回归

**Checkpoint**: 长期运行数据库体积受控。

---

## Phase 7: User Story 5 - SQLite schema 迁移机制（Priority: P3）

**Goal**: schema_version 表 + 线性迁移执行器，老库无损升级（FR-020~022）

**Independent Test**: 全新库 / 模拟存量库 / 高版本库三种路径启动验证（quickstart.md 场景 5）

### Tests for User Story 5（先写、确认失败）

- [x] T026 [P] [US5] 新建 tests/test_migration.py：(a) 全新 tmp_path 库 run_migrations 后三表存在、schema_version 记录最新版本、新增索引（idx_usage_provider_created / idx_usage_caller_created）存在；(b) 模拟存量库——手工按旧 DDL 建表插入数据（无 schema_version 表）→ run_migrations → 数据 100% 保留可查、版本推进到最新；(c) 手工写入 version=999 → run_migrations 抛错（版本过高拒绝）；(d) 迁移函数抛异常 → 版本号不推进（或仅推进到已成功步骤），错误向上传播
- [x] T027 [P] [US5] 写仓储兼容测试：既有 test_gateway.py 全量在迁移机制上线后保持绿（间接验证 initialize 薄壳化无破坏）

### Implementation for User Story 5

- [x] T028 [US5] 新建 app/core/migration.py：`MIGRATIONS: list[Migration]`（version 从 1 连续；版本 1 = 收编现有三表 CREATE TABLE IF NOT EXISTS + 既有三索引 + 新增两聚合索引，DDL 从 usage.py / prompts.py 现有 initialize 平移）；`run_migrations(database_path)`：建 schema_version 表（列约束对照 data-model.md §1.1：version INTEGER 单行 + applied_at TEXT NOT NULL）→ 读当前版本（无表/无行=0）→ 高于最新抛 RuntimeError → 按序执行，每步单独 commit 并更新版本行。模块头中文注释块（research.md R-5：存量库识别、幂等收编、断点续迁）
- [x] T029 [US5] 改造 app/services/usage.py 与 app/services/prompts.py 的 `initialize()` 为薄壳调用 `run_migrations(self.database_path)`（对外签名不变）；app/main.py lifespan 无需改动（仍调各 initialize）
- [x] T030 [US5] 运行 US5 测试 + 全量回归

**Checkpoint**: 后续任何 schema 演进有安全通道。

---

## Phase 8: Polish & Cross-Cutting Concerns

- [x] T031 [P] 更新 README.md：「计划实现的能力」补充指标/聚合/保留说明与 curl 示例（引用 quickstart.md 场景）；「当前边界」移除「指标、日志和 Trace」待办，新增三条边界：指标为 Prometheus 协议子集（无 exemplars/native histograms）、清理删除不缩小 SQLite 文件体积（需 VACUUM，暂不引入）、多副本各实例指标独立（FR-023 / SC-008）
- [x] T032 [P] 更新 CLAUDE.md：常用命令区补充 /metrics 抓取示例；架构区新增 metrics.py / retention.py / migration.py / access_log.py 一句话定位；「其他注意点」补充 production 强制 metrics.auth_required、保留策略默认值
- [x] T033 [P] 更新 TODO.md：勾掉第一梯队第 1~4 项（保留第 2 项中「控制台接入」未完成子项的跟踪）
- [x] T034 全量质量门禁：`uv run ruff check .` + `uv run pyright` + `uv run pytest -q`（覆盖率 ≥85%）三绿；按 quickstart.md 场景 1~5 人工抽验
- [ ] T035 提交：按仓库现有提交风格分逻辑块提交（feat: observability / feat: usage aggregation / feat: retention / feat: schema migration / docs: sync）

---

## Dependencies & Execution Order

### Phase Dependencies

- **Phase 1 (Setup)**: 无依赖，立即开始；T003 可与 T001/T002 并行
- **Phase 2 (Foundational)**: 依赖 Phase 1（T004/T005 依赖 T001 的配置不需要，仅 T006 组装依赖 T001~T005）——阻塞全部用户故事
- **Phase 3~7 (US1~US5)**: 均依赖 Phase 2；故事间彼此独立，可并行或按优先级串行
  - US2 的 T013 会改 app/services/gateway.py（写 request.state）——与 US1 的 T006（同文件埋点）在 Phase 2 已完成，无冲突
  - US3 与 US5 都改 app/services/usage.py，但改不同方法（summary vs initialize），建议串行 T017~T019 → T028~T029 避免 rebase 摩擦
- **Phase 8 (Polish)**: 依赖全部所需故事完成

### User Story Dependencies

- **US1 (P1)**: Foundational 后即可开始，无故事间依赖 → **MVP**
- **US2 (P1)**: Foundational 后即可开始；与 US1 无相互依赖
- **US3 (P2)**: Foundational 后即可开始；不依赖 US1/US2
- **US4 (P3)**: Foundational 后即可开始；不依赖其他故事（清理与迁移无交集：清理删行、迁移改结构）
- **US5 (P3)**: Foundational 后即可开始；与 US3 有同文件先后建议（见上）

### Within Each User Story

- 测试任务先写并确认失败（TDD，宪法测试边界）
- 注册表/服务层 → 路由层 → 回归验证
- 故事完整后再进入下一优先级

### Parallel Opportunities

- T003 ‖ T001/T002；T004 → T005 串行（同文件），但可与 T003 并行
- 同一故事内测试任务 [P] 并行（T007‖T008、T015‖T016、T021‖T022、T026‖T027）
- 故事间并行（多人时）：US1‖US2‖US4 完全无文件冲突；US3 与 US5 建议串行
- Phase 8 的 T031‖T032‖T033 并行

---

## Parallel Example: User Story 1

```bash
# US1 的两个测试文件任务并行启动：
Task: T007 指标端点行为测试 tests/test_observability.py
Task: T008 生产配置强制鉴权测试 tests/test_observability.py（同文件不同用例，串行写入亦可）

# 实现阶段：
Task: T009 /metrics 路由 app/api/routes.py + app/main.py 条件挂载
```

---

## Implementation Strategy

### MVP First（User Story 1 Only）

1. Phase 1 Setup（T001~T003）
2. Phase 2 Foundational（T004~T006）
3. Phase 3 US1（T007~T010）
4. **停下验收**：quickstart.md 场景 1 —— 网关对 Prometheus 不再是黑盒

### Incremental Delivery

1. Setup + Foundational → 基座就绪
2. +US1 → 指标可抓取（MVP，部署演示）
3. +US2 → 排障有日志
4. +US3 → 控制台数据端点解锁（衔接 TODO 第 5 项）
5. +US4 → 存储体积受控
6. +US5 → schema 演进通道
7. Polish → 文档同步 + 三绿提交

### Parallel Team Strategy

- Foundational 完成后：开发者 A → US1+US2（可观测性），B → US4+US5（存储卫生），C → US3（聚合）
- US3/US5 同文件（usage.py）安排给同一人或串行交接

---

## Notes

- [P] = 不同文件且无未完成依赖
- [Story] 标签映射 spec.md 用户故事，可追溯
- 每个故事先写失败测试再实现（宪法门禁：新行为必须有端到端测试，不允许只测内部函数）
- 提交粒度跟随故事 checkpoint；T035 是唯一显式提交任务
- 避免：模糊任务、同文件并行、破坏故事独立性的跨故事依赖
