# Research: 网关可观测性与用量分析

**Phase 0 输出** | 2026-12-20 | 依赖 spec.md 全部 23 条 FR

本文件记录 7 个关键技术决策。每个决策含：结论、理由、被否决的备选方案。
技术上下文中无 NEEDS CLARIFICATION 项——所有未知数已在下方逐一解决。

---

## R-1 指标端点实现：手写 Prometheus 文本格式，不引入 prometheus-client

**Decision**: 自实现一个约 150 行的进程内指标注册表（`app/core/metrics.py`），输出手写 Prometheus 文本 exposition 格式（`# TYPE` / `# HELP` / `name{label="v"} value`），不新增 `prometheus-client` 依赖。

**Rationale**:
- 需要的指标类型只有三种：Counter（单调递增计数）、Gauge（当前值）、Histogram 的简化版；文本格式极简（每行一个样本），手写零学习成本
- prometheus-client 自带线程锁、多进程模式、WSGI/ASGI 集成、Go 运行时指标等大量本场景用不到的能力，为一个文本端点引入完整依赖违反宪法 VII
- 宪法规定技术栈固定（宪法「技术栈与安全约束」节），新增依赖需要在评审中说明必要性——这里说明不充分
- 指标数据全部产生于网关进程内的已知代码点（GatewayService 的重试/fallback/TTFT、ModelRouter 的熔断），不需要通用插桩框架

**Alternatives considered**:
- `prometheus-client` 官方库：功能全但重；其默认会暴露 Python 进程指标（GC、线程数），对本网关是噪音；其 Histogram 强制累积桶不适合我们按别名维度打标签的轻量需求
- OpenTelemetry SDK + Prometheus exporter：为后续 Trace 留口子，但宪法明确 Trace 属后续演进，YAGNI；且引入依赖链（opentelemetry-api/ sdk/ exporter）远超当前需要

**边界登记**: 手写格式支持 Prometheus 文本协议的子集（counter/gauge/带标签样本/浮点值），不支持 exemplars、native histograms、OpenMetrics 元数据。README「当前边界」登记。

---

## R-2 延迟与 TTFT 的"直方图"：固定桶 + 标签维度，不做全量分位数

**Decision**: 延迟与 TTFT 用**固定边界桶**的简化直方图实现：每个指标预定义桶边界（延迟：10/50/100/250/500/1000/2500/5000/10000ms；TTFT：10/25/50/100/250/500/1000/2500/5000ms），每个桶是一个带标签的 Counter，另加 `_sum`（总延迟）和 `_count`（总数）两个配套 Counter。Grafana 用 `histogram_quantile()` 按桶插值计算 p95/p99。

**Rationale**:
- Prometheus 生态的标准做法就是桶式直方图——抓取方（Prometheus）本身不存原始样本，服务端只能提供桶计数；这与"进程内不存原始样本、内存有界"的需求天然一致
- 内存占用：桶数 × 标签组合数 的计数器，标签组合 = 接口 × 模型别名（延迟）或模型别名（TTFT），基数受配置规模限制（几十到几百个组合），每组合 11 个 int——微不足道
- 延迟桶边界按 LLM 网关的实际量级设计：非流式请求典型 0.5~10s，TTFT 典型 50ms~2s

**Alternatives considered**:
- 存原始样本 + 查询时算精确分位数：内存随请求数无限增长，违反 Edge Case 中的内存有界要求；且 Prometheus 抓取模型不支持拉取原始样本
- prometheus-client 的 Histogram：桶边界可配置但同样输出桶计数，与手写方案无本质差异，只是多一个依赖
- 总结器（Summary）类型：客户端算分位数，但 Prometheus 无法跨实例聚合，且分位数窗口配置僵化

**注意**: 指标侧的"分位数"是桶插值近似（误差取决于桶宽）；**用量聚合端点**（FR-014）的分位数是从 SQLite 拉取范围内数据后进程内精确计算——两者数据源和精度不同，spec 的 SC-003/SC-004 分别约束。

---

## R-3 指标埋点位置：GatewayService 旁路上报 + ModelRouter 状态拉取

**Decision**:
- 计数类指标（请求完成、错误、重试、fallback、上游错误分类、TTFT 计入）在 `GatewayService.call_json` / `stream` 的既有代码点旁路调用 `metrics.observe_*()`（注入 MetricsRegistry 实例，与 UsageRepository 同级注入）
- 熔断 gauge（每供应商 open/close、连续失败数）由 `/metrics` 渲染时**直接从 ModelRouter 现有 `status()` 快照拉取**，不在 router 里加埋点——避免双向依赖和重复状态

**Rationale**:
- GatewayService 已经是所有请求的必经编排点，`event`（UsageEvent）在 finally 中已含全部所需数据——最自然的埋点位置
- ModelRouter.status() 已存在（供 /admin/routes 用），熔断状态本身就在里面，复制一份到指标注册表反而引入两份真值的同步问题
- 指标上报用 try/except 包一层兜底（观测失败不能影响业务），沿用 `_record_usage_safely` 的哲学

