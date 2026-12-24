// ============================================================================
// 用量类型：对照后端真实列名（usage_events 表 / app/services/usage.py 的
// UsageEvent dataclass）与 specs/001 契约。列名以真实响应为准：
// requested_model / status_code / latency_ms 等（首次 E2E 验证时曾按别名
// 误写 model_alias / http_status / total_latency_ms，已全部对齐）。
// ============================================================================

/** 原始用量记录（usage_events 表的一行，GET /admin/usage 的 data 元素） */
export interface UsageEvent {
  metadata_json?: string | null
  request_id: string | null
  created_at: string
  api_key_hash: string
  endpoint: string
  requested_model: string
  provider: string | null
  upstream_model: string | null
  status: 'success' | 'error' | 'cancelled'
  status_code: number
  error_type: string | null
  error_message: string | null
  input_tokens: number
  output_tokens: number
  cached_tokens: number
  cost_usd: number
  latency_ms: number
  first_token_ms: number | null
  retries: number
  fallbacks: number
  prompt_id: string | null
  prompt_version: number | null
  stream: number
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

export type FlowGroup = Pick<UsageEvent, 'api_key_hash' | 'requested_model' | 'provider'> & { requests: number }
export interface Analytics {
  buckets: { ts: string; requests: number; tokens: number; cost: number }[]
  flows: FlowGroup[]
  latency: Quantiles | null
  ttft: Quantiles | null
  tokens_per_second: number | null
  traced: number
  switched: number
  providers: { name: string; attempts: number; success: number; timeout: number; switches: number }[]
}
