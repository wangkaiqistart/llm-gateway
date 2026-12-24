// ============================================================================
// 用量数据 API：/admin/usage（原始行）与 /admin/usage/summary（聚合）。
// 形状契约的单一真源是 specs/001-observability-usage-analytics/contracts/usage-api.md。
// ============================================================================

import { api } from './client'
import type { TimeRange, UsageEvent, UsageSummary } from '../types/usage'

/** GET /admin/usage?limit=&since=&until= —— 原始记录（时间倒序） */
export function fetchRecent(
  limit: number,
  range?: TimeRange,
): Promise<{ data: UsageEvent[] }> {
  const params = new URLSearchParams({ limit: String(limit) })
  if (range?.since) params.set('since', range.since)
  if (range?.until) params.set('until', range.until)
  return api<{ data: UsageEvent[] }>(`/admin/usage?${params}`)
}

/** GET /admin/usage/summary?group_by=&since=&until= —— 分组聚合 */
export function fetchSummary(
  groupBy: 'model' | 'provider' | 'caller',
  range?: TimeRange,
): Promise<UsageSummary> {
  const params = new URLSearchParams({ group_by: groupBy })
  if (range?.since) params.set('since', range.since)
  if (range?.until) params.set('until', range.until)
  return api<UsageSummary>(`/admin/usage/summary?${params}`)
}

export function fetchLogPage(params: URLSearchParams, signal?: AbortSignal) {
  return api<{ data: UsageEvent[] }>(`/admin/usage?${params}`, { signal })
}