**Alternatives considered**:
- 纯中间件埋点（只观测 HTTP 进出）：拿不到重试/fallback/TTFT/上游错误分类这些内部事件，无法满足 FR-002~FR-005
- 从 SQLite 用量账本反推指标：账本写入是 safe 包装可能失败，且每次抓取要查库——把"现在怎么样"建立在"过去发生了什么"的持久层上，耦合且慢

---

## R-4 访问日志：BaseHTTPMiddleware + request.state 传递，与业务日志同体系

**Decision**: 用 Starlette `BaseHTTPMiddleware` 实现（`app/core/access_log.py`）：
- 中间件读请求路径 → 命中噪音路径（/healthz、/readyz、/metrics）直接放行不记日志
- 业务请求：在 `request.state` 上挂开始时间；路由处理时 `GatewayService` 已把 request_id、身份指纹、模型别名放进 `request.state`（现有代码中 request_id 在响应头返回、identity 是依赖返回值——需要在 GatewayService 调用点补写 request.state，改动极小）
- 响应返回后输出一行：`logger.info("access request_id=%s identity=%s model=%s path=%s status=%s duration_ms=%s", ...)`
- 流式请求的特殊性：中间件在 StreamingResponse 的 `send` 包装点记录最终状态；uvicorn 下中间件在流真正结束后才拿到控制权返回

**Rationale**:
- BaseHTTPMiddleware 是 FastAPI/Starlette 官方中间件形态，项目未用过中间件但这是标准扩展点，不引入新抽象层
- 与业务日志共用 `logging.basicConfig` 配置（CLAUDE.md 现有日志格式），运维用同一套日志收集管道
- key=value 风格的单行日志比 JSON 行更贴合现有 `%(asctime)s %(levelname)s %(name)s %(message)s` 格式，且天然满足"一行一请求"

**Alternatives considered**:
- JSON 结构化日志（structlog / python-json-logger）：需要新依赖或自定义 Formatter；现有日志消费方（本地开发看终端）对 JSON 不友好。登记为后续演进
- 在每个路由函数里手动记日志：重复代码多，且容易漏（新路由忘记加）；中间件是天然的全局收口
- uvicorn access log：格式固定拿不到 request_id/模型别名/指纹

**已知边界（登记 README）**: BaseHTTPMiddleware 与流式响应组合下，访问日志在流结束后输出（不是首字节时）；`request.is_disconnected` 的检测粒度不变。

---

## R-5 schema 迁移：单文件线性迁移列表 + schema_version 表

**Decision**: `app/core/migration.py` 定义：
- `MIGRATIONS: list[Migration]`，每个 Migration = `(version: int, description: str, async fn(db))`，version 从 1 开始连续
- 版本 1 = 把现有三张表的 `CREATE TABLE IF NOT EXISTS` + 现有索引 + 新增的聚合索引**原样收编**
- 执行器 `run_migrations(db_path)`: 建 `schema_version(version INTEGER)` 表（单行）→ 读当前版本（无行/无表视为 0）→ 若 > 最新版本则抛错拒绝启动 → 否则按序执行 > 当前版本的迁移，每步单独 commit，最后写入新版本号
- `PromptRepository.initialize` / `UsageRepository.initialize` 改为薄壳调用 `run_migrations`（保持对外接口不变，测试注入点不破坏）

**Rationale**:
- 存量库识别：现网库由 `CREATE TABLE IF NOT EXISTS` 建出，无版本记录 → 视为版本 0，版本 1 迁移是幂等的 IF NOT EXISTS，对存量库无副作用、对新库直接建表——spec Edge Case 的要求正好被这个设计满足
- 每步单独 commit + 失败即中止：满足 FR-022 的 fail-fast；SQLite 单文件特性让"半迁移"状态可被下一步启动重试（已 commit 的步骤版本号已推进，未执行的重跑）
- Alembic 级工具链（版本文件、自动 diff、downgrade）远超一个 4 表 SQLite 库的需要，宪法 VII 明确禁止提前构建

**Alternatives considered**:
- Alembic / yoyo-migrations：新依赖 + 模板目录结构 + 命令行工作流，对 SQLite 单库是重炮打蚊子
- 每次启动全量 IF NOT EXISTS + 启动时 ALTER TABLE 试错：无法表达"列改名/删列"这类迁移，且试错式 ALTER 在出错时难以区分"已存在"和"真的失败"
- PRAGMA user_version（SQLite 内置）：比独立表更轻，但一次只能存一个整数、无描述无时间戳，排查时不友好；且独立表可以将来加 executed_at 列而 user_version 不能

---

## R-6 指标端点鉴权与暴露：默认无鉴权（development）+ 配置开关 + production 强制

