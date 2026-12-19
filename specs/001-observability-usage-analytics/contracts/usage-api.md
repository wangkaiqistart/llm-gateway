# Contract: 用量查询与聚合端点

**Phase 1 输出** | 2026-12-20 | 对应 spec FR-011~016 | 数据形状见 data-model.md §2.3

## 端点 1：原始记录查询（扩展既有端点）

```
GET /admin/usage?limit=100&since=...&until=...
```

| 属性 | 值 |
|---|---|
| 鉴权 | admin key（既有行为，不变） |
| limit | 1~1000，默认 100（既有行为，不变） |
| since | 可选，ISO 8601 UTC（如 `2026-12-13T00:00:00Z` 或 `+00:00` 后缀）；过滤 `created_at >= since` |
| until | 可选，同上格式；过滤 `created_at < until`（左闭右开） |
| 非法时间格式 | 422，OpenAI 风格错误体，code=`invalid_time_range` |
| since > until | 422，同上（空区间视为配置错误而非空结果） |
| 响应 | `{"data": [UsageEvent 行, ...]}` 按时间倒序（既有形状不变） |

时间格式解析规则：接受 `datetime.fromisoformat` 能解析的全部 ISO 8601 形式（Python 3.10：需带 `Z` 或 `±HH:MM` 时区后缀或按无时区处理为 UTC——实现统一归一化为 UTC 后转成与存储一致的格式比较）。

## 端点 2：聚合统计（新增）

```
GET /admin/usage/summary?group_by=model&since=...&until=...
```

| 属性 | 值 |
|---|---|
| 鉴权 | admin key（FR-015） |
| group_by | 必填，枚举：`model`（按 requested_model 分组）/ `provider`（按 provider 分组，provider 为 NULL 的行丢弃）/ `caller`（按 api_key_hash 分组） |
| since / until | 可选，规则同端点 1；都不传时聚合全量（数据量上界由保留策略约束，spec Edge Case 已登记） |
| 成功响应 | `200`，形状见下 |
| 空范围 | `200`，`"groups": []`（不是错误） |
| 非法参数 | 422，OpenAI 风格错误体 |

### 响应形状

```jsonc
{
  "since": "2026-12-13T00:00:00+00:00",   // 实际生效的过滤值，未传时为 null
  "until": null,
  "group_by": "model",
  "groups": [
    {
      "key": "smart",
      "requests": 120,
      "success": 100,
      "error": 15,
      "cancelled": 5,
      "error_rate": 0.125,
      "input_tokens": 45000,
      "output_tokens": 12000,
      "cached_tokens": 3000,
      "cost_usd": 1.2345,
      "latency_ms": { "p50": 820.5, "p95": 3100.2, "p99": 4800.1 },
      "ttft_ms": { "p50": 180.3, "p95": 950.7, "p99": 1500.0 }
    }
  ]
}
```

### 数值语义

| 字段 | 规则 |
|---|---|
| requests / success / error / cancelled | SQL COUNT，status 列精确匹配三值 |
| error_rate | error / requests，浮点；requests ≥ 1 的组才出现 |
| input/output/cached_tokens、cost_usd | SQL SUM；cost_usd 保留 10 位小数（与账本写入精度一致） |
| latency_ms / ttft_ms 分位数 | 进程内最近秩法（nearest-rank）：排序后取 `sorted[ceil(k/100×n)-1]`；样本数 < 1 → 整个对象为 null；ttft 只统计 first_token_ms 非 NULL 的行 |
| 分组键排序 | groups 按 key 字典序稳定排列 |

### 一致性契约（验收断言用）

同一时间范围内，任意 group_by 维度的 `Σ groups[].requests` 相等（= 范围内总行数；`provider` 维度除外——provider 为 NULL 的失败行不进组，需在响应附 `unattributed_requests` 计数，见下）。

provider 分组的补充字段：

```jsonc
{ "group_by": "provider", "groups": [...], "unattributed_requests": 7 }  // provider 为 NULL 的行数
```

## 端点 3：保留策略配置（配置文件，非 HTTP）

```yaml
retention:
  usage_retention_days: 90        # ge=1
  checkpoint_retention_hours: 24  # ge=1
  cleanup_interval_seconds: 3600  # ge=1
```

- 非法值（0、负数、非数字）→ Pydantic 启动拒绝（FR-017）
- 无禁用开关；等效禁用 = 把保留期设为极大值（R-7）
- 生效行为：周期后台 DELETE；行为对 /admin/usage 的可见效果是"超出保留期的记录消失"

## 索引契约（FR-016）

| 索引 | 支撑的查询 |
|---|---|
| idx_usage_created（既有） | since/until 范围过滤 |
| idx_usage_model（既有） | group_by=model |
| idx_usage_provider_created（新增） | group_by=provider + 时间过滤 |
| idx_usage_caller_created（新增） | group_by=caller + 时间过滤 |
