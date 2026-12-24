// ============================================================================
// 格式化工具（FR-018）：千分位、$ 固定两位、百分比一位、耗时人性化。
// 关键约束：金额与 Token 数禁止出现科学计数法与 undefined —— toLocaleString
// 默认行为即安全，兜底值统一在入口处理。
// ============================================================================

/** 整数千分位（1,286,420）；null/undefined → '—' */
export function fmtInt(v: number | null | undefined): string {
  if (v == null || Number.isNaN(v)) return '—'
  return v.toLocaleString('en-US')
}

/** 大数缩写：38,640,000 → 38.64M；小数保持原样（指标卡用） */
export function fmtCompact(v: number | null | undefined): string {
  if (v == null || Number.isNaN(v)) return '—'
  if (Math.abs(v) >= 1_000_000) return `${(v / 1_000_000).toFixed(2)}M`
  if (Math.abs(v) >= 10_000) return `${(v / 1_000).toFixed(1)}K`
  return v.toLocaleString('en-US')
}

/** 美元金额：固定两位小数（$0.00 / $126.35）；极小值不出现科学计数法 */
export function fmtUsd(v: number | null | undefined): string {
  if (v == null || Number.isNaN(v)) return '—'
  return `$${v.toFixed(2)}`
}

/** 百分比：一位小数（99.86%）；null → '—' */
export function fmtPct(v: number | null | undefined): string {
  if (v == null || Number.isNaN(v)) return '—'
  return `${(v * 100).toFixed(1)}%`
}

/** 耗时毫秒 → 人性化（820 → 820ms；3,100 → 3.1s） */
export function fmtLatency(v: number | null | undefined): string {
  if (v == null || Number.isNaN(v)) return '—'
  if (v < 1000) return `${Math.round(v)}ms`
  return `${(v / 1000).toFixed(2)}s`
}

/** ISO 时间 → 本地时间（HH:mm:ss；跨天时带日期） */
export function fmtTime(iso: string): string {
  const d = new Date(iso)
  return d.toLocaleString('zh-CN', { hour12: false })
}

/** 单次调用费用通常不足一美分，保留六位以便与用量账本核对。 */
export function fmtRequestCost(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—'
  if (value > 0 && value < 0.000001) return '<$0.000001'
  return '$' + value.toFixed(6)
}
