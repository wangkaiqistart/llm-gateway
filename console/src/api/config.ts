// ============================================================================
// /admin/config 封装：对照 specs/003 contracts/config-api.md（白名单响应）。
// ============================================================================

import { api } from './client'

export interface SanitizedProvider {
  base_url: string
  enabled: boolean
  timeout_seconds: number
  /** 空串（未配置）或 ***+尾4位 */
  api_key_masked: string
}

export interface SanitizedConfig {
  service_name: string
  environment: string
  api_key_count: number
  admin_api_key_count: number
  providers: Record<string, SanitizedProvider>
  models: Record<string, { strategy: string; routes: { provider: string; model: string; weight: number; api: string }[] }>
  pricing: Record<string, { input_per_million: number; output_per_million: number }>
  rate_limit: { enabled: boolean; requests_per_minute: number; burst: number }
  retry: { max_attempts_per_route: number }
  circuit_breaker: { failure_threshold: number; cooldown_seconds: number }
  retention: { usage_retention_days: number; checkpoint_retention_hours: number }
  console: { enabled: boolean; session_ttl_seconds: number; login_rate_per_minute: number }
  metrics: { enabled: boolean; auth_required: boolean }
}

export function fetchConfig(): Promise<SanitizedConfig> {
  return api<SanitizedConfig>('/admin/config')
}
