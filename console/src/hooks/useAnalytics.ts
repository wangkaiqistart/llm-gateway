import { api } from '../api/client'
import type { Analytics } from '../types/usage'
import { useQuery } from '@tanstack/react-query'
import { analyticsKey, usageRecentKey, usageSummaryKey } from '../api/keys'
import { fetchRecent, fetchSummary } from '../api/usage'
import { periodBucketMs, periodRange, type Period } from './usePeriod'

// 同一周期内复用缓存，每次实际请求重新计算窗口。趋势图使用响应对应的起始时间。
const refresh = { refetchInterval: 30_000, retry: 1 } as const

export function useSummary(group: 'caller' | 'model', period: Period) {
  return useQuery({
    ...refresh,
    queryKey: usageSummaryKey(group, period),
    queryFn: () => fetchSummary(group, periodRange(period)),
  })
}

export function useRecentCalls(period: Period) {
  return useQuery({
    ...refresh,
    queryKey: usageRecentKey(period),
    queryFn: async () => {
      const range = periodRange(period)
      const { data } = await fetchRecent(5, range)
      return { data, since: range.since }
    },
  })
}

export function useAnalytics(period: Period) {
  return useQuery({
    ...refresh,
    queryKey: analyticsKey(period),
    queryFn: () => {
      const params = new URLSearchParams({
        ...periodRange(period),
        bucket_hours: String(periodBucketMs(period) / 3600000),
      })
      return api<Analytics>(`/admin/usage/analytics?${params}`)
    },
  })
}
