import { Performance } from './Performance'
// 指标使用全量聚合，图表使用完整时间窗口。
import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useAnalytics, useRecentCalls, useSummary } from '../../hooks/useAnalytics'
import { fetchRoutesStatus } from '../../api/routes'
import { routesStatusKey } from '../../api/keys'
import { periodBucketMs, usePeriod } from '../../hooks/usePeriod'
import { UsageMetrics, PeriodPicker, QueryPanel } from '../../components/widgets'
import { Empty, StatusTag } from '../../components/basics'
import { fmtLatency, fmtTime } from '../../lib/format'
import { SankeyChart, buildSankeyView } from './SankeyChart'
import { TrendChart, trendBuckets } from './TrendChart'

export function OverviewPage() {
  const [period, setPeriod] = usePeriod()
  const bucketMs = periodBucketMs(period)

  const byCaller = useSummary('caller', period)
  const recent = useRecentCalls(period)
  const analytics = useAnalytics(period)
  const routesStatus = useQuery({
    queryKey: routesStatusKey,
    queryFn: fetchRoutesStatus,
    refetchInterval: 30_000,
    retry: 1,
  })
  const sankey = useMemo(() => buildSankeyView(analytics.data?.flows ?? []), [analytics.data])
  const rows = recent.data?.data ?? []
  const buckets = trendBuckets(analytics.data, bucketMs)

  return (
    <>
      <div className="head">
        <div className="row title">
          <h1>运行概览</h1>
        </div>
        <div className="row">
          <PeriodPicker period={period} onChange={setPeriod} />
        </div>
      </div>

      <div className="dash">
        <UsageMetrics query={byCaller} />

        <section className="box">
          <div className="boxhead">
            <h2>请求流向</h2>
            <small>所选时段全部请求 · 点击节点查看日志</small>
          </div>
          <QueryPanel query={analytics}>
            {sankey.total ? <SankeyChart view={sankey} /> : <Empty text="当前时间范围内没有调用数据" />}
          </QueryPanel>
        </section>

        <div className="lower">
          <section className="box">
            <div className="boxhead">
              <h2>请求趋势</h2>
              <small>所选时段全部请求</small>
            </div>
            <QueryPanel query={analytics}>
              <TrendChart buckets={buckets} mode="requests" />
            </QueryPanel>
          </section>

          <section className="box">
            <div className="boxhead">
              <h2>供应商健康度</h2>
              <small>每 30 秒更新</small>
            </div>
            <QueryPanel query={routesStatus}>
              {routesStatus.data && Object.keys(routesStatus.data.circuits).length ? (
                <div className="pad stack">
                  {Object.entries(routesStatus.data.circuits).map(([provider, c]) => (
                    <div className="between" key={provider}>
                      <span>{provider}</span>
                      <span className="row">
                        {c.failures > 0 && (
                          <small className={c.open ? 'bad' : 'warn'}>连续失败 {c.failures}</small>
                        )}
                        <StatusTag text={c.open ? '熔断打开' : '正常'} tone={c.open ? 'bad' : 'good'} />
                      </span>
                    </div>
                  ))}
                </div>
              ) : (
                <Empty text="暂无供应商熔断记录" />
              )}
            </QueryPanel>
          </section>
        </div>

        {analytics.isSuccess && <Performance data={analytics.data} />}
        <section className="box">
          <div className="boxhead">
            <h2>最近调用</h2>
            {recent.isSuccess && rows.length > 0 && <small>显示最近 {Math.min(5, rows.length)} 条</small>}
          </div>
          <QueryPanel query={recent}>
            {rows.length === 0 ? (
              <Empty text="当前时间范围内没有调用记录" />
            ) : (
              <div className="tablewrap">
                <table className="compact">
                  <thead>
                    <tr>
                      <th>时间</th>
                      <th>调用方</th>
                      <th>请求模型</th>
                      <th>最终模型</th>
                      <th>状态</th>
                      <th>耗时</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.slice(0, 5).map((r) => (
                      <tr key={r.request_id ?? r.created_at}>
                        <td>
                          <span className="mono">{fmtTime(r.created_at)}</span>
                        </td>
                        <td>
                          <span className="mono">{r.api_key_hash}</span>
                        </td>
                        <td>
                          <span className="mono">{r.requested_model ?? '—'}</span>
                        </td>
                        <td>{r.upstream_model ?? '—'}</td>
                        <td>
                          <StatusTag
                            text={r.status === 'success' ? '成功' : r.status === 'cancelled' ? '已取消' : '失败'}
                            tone={r.status === 'success' ? 'good' : r.status === 'cancelled' ? 'warn' : 'bad'}
                          />
                        </td>
                        <td>{fmtLatency(r.latency_ms)}</td>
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
