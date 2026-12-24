// 指标使用全量聚合，图表使用完整时间窗口。
import { useState } from 'react'
import { useAnalytics, useSummary } from '../../hooks/useAnalytics'
import { periodBucketMs, usePeriod } from '../../hooks/usePeriod'
import { UsageMetrics, PeriodPicker, exportCsv, QueryPanel } from '../../components/widgets'
import { Empty, StatusTag } from '../../components/basics'
import { fmtInt, fmtLatency, fmtPct, fmtUsd } from '../../lib/format'
import { trendBuckets, TrendChart } from '../dashboard/TrendChart'

export function UsagePage() {
  const [period, setPeriod] = usePeriod()
  const [chartMode, setChartMode] = useState<'tokens' | 'cost'>('tokens')
  const bucketMs = periodBucketMs(period)

  const byCaller = useSummary('caller', period)
  const analytics = useAnalytics(period)
  const byModel = useSummary('model', period)
  const buckets = trendBuckets(analytics.data, bucketMs)

  const callers = [...(byCaller.data?.groups ?? [])].sort((a, b) => (b.cost_usd ?? 0) - (a.cost_usd ?? 0))
  const totalCost = callers.reduce((s, g) => s + (g.cost_usd ?? 0), 0)

  return (
    <>
      <div className="head">
        <div className="row title">
          <h1>用量与成本</h1>
        </div>
        <div className="row">
          <PeriodPicker period={period} onChange={setPeriod} />
          <button
            type="button"
            className="btn"
            disabled={!byModel.isSuccess || !byModel.data.groups.length}
            onClick={() =>
              exportCsv('gateway-usage.csv', [
                ['模型', '请求数', '输入Token', '输出Token', '成本USD', '延迟p50ms', '延迟p95ms', '延迟p99ms'],
                ...(byModel.data?.groups ?? []).map((g) => [
                  g.key,
                  g.requests,
                  g.input_tokens ?? 0,
                  g.output_tokens ?? 0,
                  (g.cost_usd ?? 0).toFixed(10),
                  g.latency_ms?.p50 ?? '',
                  g.latency_ms?.p95 ?? '',
                  g.latency_ms?.p99 ?? '',
                ]),
              ])
            }
          >
            导出报表
          </button>
        </div>
      </div>

      <div className="dash">
        <UsageMetrics query={byCaller} />

        <div className="lower">
          <section className="box">
            <div className="boxhead">
              <h2>Token 消耗与费用</h2>
              <small>所选时段全部请求</small>
              <div className="segment">
                {(['tokens', 'cost'] as const).map((m) => (
                  <button
                    type="button"
                    key={m}
                    className={chartMode === m ? 'on' : ''}
                    onClick={() => setChartMode(m)}
                  >
                    {m === 'tokens' ? 'Token' : '费用'}
                  </button>
                ))}
              </div>
            </div>
            <QueryPanel query={analytics}>
              <TrendChart buckets={buckets} mode={chartMode} />
            </QueryPanel>
          </section>

          <section className="box">
            <div className="boxhead">
              <h2>调用方消费</h2>
              <small>按费用排序</small>
            </div>
            <QueryPanel query={byCaller}>
              {callers.length === 0 ? (
                <Empty text="当前时间范围内没有消费记录" />
              ) : (
                <div className="pad stack">
                  {callers.map((g) => {
                    const share = totalCost > 0 ? ((g.cost_usd ?? 0) / totalCost) * 100 : 0
                    return (
                      <div key={g.key}>
                        <div className="between">
                          <span className="mono">{g.key}</span>
                          <span className="mono">
                            {fmtUsd(g.cost_usd)} <small>{share.toFixed(1)}%</small>
                          </span>
                        </div>
                        <div className="strip" style={{ marginTop: 8 }}>
                          <div style={{ width: `${Math.max(share, 1)}%` }} />
                        </div>
                      </div>
                    )
                  })}
                </div>
              )}
            </QueryPanel>
          </section>
        </div>

        <section className="box">
          <div className="boxhead">
            <h2>模型成本明细</h2>
            <small>数据来自分组聚合端点</small>
          </div>
          <QueryPanel query={byModel}>
            {(byModel.data?.groups ?? []).length === 0 ? (
              <Empty text="当前时间范围内没有分组数据" />
            ) : (
              <div className="tablewrap">
                <table>
                  <thead>
                    <tr>
                      <th>模型</th>
                      <th>请求数</th>
                      <th>错误率</th>
                      <th>输入 Token</th>
                      <th>输出 Token</th>
                      <th>费用</th>
                      <th>延迟 p50</th>
                      <th>延迟 p95</th>
                      <th>延迟 p99</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(byModel.data?.groups ?? []).map((g) => (
                      <tr key={g.key}>
                        <td>
                          <span className="mono">{g.key}</span>
                        </td>
                        <td>{fmtInt(g.requests)}</td>
                        <td>
                          {g.error_rate != null && g.error_rate > 0 ? (
                            <StatusTag text={fmtPct(g.error_rate)} tone={g.error_rate > 0.1 ? 'bad' : 'warn'} />
                          ) : (
                            fmtPct(0)
                          )}
                        </td>
                        <td>{fmtInt(g.input_tokens)}</td>
                        <td>{fmtInt(g.output_tokens)}</td>
                        <td>{fmtUsd(g.cost_usd)}</td>
                        <td>{g.latency_ms ? fmtLatency(g.latency_ms.p50) : '—'}</td>
                        <td>{fmtLatency(g.latency_ms?.p95)}</td>
                        <td>{fmtLatency(g.latency_ms?.p99)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </QueryPanel>
        </section>
      </div>
    </>
  )
}
