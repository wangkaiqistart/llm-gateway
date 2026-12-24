import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'
import { fetchLogPage } from '../../api/usage'
import { logPageKey } from '../../api/keys'
import { fmtLatency, fmtInt, fmtRequestCost } from '../../lib/format'
import type { SseUsage } from '../../lib/sse'
import { ApiError } from '../../api/client'

export interface RequestMeta {
  alias: string
  requestId?: string
  model?: string
  usage?: SseUsage | null
  elapsed: number
}

export function RequestInfo({ meta, comparison = false }: { meta: RequestMeta; comparison?: boolean }) {
  const { requestId, alias, model, usage, elapsed } = meta
  const params = new URLSearchParams({ request_id: requestId ?? '', limit: '1' })
  const query = useQuery({
    queryKey: logPageKey(params),
    enabled: !!requestId,
    // 让同一请求 ID 的短查询在 StrictMode 重挂载时复用进行中的 Promise。
    queryFn: async () => {
      const { data } = await fetchLogPage(params)
      const row = data.find((r) => r.request_id === requestId)
      if (!row) throw new Error('等待入账')
      return row
    },
    retry: (attempt, err) => attempt < 4 && !(err instanceof ApiError && err.status === 401),
    retryDelay: (attempt) => 250 * 2 ** attempt,
    staleTime: Infinity,
  })
  const row = query.data
  const upstream = row?.upstream_model ?? model
  const input = row?.input_tokens ?? usage?.prompt_tokens
  const output = row?.output_tokens ?? usage?.completion_tokens
  const duration = row?.latency_ms ?? elapsed
  return (
    <div className="requestInfo small">
      <div>
        请求 {alias} · 命中 {row?.provider ? row.provider + ' / ' : ''}
        {upstream ?? '—'}
      </div>
      <div>
        {!comparison && <>首 Token {fmtLatency(row?.first_token_ms)} · </>}总耗时 {fmtLatency(duration)}
        {row && (
          <>
            {' '}
            · 重试 {row.retries} 次 · 切换 {row.fallbacks} 次
          </>
        )}
      </div>
      <div>
        {input == null && output == null ? (
          'Token ' + fmtInt(usage?.total_tokens)
        ) : (
          <>
            输入 {fmtInt(input)} · 输出 {fmtInt(output)} Token
          </>
        )}{' '}
        · 预估费用 {row?.cost_usd != null ? fmtRequestCost(row.cost_usd) : '—'}
      </div>
      {comparison && (
        <div>
          端到端输出速度{' '}
          {output != null && duration > 0 ? ((output * 1000) / duration).toFixed(1) + ' Token/s' : '—'}
        </div>
      )}
      {requestId && (
        <Link to={'/logs?' + new URLSearchParams({ q: requestId, detail: requestId })}>
          查看日志 · {requestId}
        </Link>
      )}
      {requestId && query.isPending && <div role="status">等待调用记录…</div>}
      {query.isError && (
        <div>
          暂未获取调用记录{' '}
          <button className="link" onClick={() => void query.refetch()}>
            重新查询
          </button>
        </div>
      )}
    </div>
  )
}
