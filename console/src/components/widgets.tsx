// ============================================================================
// 跨页面复用组件：指标卡行 / 周期选择器 / CSV 导出（原型对应元素平移）。
// ============================================================================

import { PERIODS, type Period } from '../hooks/usePeriod'
import { fmtCompact, fmtInt, fmtPct, fmtUsd } from '../lib/format'
import type { UsageGroup } from '../types/usage'
import { Icon } from './basics'

export interface MetricDef {
  label: string
  value: string
  /** 趋势标注（如 +12.8%），可省 */
  trend?: string
  tone?: 'good' | 'bad'
}

/** 四联指标卡（原型 .metrics 结构） */
export function MetricCards({ items }: { items: MetricDef[] }) {
  return (
    <section className="box">
      <div className="metrics">
        {items.map((m) => (
          <div className="metric" key={m.label}>
            <span className="lab">{m.label}</span>
            <span className="figure">{m.value}</span>
            {m.trend && (
              <small className={m.tone === 'bad' ? 'bad' : 'good'}>
                {m.tone === 'bad' ? '' : '+'}
                {m.trend}
              </small>
            )}
          </div>
        ))}
      </div>
    </section>
  )
}

/** 周期选择器（原型 .date 下拉） */
export function PeriodPicker({ period, onChange }: { period: Period; onChange: (p: Period) => void }) {
  return (
    <div className="date">
      <Icon name="calendar-days" />
      <select
        className="short"
        aria-label="时间范围"
        value={period}
        onChange={(e) => onChange(e.target.value as Period)}
      >
        {PERIODS.map((p) => (
          <option value={p.value} key={p.value}>
            {p.label}
          </option>
        ))}
      </select>
    </div>
  )
}

/** CSV 导出（原型 download 函数的模块化版） */
export function exportCsv(filename: string, rows: (string | number)[][]): void {
  const csv = rows.map((r) => r.map((c) => '"' + String(c).replaceAll('"', '""') + '"').join(',')).join('\n')
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

type QueryState = {
  isPending: boolean
  isError: boolean
  refetch: () => Promise<unknown>
}

export function QueryPanel({ query, children }: { query: QueryState; children: React.ReactNode }) {
  if (query.isError) {
    return (
      <div className="queryMessage" role="alert">
        加载失败
        <button className="btn" type="button" onClick={() => void query.refetch()}>
          重试
        </button>
      </div>
    )
  }
  if (query.isPending)
    return (
      <div className="queryMessage" role="status">
        加载中…
      </div>
    )
  return children
}

// 四项指标取自同一次聚合。取消计入总请求数，只有 success 计入分子。
export function UsageMetrics({ query }: { query: QueryState & { data?: { groups: UsageGroup[] } } }) {
  const groups = query.data?.groups ?? []
  const total = (key: 'requests' | 'input_tokens' | 'output_tokens' | 'cost_usd' | 'success') =>
    groups.reduce((sum, g) => sum + (g[key] ?? 0), 0)
  const requests = total('requests')
  return (
    <QueryPanel query={query}>
      <MetricCards
        items={[
          { label: '请求总量', value: fmtInt(requests) },
          { label: 'Token 用量', value: fmtCompact(total('input_tokens') + total('output_tokens')) },
          { label: '预估费用', value: fmtUsd(total('cost_usd')) },
          { label: '请求成功率', value: requests ? fmtPct(total('success') / requests) : '—' },
        ]}
      />
    </QueryPanel>
  )
}
