// ============================================================================
// 时间周期 Hook：24h / 7d / 30d 三档 → since/until（ISO 8601 UTC）+ 桶粒度映射。
// 桶粒度（data-model.md §3.2）：24h→1 小时/桶（24 桶）、7d→6 小时/桶（28 桶）、
// 30d→1 天/桶（30 桶）。
// 全局周期状态用 URL query（?period=24h|7d|30d）承载——三页天然联动，
// 且可书签/分享（FR-013）。
// ============================================================================

import { useCallback } from 'react'
import { useSearchParams } from 'react-router'

export type Period = '24h' | '7d' | '30d'

export const PERIODS: { value: Period; label: string; hours: number; bucketMs: number }[] = [
  { value: '24h', label: '过去 24 小时', hours: 24, bucketMs: 3600_000 },
  { value: '7d', label: '过去 7 天', hours: 24 * 7, bucketMs: 6 * 3600_000 },
  { value: '30d', label: '过去 30 天', hours: 24 * 30, bucketMs: 24 * 3600_000 },
]

function periodOf(value: string | null): Period {
  return PERIODS.some((p) => p.value === value) ? (value as Period) : '24h'
}

/** 读取与设置全局周期（URL query ?period=） */
export function usePeriod(): [Period, (p: Period) => void] {
  const [params, setParams] = useSearchParams()
  const period = periodOf(params.get('period'))
  const setPeriod = useCallback(
    (p: Period) => setParams((prev) => {
      const next = new URLSearchParams(prev)
      next.set('period', p)
      next.delete('page')
      next.delete('detail')
      return next
    }, { replace: true }),
    [setParams],
  )
  return [period, setPeriod]
}

/** 周期 → { since, until }（ISO 8601 UTC；until 为当前时刻，左闭右开） */
export function periodRange(period: Period): { since: string; until: string } {
  const meta = PERIODS.find((p) => p.value === period)!
  const now = Date.now()
  return {
    since: new Date(now - meta.hours * 3600_000).toISOString(),
    until: new Date(now).toISOString(),
  }
}

/** 周期 → 桶粒度毫秒数 */
export function periodBucketMs(period: Period): number {
  return PERIODS.find((p) => p.value === period)!.bucketMs
}
