import { Area, AreaChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { Analytics } from '../../types/usage'
import { fmtRequestCost } from '../../lib/format'

export function trendBuckets(data: Analytics | undefined, bucketMs: number) {
  if (!data?.buckets.some((b) => b.requests)) return []
  return data.buckets.map((b) => {
    const ts = new Date(b.ts)
    const day = ts.toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' })
    const time = ts.toLocaleTimeString('zh-CN', { hour12: false, hour: '2-digit', minute: '2-digit' })
    return { ...b, label: bucketMs >= 86400000 ? day : bucketMs > 3600000 ? day + ' ' + time : time }
  })
}

/** 趋势图：mode=requests | tokens | cost */
export function TrendChart({
  buckets,
  mode,
}: {
  buckets: ReturnType<typeof trendBuckets>
  mode: 'requests' | 'tokens' | 'cost'
}) {
  const config = {
    requests: { key: 'requests', name: '请求数', color: '#386af2', unit: '次' },
    tokens: { key: 'tokens', name: 'Token', color: '#0baa98', unit: '' },
    cost: { key: 'cost', name: '费用', color: '#ee903c', unit: '$' },
  }[mode]

  if (!buckets.length) {
    return <div className="empty">暂无趋势数据</div>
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
          <XAxis
            dataKey="label"
            tick={{ fontSize: 11, fill: '#717a8a' }}
            tickLine={false}
            axisLine={{ stroke: '#e5e8ee' }}
            interval="preserveStartEnd"
          />
          <YAxis tick={{ fontSize: 11, fill: '#717a8a' }} tickLine={false} axisLine={false} width={44} />
          <Tooltip
            formatter={(v: number) => [
              mode === 'cost' ? fmtRequestCost(v) : `${v.toLocaleString('en-US')}${config.unit}`,
              config.name,
            ]}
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
