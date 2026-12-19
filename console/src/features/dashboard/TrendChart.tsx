// ============================================================================
// 趋势图：recharts AreaChart 消费 TrendBuckets（data-model.md §3.2）。
// 分桶在 lib 侧完成（bucketize）；空桶补零（spec Edge Case：稀疏桶
// 显示 0 而非断线缺失）。Token/费用双视图由 seriesKey 切换。
// ============================================================================

import { Area, AreaChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { UsageEvent } from '../../types/usage'

export interface TrendBucket {
  ts: string
  label: string
  requests: number
  tokens: number
  cost: number
}

/**
 * 按时间分桶（data-model.md §3.2）：
 * 24h→1h/桶、7d→6h/桶、30d→1d/桶；范围内逐桶推进，空桶补零。
 * 已知近似：recent 上限 1000 行，超出时曲线为采样比例（README 边界登记）。
 */
export function bucketize(
  rows: UsageEvent[],
  sinceMs: number,
  bucketMs: number,
  bucketCount: number,
): TrendBucket[] {
  const buckets: TrendBucket[] = Array.from({ length: bucketCount }, (_, i) => {
    const ts = new Date(sinceMs + i * bucketMs)
    return {
      ts: ts.toISOString(),
      // 桶起点的本地时间标签（小时桶只显时分，天桶显月-日）
      label: bucketMs < 24 * 3600_000
        ? ts.toLocaleTimeString('zh-CN', { hour12: false, hour: '2-digit', minute: '2-digit' })
        : ts.toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' }),
      requests: 0,
      tokens: 0,
      cost: 0,
    }
  })
  for (const r of rows) {
    const t = new Date(r.created_at).getTime()
    const idx = Math.floor((t - sinceMs) / bucketMs)
    if (idx < 0 || idx >= bucketCount) continue
    const b = buckets[idx]
    if (!b) continue
    b.requests += 1
    b.tokens += (r.input_tokens ?? 0) + (r.output_tokens ?? 0)
    b.cost += r.cost_usd ?? 0
  }
  return buckets
}

/** 趋势图：mode=requests | tokens | cost */
export function TrendChart({
  buckets,
  mode,
}: {
  buckets: TrendBucket[]
  mode: 'requests' | 'tokens' | 'cost'
}) {
  const config = {
    requests: { key: 'requests', name: '请求数', color: '#386af2', unit: '次' },
    tokens: { key: 'tokens', name: 'Token', color: '#0baa98', unit: '' },
    cost: { key: 'cost', name: '费用', color: '#ee903c', unit: '$' },
  }[mode]

  if (!buckets.length) {
    return <div className="empty" style={{ padding: 48 }}>暂无趋势数据</div>
  }

  return (
    <div style={{ width: '100%', height: 280 }}>
      <ResponsiveContainer>
        <AreaChart data={buckets} margin={{ top: 12, right: 16, bottom: 0, left: 4 }}>
          <defs>
            <linearGradient id={`grad-${config.key}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={config.color} stopOpacity={0.28} />
              <stop offset="100%" stopColor={config.color} stopOpacity={0.04} />
            </linearGradient>
          </defs>
          <XAxis dataKey="label" tick={{ fontSize: 11, fill: '#717a8a' }} tickLine={false} axisLine={{ stroke: '#e5e8ee' }} interval="preserveStartEnd" />
          <YAxis tick={{ fontSize: 11, fill: '#717a8a' }} tickLine={false} axisLine={false} width={44} />
          <Tooltip
            formatter={(v: number) => [`${v.toLocaleString('en-US')}${config.unit}`, config.name]}
            contentStyle={{ borderRadius: 8, border: '1px solid #e5e8ee', fontSize: 12 }}
          />
          <Area
            type="monotone"
            dataKey={config.key}
            stroke={config.color}
            strokeWidth={1.8}
            fill={`url(#grad-${config.key})`}
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  )
}
