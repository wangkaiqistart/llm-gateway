// ============================================================================
// 用量类型：对照 specs/001-observability-usage-analytics/contracts/usage-api.md
// （引用不复制——该文档是这两个端点形状的单一真源）。
// ============================================================================

/** 原始用量记录（usage_events 表的一行，GET /admin/usage 的 data 元素） */
export interface UsageEvent {
  request_id: string | null
  created_at: string
  api_key_hash: string
  endpoint: string
  model_alias: string | null
  provider: string | null
  upstream_model: string | null
  status: 'success' | 'error' | 'cancelled'
  http_status: number | null
  error_type: string | null
  input_tokens: number | null
  output_tokens: number | null
  cached_tokens: number | null
  reasoning_tokens: number | null
  cost_usd: number | null
  total_latency_ms: number | null
  first_token_ms: number | null
  retries: number | null
  fallbacks: number | null
  prompt_id: string | null
  prompt_version: number | null
  stream: number | null
}

/** 分位数三元组（样本不足时整个对象为 null） */
export interface Quantiles {
  p50: number
  p95: number
  p99: number
}

/** 聚合分组行（GET /admin/usage/summary 的 groups 元素） */
export interface UsageGroup {
  key: string
  requests: number
  success: number
  error: number
  cancelled: number
  error_rate: number | null
  input_tokens: number | null
  output_tokens: number | null
  cached_tokens: number | null
  cost_usd: number | null
  latency_ms: Quantiles | null
  ttft_ms: Quantiles | null
}

/** 聚合响应体 */
export interface UsageSummary {
  since: string | null
  until: string | null
  group_by: 'model' | 'provider' | 'caller'
  groups: UsageGroup[]
  /** 仅 group_by=provider 时出现：provider 为 NULL 的行数 */
  unattributed_requests?: number
}

/** 时间范围过滤参数（ISO 8601 UTC；都不传 = 全量） */
export interface TimeRange {
  since?: string
  until?: string
}
