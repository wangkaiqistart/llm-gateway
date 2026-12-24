// ============================================================================
// 业务调用通道（Playground / 模型对比共用）：
// - streamChat：SSE 流式（业务密钥走 Authorization 头，不用 admin Cookie——
//   admin 会话与业务调用分离，specs/003 R-7）
// - chatOnce：非流式一次性调用（模型对比用；响应自带 usage 与模型字段）
// 注意：这两个函数绕过 api() 封装（SSE 不是 JSON、且鉴权通道不同），
// 但生产同源 / dev proxy 下路径不变。
// ============================================================================

import { parseSseStream, type SseUsage } from '../lib/sse'

export interface ChatMessage {
  role: 'user' | 'assistant' | 'system'
  content: string
}

export interface ChatOptions {
  model: string
  messages: ChatMessage[]
  temperature?: number
  top_p?: number
  max_tokens?: number
  /** Prompt 模板引用（网关私有字段，转发前被网关剥离注入） */
  gatewayPrompt?: { id: string; version?: number; variables?: Record<string, string> }
}

export function chatBody({ gatewayPrompt, ...params }: ChatOptions, stream: boolean) {
  return JSON.stringify({
    ...params,
    stream,
    ...(stream ? { stream_options: { include_usage: true } } : {}),
    ...(gatewayPrompt ? { gateway_prompt: gatewayPrompt } : {}),
  })
}

export interface StreamCallbacks {
  onRaw?: (text: string) => void
  onStart: (requestId: string) => void
  onDelta: (text: string) => void
  onDone: (info: { usage: SseUsage | null; requestId: string | null; model?: string }) => void
  onError: (message: string) => void
}

/** 流式对话：逐字回调 + 完成时回传用量与请求 ID（供路由/耗时回显） */
export async function streamChat(
  key: string,
  opts: ChatOptions,
  cb: StreamCallbacks,
  signal: AbortSignal,
): Promise<void> {
  let res: Response
  try {
    res = await fetch('/v1/chat/completions', {
      method: 'POST',
      signal,
      credentials: 'omit',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${key}`,
      },
      body: chatBody(opts, true),
    })
  } catch {
    cb.onError('无法连接网关，请确认服务已启动')
    return
  }
  const requestId = res.headers.get('X-Request-ID')
  if (requestId) cb.onStart(requestId)
  if (!res.ok) {
    // 上游/网关错误：错误体是 OpenAI 风格 JSON
    let message = `请求失败（HTTP ${res.status}）`
    const raw = await res.text()
    cb.onRaw?.(raw)
    try {
      const body = JSON.parse(raw) as { error?: { message?: string } }
      if (body.error?.message) message = body.error.message
    } catch {
      // 保持默认文案
    }
    cb.onError(message)
    return
  }
  await parseSseStream(res, {
    onRaw: cb.onRaw,
    onDelta: cb.onDelta,
    onDone: (usage, model) => cb.onDone({ usage, requestId, model }),
    onError: (err) => cb.onError(err instanceof Error ? err.message : '流式连接中断'),
  })
}

export interface ChatOnceResult {
  content: string
  usage: SseUsage | null
  model: string | null
  latencyMs: number
  requestId?: string
}

/** 非流式一次性调用（模型对比）：返回内容/用量/命中模型/耗时 */
export async function chatOnce(
  key: string,
  opts: ChatOptions,
  signal?: AbortSignal,
  onRaw?: (raw: string, id?: string) => void,
): Promise<ChatOnceResult> {
  const t0 = performance.now()
  const res = await fetch('/v1/chat/completions', {
    method: 'POST',
    signal,
    credentials: 'omit',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${key}`,
    },
    body: chatBody(opts, false),
  })
  const requestId = res.headers.get('X-Request-ID') ?? undefined
  const raw = await res.text()
  onRaw?.(raw, requestId)
  const latencyMs = Math.round(performance.now() - t0)
  if (!res.ok) {
    let message = `HTTP ${res.status}`
    try {
      const body = JSON.parse(raw) as { error?: { message?: string } }
      if (body.error?.message) message = body.error.message
    } catch {
      // 保持默认
    }
    throw new Error(message)
  }
  const body = JSON.parse(raw) as {
    model?: string
    usage?: SseUsage
    choices?: { message?: { content?: string } }[]
  }
  const content = body?.choices?.[0]?.message?.content
  if (typeof content !== 'string') throw new Error('响应缺少消息正文，请查看原始响应')
  return {
    content,
    usage: body.usage ?? null,
    model: body.model ?? null,
    requestId,
    latencyMs,
  }
}
