# Data Model: 网关可观测性与用量分析

**Phase 1 输出** | 2026-12-20 | 依据 spec.md Key Entities + research.md 决策

---

## 1. 持久化层（SQLite）

### 1.1 新增表：schema_version

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| version | INTEGER | 单行表（约定只允许一行） | 当前库结构版本号 |
| applied_at | TEXT | NOT NULL | 该版本应用完成时间（ISO 8601 UTC） |

规则：
- 空库 / 无该表 / 无行 → 视为版本 0（存量库识别，见 R-5）
- version > 代码中最新迁移版本 → 启动拒绝（FR-022）
- 版本号从 1 开始连续递增，禁止跳号（线性迁移，R-5）

### 1.2 迁移版本 1（收编现状 + 新增索引）

| 对象 | 类型 | 来源 |
|---|---|---|
| usage_events 表（23 列，现状结构） | 表 | 从 UsageRepository.initialize 原样收编 |
| stream_checkpoints 表（6 列，现状结构） | 表 | 同上 |
| prompts 表（现状结构） | 表 | 从 PromptRepository.initialize 原样收编 |
| idx_usage_created (usage_events.created_at) | 索引 | 现状 |
| idx_usage_model (usage_events.requested_model) | 索引 | 现状 |
| idx_prompts_active (prompts.id, prompts.is_active) | 索引 | 现状 |
| idx_usage_provider_created (usage_events.provider, created_at) | 索引 | **新增**（按供应商分组聚合，FR-016） |
| idx_usage_caller_created (usage_events.api_key_hash, created_at) | 索引 | **新增**（按调用方分组聚合，FR-016） |

注：按模型别名的分组聚合已被 idx_usage_model + created_at 范围过滤覆盖（SQLite 复合利用单列索引 + 时间索引），不额外建宽索引——若性能实测不足在后续版本加。

### 1.3 既有表：零 schema 变更

usage_events / stream_checkpoints / prompts 的列结构**不变**。聚合查询（summary）与时间过滤（since/until）完全基于既有列：created_at（ISO 8601 UTC 文本）、requested_model、provider、api_key_hash、status、input_tokens、output_tokens、cached_tokens、cost_usd、latency_ms、first_token_ms。

---

## 2. 进程内实体（不持久化）

### 2.1 MetricsRegistry（app/core/metrics.py）

指标清单（Prometheus 命名以 `gateway_` 为前缀）。**计数口径以 contracts/metrics-api.md 指标清单为权威**：13 个指标族 / 14 条样本系列（两个直方图各展开 _bucket/_sum/_count）。下表每族一行：

| 指标名 | 类型 | 标签 | 更新时机 | 对应 FR |
|---|---|---|---|---|
| gateway_requests_total | counter | endpoint, model, status | 每请求结束（call_json/stream 的 finally 或指标旁路点） | FR-001 |
| gateway_request_errors_total | counter | endpoint, model, error_type | 请求以 error 状态结束 | FR-001 |
| gateway_request_duration_ms（_bucket/_sum/_count） | histogram(简化) | endpoint, model | 每请求结束；桶边界 [10,50,100,250,500,1000,2500,5000,10000] + le="+Inf" | FR-001 |
| gateway_ttft_ms（_bucket/_sum/_count） | histogram(简化) | model | 流式请求首字节时；桶边界 [10,25,50,100,250,500,1000,2500,5000] + le="+Inf" | FR-002 |
| gateway_circuit_open | gauge | provider | 渲染时从 ModelRouter.status() 拉取 | FR-003 |
| gateway_circuit_failures | gauge | provider | 同上 | FR-003 |
| gateway_retries_total | counter | provider, model | 每次同路由重试发生 | FR-004 |
| gateway_fallbacks_total | counter | model | 每次路由切换（fallback）发生 +1；与 UsageEvent.fallbacks（候选下标）口径独立，见 contracts/metrics-api.md 行为契约第 6 条 | FR-004 |
| gateway_upstream_errors_total | counter | provider, retryable | 每次上游失败（含重试中失败） | FR-005 |
| gateway_structured_repairs_total | counter | model | 每次结构化输出修复重试 | FR-004 延伸 |

标签取值枚举（钉死，消除省略号歧义）：
- `endpoint` ∈ {chat, responses}——埋点只在 GatewayService 的 call_json/stream 两条路径上，短名形态；与账本 `UsageEvent.endpoint` 存完整路径（/v1/chat/completions）是两种形态，互不转换
- `model` = 配置中的模型别名集合（`别名::供应商::模型` 锁定路由时记别名部分）
- `provider` = 配置供应商名集合
- `status` ∈ {success, error, cancelled}；`retryable` ∈ {true, false}（字符串化）

