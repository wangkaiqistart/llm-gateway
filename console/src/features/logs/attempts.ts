import type { UsageEvent } from '../../types/usage'
interface Attempt {
  provider: string
  model: string
  elapsed_ms: number
  result: string
  http_status: number | null
}

export function attemptsFrom(row: UsageEvent): Attempt[] {
  try {
    const items = JSON.parse(row.metadata_json || '{}')?.attempts
    return Array.isArray(items)
      ? items.filter(
          (a) =>
            typeof a?.provider === 'string' &&
            typeof a.model === 'string' &&
            typeof a.result === 'string' &&
            Number.isFinite(a.elapsed_ms),
        )
      : []
  } catch {
    return []
  }
}

export function attemptLabel(attempt: Attempt) {
  const labels: Record<string, string> = {
    success: '成功',
    cancelled: '已取消',
    network: '网络连接异常',
    timeout: '上游超时',
    interrupted: '流式连接中断',
    invalid_response: '响应格式异常',
  }
  if (attempt.result !== 'http') return labels[attempt.result] ?? '失败'
  const reasons: Record<number, string> = {
    401: '上游认证失败',
    403: '上游拒绝访问',
    404: '模型或接口未找到',
    429: '上游限流',
  }
  const code = Number(attempt.http_status)
  return `HTTP ${code} · ${reasons[code] ?? '上游请求失败'}`
}

// 旧记录只有切换次数。全部候选都失败时，以实际尝试顺序识别切换，排除同目标重试。
export function switches(row: UsageEvent) {
  const attempts = attemptsFrom(row)
  const count = attempts.filter(
    (a, i) => i > 0 && (attempts[i - 1]?.provider !== a.provider || attempts[i - 1]?.model !== a.model),
  ).length
  return Math.max(row.fallbacks ?? 0, count)
}