**Decision**: 新配置段 `metrics:`：
```yaml
metrics:
  enabled: true            # 是否暴露 /metrics
  auth_required: false     # 是否要求 admin key
```
- `GatewayConfig.validate_routes` 的 production 校验追加：`environment=production` 时 `metrics.auth_required` MUST 为 true（否则拒绝启动）——与现有 production 三条底线并列成为第四条
- 无鉴权时依赖反向代理/网络层控制可达性（内网部署的常规做法），README 明示该假设

**Rationale**:
- Prometheus 抓取器带 Bearer key 需要额外配置，内网单机部署下常直接裸暴露——保留无鉴权模式降低接入门槛
- 但指标含模型别名、供应商名、调用量等业务敏感信息，生产环境必须锁——用 fail-fast 校验而不是文档口头约束，符合宪法 III 的精神
- spec FR-007 要求"默认配置与 README 登记的暴露方式一致"：默认 enabled=true + auth_required=false，README 同步登记

**Alternatives considered**:
- 永远要求 admin key：开发/演示环境抓取也要配 key，摩擦大
- 单独的 metrics key 体系：三套 key（业务/管理/指标）过于复杂，admin key 已够用
- 绑定独立端口（Prometheus 惯用的 :9101）：需要第二个 uvicorn 服务或 SO_REUSEPORT 技巧，复杂度暴涨

---

## R-7 数据保留清理：独立 asyncio 后台任务 + 批量删除 + 周期可配

**Decision**: `app/services/retention.py`：
- 配置段 `retention:`：`usage_retention_days: int = 90 (ge=1)`、`checkpoint_retention_hours: int = 24 (ge=1)`、`cleanup_interval_seconds: float = 3600 (ge=1)`——**不提供"禁用"开关**，要禁用就把保留期调大（理由见下）
- lifespan 中 `asyncio.create_task(RetentionService(...).run())`，关闭时 `task.cancel()` + `await task`（suppress CancelledError）——优雅取消
- 每轮：`DELETE FROM usage_events WHERE created_at < ?`（ISO 8601 UTC 字符串比较 = 时间比较，现有 schema 的设计红利）、`DELETE FROM stream_checkpoints WHERE updated_at < ?`；单条 DELETE 语句让 SQLite 自己按索引批量删，不做逐行游标
- 失败：logger.exception 后继续下一轮周期（不中断任务循环）
- created_at 是 ISO 8601 带时区偏移的字符串（`datetime.now(timezone.utc).isoformat()` 产出形如 `2026-12-20T12:00:00.123456+00:00`），阈值参数用同格式生成，字典序比较正确

**Rationale**:
- 不做禁用开关：清理是运维卫生而非可选功能；若提供 `enabled: false`，忘记开的用户几个月后数据库膨胀，而"把保留天数设成 100000"效果等价且更显式
- 独立任务而非搭在请求路径上（如"每 N 个请求顺带清理"）：清理时机可预测、与业务解耦、测试可控（周期调小）
- ISO 8601 字符串比较：usage.py 头注释已明确"这种格式按字符串排序就等于按时间排序"，索引 idx_usage_created 直接可用，零 schema 改动
- 删除会影响 SQLite 文件体积的特性（需要 VACUUM 才真正缩小文件）登记 README「当前边界」：删除释放的空间被复用但文件不缩小，属于 SQLite 已知特性，不为此引入 VACUUM（会锁库）

**Alternatives considered**:
- APScheduler 库：新依赖；asyncio 原生 while True + sleep 已足够
- 搭在请求路径上触发：不可预测、测试困难、可能给某个倒霉请求加延迟
- DELETE ... LIMIT 分批删除：SQLite 默认编译不带 LIMIT 支持（需 SQLITE_ENABLE_UPDATE_DELETE_LIMIT 编译选项），Python 标准库 sqlite3/aiosqlite 不保证有；单条 DELETE 在保留期数据量级（千万行以内）可接受，且 aiosqlite 在后台线程执行不阻塞事件循环

---

## 决策汇总速查

| ID | 决策 | 影响的 FR |
|---|---|---|
| R-1 | 手写 Prometheus 文本格式，零新依赖 | FR-001~007 |
| R-2 | 固定桶直方图（延迟/TTFT），标签维度 | FR-001, FR-002 |
| R-3 | GatewayService 旁路埋点 + ModelRouter 状态拉取 | FR-001~005 |
| R-4 | BaseHTTPMiddleware 访问日志 + request.state 传递 | FR-008~010 |
| R-5 | 单文件线性迁移 + schema_version 表，版本 1 收编现状 | FR-020~022 |
| R-6 | metrics 配置段；production 强制 auth_required | FR-007, 宪法 III |
| R-7 | 独立 asyncio 清理任务，保留期不可禁用只可调大 | FR-017~019 |