内存模型：`dict[tuple[指标名, 标签键值对] -> int | float]`，普通 dict + GIL 下单操作原子性足够（FastAPI 单进程 asyncio，无真并行写）；渲染时遍历生成文本。

**有界性证明**：标签基数 = endpoint(2) × model(配置别名数) × status(3) 等乘积，全部来自配置文件中的有限集合 → Edge Case「内存不随请求数增长」成立。

### 2.2 AccessLogEntry（隐式，不建类）

一行日志的字段序：`request_id, identity(指纹), model, path, status, duration_ms`。值来源：request.state（由 GatewayService 写入）+ 中间件计时。无持久化结构。

### 2.3 UsageSummary（查询结果形状，不落库）

```jsonc
// GET /admin/usage/summary?group_by=model&since=...&until=... 响应
{
  "since": "2026-12-13T00:00:00+00:00",
  "until": "2026-12-20T00:00:00+00:00",
  "group_by": "model",
  "groups": [
    {
      "key": "smart",                  // 分组键：模型别名 | 供应商名 | 调用方指纹
      "requests": 120,                 // 总请求数
      "success": 100, "error": 15, "cancelled": 5,
      "error_rate": 0.125,
      "input_tokens": 45000, "output_tokens": 12000, "cached_tokens": 3000,
      "cost_usd": 1.2345,
      "latency_ms": {"p50": 820.5, "p95": 3100.2, "p99": 4800.1},
      "ttft_ms": {"p50": 180.3, "p95": 950.7, "p99": 1500.0}  // 无流式样本时为 null
    }
  ]
}
```

计算规则：
- requests/success/error/cancelled/tokens/cost：SQL `GROUP BY + COUNT/SUM` 直接聚合（列名 status 取值 success/error/cancelled）
- error_rate = error / requests（requests=0 的组不会出现——空范围返回空列表）
- 分位数：SQL 拉取该组全部 latency_ms（first_token_ms）值 → 进程内排序取最近秩法（nearest-rank）：p_k = sorted[ceil(k/100 × n) - 1]，n=0 时字段为 null
- 时间过滤：`created_at >= since AND created_at < until`（左闭右开），参数格式与存储格式同为 ISO 8601 UTC

### 2.4 RetentionPolicy（配置实体）

```yaml
retention:
  usage_retention_days: 90        # ge=1
  checkpoint_retention_hours: 24  # ge=1
  cleanup_interval_seconds: 3600  # ge=1，测试时调小
```

删除规则：`usage_events.created_at < now - usage_retention_days`；`stream_checkpoints.updated_at < now - checkpoint_retention_hours`。不提供禁用开关（R-7）。

### 2.5 MetricsConfig（配置实体）

```yaml
metrics:
  enabled: true          # false 时不注册 /metrics 路由
  auth_required: false   # true 时要求 admin key
```

跨字段校验（追加到 GatewayConfig.validate_routes）：`environment=production 且 metrics.enabled` 时 `metrics.auth_required` 必须 true（R-6）。

---

## 3. 状态转移

### 3.1 schema 版本状态机

```
[空库/无版本行 = v0] --运行迁移 1..N(每步 commit)--> [vN = 代码最新]
[vX, X > N] --> 启动拒绝（不支持降级）
[迁移某步失败] --> 启动中止；已 commit 步骤的版本号已推进，重启从断点继续
```

### 3.2 清理任务生命周期

```
[created] --create_task--> [running] --周期到期--> 执行 DELETE(成功) --> [running]
                              |                        |
                              | 删除抛异常：logger.exception，不退出
                              |                        
[running] --lifespan 关闭 cancel()--> [cancelled]（await + suppress CancelledError）
```

---

## 4. 数据流总览

```
业务请求 ──► GatewayService ──► UsageEvent(既有) ──► usage_events 表(既有)
                │                                        │
                ├─旁路─► MetricsRegistry ──/metrics──► Prometheus 抓取
                │        (counter/histogram, 进程内)     （gauge 从 ModelRouter 拉取）
                │
                └─request.state─► AccessLog 中间件 ──logger.info──► 标准日志流

usage_events 表 ──SQL 聚合──► /admin/usage/summary ──► 管理员/控制台
       │
       └─<-- RetentionService 周期 DELETE（依据 created_at）
       
启动: migration.run_migrations(所有表/索引/schema_version) ──► 各 Repository.initialize 变薄壳
```
