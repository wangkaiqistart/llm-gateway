// ============================================================================
// 跨页面复用组件：指标卡行 / 周期选择器 / CSV 导出（原型对应元素平移）。
// ============================================================================

import { PERIODS, type Period } from '../hooks/usePeriod'
import { fmtUsd } from '../lib/format'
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
          <button type="button" className="metric" key={m.label}>
            <span className="lab">{m.label}</span>
            <span className="figure">{m.value}</span>
            {m.trend && (
              <small className={m.tone === 'bad' ? 'bad' : 'good'}>
                {m.tone === 'bad' ? '' : '+'}
                {m.trend}
              </small>
            )}
          </button>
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
  const csv = rows.map((r) => r.map((c) => String(c)).join(',')).join('\n')
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

/** 汇总行（概览/用量指标卡的取数辅助）：Σ requests 等 */
export function sumGroups(
  groups: { requests: number; success: number; error: number; cost_usd?: number | null }[] | undefined,
): { requests: number; success: number; error: number; errorRate: number | null; cost: number } {
  if (!groups?.length) return { requests: 0, success: 0, error: 0, errorRate: null, cost: 0 }
  const requests = groups.reduce((s, g) => s + g.requests, 0)
  const success = groups.reduce((s, g) => s + g.success, 0)
  const error = groups.reduce((s, g) => s + g.error, 0)
  const cost = groups.reduce((s, g) => s + (g.cost_usd ?? 0), 0)
  return { requests, success, error, errorRate: requests ? error / requests : null, cost }
}

/** 指标卡组的便捷构造（含成本卡的 USD 格式） */
export function costCardValue(cost: number): string {
  return fmtUsd(cost)
}
