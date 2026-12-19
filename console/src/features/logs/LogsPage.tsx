// ============================================================================
// 调用日志页（M2 真数据）：recent 表 + 筛选（URL query）+ 详情抽屉 + CSV 导出。
// 筛选状态进 URL（?q=&status=&caller=&model=&provider=——桑基图跳转预设复用，
// 可书签/分享）；usePeriod 接线（since/until + 三页联动，FR-013）。
// ============================================================================

import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useSearchParams } from 'react-router'
import { fetchRecent } from '../../api/usage'
import { usageRecentKey } from '../../api/keys'
import { periodRange, usePeriod } from '../../hooks/usePeriod'
import { PeriodPicker, exportCsv } from '../../components/widgets'
import { Empty, Icon, StatusTag } from '../../components/basics'
import { fmtInt, fmtLatency, fmtTime, fmtUsd } from '../../lib/format'
import type { UsageEvent } from '../../types/usage'
import { LogDetailDrawer } from './LogDetailDrawer'

const STATUS_OPTIONS = ['全部状态', '成功', '失败', '已取消'] as const

export function LogsPage() {
  const [period, setPeriod] = usePeriod()
  const range = useMemo(() => periodRange(period), [period])
  const [params, setParams] = useSearchParams()

  const q = params.get('q') ?? ''
  const status = params.get('status') ?? ''
  const caller = params.get('caller') ?? ''
  const model = params.get('model') ?? ''
  const provider = params.get('provider') ?? ''
  const detailId = params.get('detail')

  const setParam = (key: string, value: string) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev)
        if (value) next.set(key, value)
        else next.delete(key)
        return next
      },
      { replace: true },
    )

  const recent = useQuery({
    queryKey: usageRecentKey(range),
    queryFn: () => fetchRecent(1000, range),
  })

  // 客户端过滤：关键词（request_id / 模型 / 指纹）+ 状态 + 桑基图跳转预设
  const rows = useMemo(() => {
    const all = recent.data?.data ?? []
    const kw = q.trim().toLowerCase()
    return all.filter((r) => {
      if (status && localStatus(r) !== status) return false
      if (caller && r.api_key_hash !== caller) return false
      if (model && r.requested_model !== model) return false
      if (provider && r.provider !== provider) return false
      if (kw) {
        const hay = `${r.request_id ?? ''} ${r.requested_model ?? ''} ${r.api_key_hash} ${r.upstream_model ?? ''}`.toLowerCase()
        if (!hay.includes(kw)) return false
      }
      return true
    })
  }, [recent.data, q, status, caller, model, provider])

  const detail = rows.find((r) => r.request_id === detailId) ?? null

  return (
    <>
      <div className="head">
        <div className="row title">
          <h1>调用日志</h1>
          <span className="small">{fmtInt(rows.length)} 条记录</span>
        </div>
        <div className="row">
          <PeriodPicker period={period} onChange={setPeriod} />
          <button
            type="button"
            className="btn"
            onClick={() =>
              exportCsv('gateway-logs.csv', [
                ['时间', '调用方', '请求模型', '最终模型', '状态', 'Token', '耗时', '成本'],
                ...rows.map((r) => [
                  fmtTime(r.created_at),
                  r.api_key_hash,
                  r.requested_model ?? '',
                  r.upstream_model ?? '',
                  localStatus(r),
                  String((r.input_tokens ?? 0) + (r.output_tokens ?? 0)),
                  fmtLatency(r.latency_ms),
                  fmtUsd(r.cost_usd),
                ]),
              ])
            }
          >
            <Icon name="download" />
            导出日志
          </button>
        </div>
      </div>

      <div className="box">
        <div className="boxhead filterbar">
          <div className="search">
            <input
              type="search"
              placeholder="搜索 Request ID、应用或模型"
              value={q}
              onChange={(e) => setParam('q', e.target.value)}
            />
          </div>
          {(caller || model || provider) && (
            <span className="tag">
              桑基图筛选：
              {caller ? `调用方 ${caller.slice(0, 8)}… ` : ''}
              {model ? `模型 ${model} ` : ''}
              {provider ? `供应商 ${provider}` : ''}
              <button type="button" className="link" onClick={() => {
                setParam('caller', ''); setParam('model', ''); setParam('provider', '')
              }}>清除</button>
            </span>
          )}
          <select
            className="short"
            aria-label="状态筛选"
            value={status}
            onChange={(e) => setParam('status', e.target.value === '全部状态' ? '' : e.target.value)}
          >
            {STATUS_OPTIONS.map((s) => (
              <option value={s === '全部状态' ? '' : s} key={s}>
                {s}
              </option>
            ))}
          </select>
        </div>

        {rows.length === 0 ? (
          <Empty text={recent.isLoading ? '加载中…' : '没有符合条件的记录'} />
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
                  <th>Token</th>
                  <th>耗时</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr
                    key={r.request_id ?? r.created_at}
                    data-hit
                    tabIndex={0}
                    onClick={() => setParam('detail', r.request_id ?? '')}
                    onKeyDown={(e) => e.key === 'Enter' && setParam('detail', r.request_id ?? '')}
                  >
                    <td><span className="mono">{fmtTime(r.created_at)}</span></td>
                    <td><span className="mono">{r.api_key_hash}</span></td>
                    <td><span className="mono">{r.requested_model ?? '—'}</span></td>
                    <td>{r.upstream_model ?? '—'}</td>
                    <td>
                      <StatusTag
                        text={localStatus(r)}
                        tone={r.status === 'success' ? 'good' : r.status === 'cancelled' ? 'warn' : 'bad'}
                      />
                    </td>
                    <td>{fmtInt((r.input_tokens ?? 0) + (r.output_tokens ?? 0))}</td>
                    <td>{fmtLatency(r.latency_ms)}</td>
                    <td>
                      <Icon name="chevron-right" />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {detail && (
        <LogDetailDrawer
          row={detail}
          onClose={() => setParam('detail', '')}
        />
      )}
    </>
  )
}

function localStatus(r: UsageEvent): string {
  return r.status === 'success' ? '成功' : r.status === 'cancelled' ? '已取消' : '失败'
}
