// ============================================================================
// 运行概览页（M2 真数据）：指标卡 + 桑基图 + 趋势图 + 供应商健康度 + 最近调用。
// 数据源：/admin/usage/summary（三次分组）+ /admin/usage（recent 1000）+
// /admin/routes（circuits）。30s 轮询（spec FR-014）。
// ============================================================================

import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { fetchRecent, fetchSummary } from '../../api/usage'
import { fetchRoutesStatus } from '../../api/routes'
import { routesStatusKey, usageRecentKey, usageSummaryKey } from '../../api/keys'
import { PERIODS, periodBucketMs, periodRange, usePeriod } from '../../hooks/usePeriod'
import { MetricCards, PeriodPicker, sumGroups } from '../../components/widgets'
import { Empty, StatusTag } from '../../components/basics'
import { fmtCompact, fmtInt, fmtLatency, fmtPct, fmtTime, fmtUsd } from '../../lib/format'
import { SankeyChart, buildSankeyView } from './SankeyChart'
import { TrendChart, bucketize } from './TrendChart'

export function OverviewPage() {
  const [period, setPeriod] = usePeriod()
  const range = useMemo(() => periodRange(period), [period])
  const bucketMs = periodBucketMs(period)
  const bucketCount = (PERIODS.find((p) => p.value === period)?.hours ?? 24) * 3600_000 / bucketMs

  const summaryCaller = useQuery({
    queryKey: usageSummaryKey('caller', range),
    queryFn: () => fetchSummary('caller', range),
    refetchInterval: 30_000,
  })
  const summaryModel = useQuery({
    queryKey: usageSummaryKey('model', range),
    queryFn: () => fetchSummary('model', range),
    refetchInterval: 30_000,
  })
  const summaryProvider = useQuery({
    queryKey: usageSummaryKey('provider', range),
    queryFn: () => fetchSummary('provider', range),
    refetchInterval: 30_000,
  })
  const recent = useQuery({
    queryKey: usageRecentKey(range),
    queryFn: () => fetchRecent(1000, range),
    refetchInterval: 30_000,
  })
  const routesStatus = useQuery({
    queryKey: routesStatusKey,
    queryFn: fetchRoutesStatus,
    refetchInterval: 30_000,
  })

  const rows = recent.data?.data ?? []
  const agg = sumGroups(summaryCaller.data?.groups)

  const sankey = useMemo(
    () => buildSankeyView(summaryCaller.data, summaryModel.data, summaryProvider.data, rows),
    [summaryCaller.data, summaryModel.data, summaryProvider.data, rows],
  )
  const buckets = useMemo(
    () => bucketize(rows, Date.parse(range.since), bucketMs, bucketCount),
    [rows, range.since, bucketMs, bucketCount],
  )

  const isEmpty = agg.requests === 0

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
        <MetricCards
          items={[
            { label: '请求总量', value: fmtInt(agg.requests) },
            {
              label: 'Token 用量',
              value: fmtCompact(summaryModel.data?.groups.reduce((s, g) => s + (g.input_tokens ?? 0) + (g.output_tokens ?? 0), 0)),
            },
            { label: '预估费用', value: fmtUsd(agg.cost) },
            {
              label: '请求成功率',
              value: agg.errorRate == null ? '—' : fmtPct(1 - agg.errorRate),
              tone: agg.errorRate != null && agg.errorRate > 0.05 ? 'bad' : 'good',
            },
          ]}
        />

        <section className="box">
          <div className="boxhead">
            <h2>请求流向</h2>
            <small>调用方 → 模型别名 → 供应商 · 点击节点查看日志</small>
          </div>
          {isEmpty ? <Empty text="当前时间范围内没有调用数据" /> : <SankeyChart view={sankey} />}
        </section>

        <div className="lower">
          <section className="box">
            <div className="boxhead">
              <h2>请求趋势</h2>
              <small>按时间分桶 · 采样自最近 1000 条</small>
            </div>
            <TrendChart buckets={buckets} mode="requests" />
          </section>

          <section className="box">
            <div className="boxhead">
              <h2>供应商健康度</h2>
              <small>熔断状态实时</small>
            </div>
            <div className="pad stack">
              {routesStatus.data ? (
                Object.entries(routesStatus.data.circuits).map(([provider, c]) => (
                  <div className="between" key={provider}>
                    <span>{provider}</span>
                    <span className="row">
                      {c.failures > 0 && (
                        <small className={c.open ? 'bad' : 'warn'}>连续失败 {c.failures}</small>
                      )}
                      <StatusTag text={c.open ? '熔断打开' : '正常'} tone={c.open ? 'bad' : 'good'} />
                    </span>
                  </div>
                ))
              ) : (
                <Empty text="加载中…" />
              )}
            </div>
          </section>
        </div>

        <section className="box">
          <div className="boxhead">
            <h2>最近调用</h2>
            <small>{fmtInt(rows.length)} 条记录（采样）</small>
          </div>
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
                        <span className="mono">{r.model_alias ?? '—'}</span>
                      </td>
                      <td>{r.upstream_model ?? '—'}</td>
                      <td>
                        <StatusTag
                          text={
                            r.status === 'success' ? '成功' : r.status === 'cancelled' ? '已取消' : '失败'
                          }
                          tone={
                            r.status === 'success' ? 'good' : r.status === 'cancelled' ? 'warn' : 'bad'
                          }
                        />
                      </td>
                      <td>{fmtLatency(r.total_latency_ms)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </>
  )
}
