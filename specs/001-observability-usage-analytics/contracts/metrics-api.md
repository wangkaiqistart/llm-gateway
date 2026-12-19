# Contract: /metrics 指标端点

**Phase 1 输出** | 2026-12-20 | 对应 spec FR-001~007 | 决策依据 research.md R-1/R-2/R-3/R-6

## 端点定义

```
GET /metrics
```

| 属性 | 值 |
|---|---|
| 鉴权 | 由配置 `metrics.auth_required` 决定：`true` 时要求 admin key（`Authorization: Bearer` 或 `x-api-key`，同 `/admin/*` 体系）；`false` 时公开。`environment: production` 且 `metrics.enabled: true` 时启动强制 `auth_required: true` |
| 配置开关 | `metrics.enabled: false` 时该路由不注册（404） |
| 限流 | 不经过业务限流（管理面，与 /admin/* 一致） |
| 成功响应 | `200 OK`，`Content-Type: text/plain; version=0.0.4; charset=utf-8`（Prometheus 文本格式标准 MIME） |
| 鉴权失败 | `401`，OpenAI 风格错误体（复用现有 gateway_error_handler） |
| 方法错误 | `405`（FastAPI 默认） |

## 响应格式（Prometheus 文本 exposition 子集）

语法规则：
- 每个指标先输出 `# HELP <name> <说明>` 与 `# TYPE <name> <counter|gauge|histogram>`，随后是样本行
- 样本行：`<metric_name>{<label>="<value>",...} <number>`
- 直方图按 Prometheus 惯例展开为 `_bucket{le="..."}` 系列 + `_sum` + `_count`
- 所有标签值经过标签转义（`\` `"` `\n`）

## 指标清单

**计数口径（权威，其他文档统一引用本表）**：共 **13 个指标族**（下表 13 行）；按 Prometheus 样本系列展开为 **14 条**——两个直方图各展开为 `_bucket`（多桶）+ `_sum` + `_count` 三类系列，下表为可读性将 `_sum`/`_count` 与 `_bucket` 合并为一行（ttft 同理）。

| 指标 | 类型 | 标签 | 语义 |
|---|---|---|---|
| `gateway_requests_total` | counter | endpoint, model, status | 累计完成请求数；status ∈ success/error/cancelled |
| `gateway_request_errors_total` | counter | endpoint, model, error_type | 累计失败请求数，按错误大类 |
| `gateway_request_duration_ms_bucket` | histogram | endpoint, model, le | 请求总时延分布，桶边界 ms：10/50/100/250/500/1000/2500/5000/10000/+Inf；配套系列 `_sum` / `_count` |
| `gateway_ttft_ms_bucket` | histogram | model, le | 流式首 Token 时延分布，桶边界 ms：10/25/50/100/250/500/1000/2500/5000/+Inf；配套系列 `_sum` / `_count` |
| `gateway_circuit_open` | gauge | provider | 1 = 熔断打开，0 = 关闭；渲染时从路由器快照拉取 |
| `gateway_circuit_failures` | gauge | provider | 当前连续失败计数 |
| `gateway_retries_total` | counter | provider, model | 同路由重试累计 |
| `gateway_fallbacks_total` | counter | model | 故障转移发生累计；每次路由切换 +1（见行为契约第 6 条） |
| `gateway_upstream_errors_total` | counter | provider, retryable | 上游失败累计；retryable ∈ true/false |
| `gateway_structured_repairs_total` | counter | model | 结构化输出修复重试累计 |

标签维度约束（有界性）：endpoint ∈ {chat, responses}（固定两值，短名形态；与账本 UsageEvent.endpoint 的完整路径形态互不转换）；model 为配置中声明的模型别名集合（`别名::供应商::模型` 锁定路由时记别名部分）；provider 为配置供应商名集合——基数全部由配置规模决定，不随流量增长。

## 示例响应（节选）

```
# HELP gateway_requests_total Total completed gateway requests.
# TYPE gateway_requests_total counter
gateway_requests_total{endpoint="chat",model="smart",status="success"} 42
gateway_requests_total{endpoint="chat",model="smart",status="error"} 3
# HELP gateway_request_duration_ms_bucket Request duration distribution in ms.
# TYPE gateway_request_duration_ms histogram
gateway_request_duration_ms_bucket{endpoint="chat",model="smart",le="500"} 30
gateway_request_duration_ms_bucket{endpoint="chat",model="smart",le="1000"} 39
gateway_request_duration_ms_bucket{endpoint="chat",model="smart",le="+Inf"} 45
gateway_request_duration_ms_sum{endpoint="chat",model="smart"} 21450.5
gateway_request_duration_ms_count{endpoint="chat",model="smart"} 45
# HELP gateway_circuit_open Circuit breaker open flag per provider.
# TYPE gateway_circuit_open gauge
gateway_circuit_open{provider="primary"} 0
```

## 行为契约

1. 指标聚合在网关进程内完成，端点渲染只读内存快照 + 路由器 status()，无数据库查询（FR-006）
2. 指标值在业务请求路径上以旁路方式更新；指标更新或渲染失败不影响业务请求（safe 包装哲学）
3. 进程重启后计数器归零（Prometheus counter 语义允许，靠 `increase()`/`rate()` 函数处理重启）
4. 多副本部署时各实例独立暴露，由抓取端按 instance 标签聚合（README 边界登记）
5. 指标文本为 Prometheus 协议子集：支持 counter/gauge/直方图桶/标签转义；不支持 exemplars、native histogram、OpenMetrics 元数据（README 边界登记）
6. `gateway_fallbacks_total` 语义：**每次发生路由切换（fallback）+1**，与 `UsageEvent.fallbacks`（成功路由的候选下标）统计口径不同——前者数事件次数，后者记位置下标；两者独立，不互相换算
