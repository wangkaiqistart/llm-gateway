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
  /** Prompt 模板引用（网关私有字段，转发前被网关剥离注入） */
  gatewayPrompt?: { id: string; variables?: Record<string, string> }
}

export interface StreamCallbacks {
  onDelta: (text: string) => void
  onDone: (info: { usage: SseUsage | null; requestId: string | null; model?: string }) => void
  onError: (message: string) => void
}

/** 流式对话：逐字回调 + 完成时回传用量与请求 ID（供路由/耗时回显） */
export async function streamChat(key: string, opts: ChatOptions, cb: StreamCallbacks): Promise<void> {
  let res: Response
  try {
    res = await fetch('/v1/chat/completions', {
      method: 'POST',
      credentials: 'include',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${key}`,
      },
      body: JSON.stringify({
        model: opts.model,
        messages: opts.messages,
        temperature: opts.temperature,
        stream: true,
        ...(opts.gatewayPrompt ? { gateway_prompt: opts.gatewayPrompt } : {}),
      }),
    })
  } catch {
    cb.onError('无法连接网关，请确认服务已启动')
    return
  }
  if (!res.ok) {
    // 上游/网关错误：错误体是 OpenAI 风格 JSON
    let message = `请求失败（HTTP ${res.status}）`
    try {
      const body = (await res.json()) as { error?: { message?: string } }
      if (body.error?.message) message = body.error.message
    } catch {
      // 保持默认文案
    }
    cb.onError(message)
    return
  }
  const requestId = res.headers.get('X-Request-ID')
  let model: string | undefined
  await parseSseStream(res, {
    onDelta: cb.onDelta,
    onDone: (usage) => cb.onDone({ usage, requestId, model }),
    onError: () => cb.onError('流式连接中断'),
  })
  // 注：完整 model 字段在首帧 chunk.model，此处从简——路由结果以 requestId 查用量记录为准
}

export interface ChatOnceResult {
  content: string
  usage: { prompt_tokens?: number; completion_tokens?: number } | null
  model: string | null
  latencyMs: number
}

/** 非流式一次性调用（模型对比）：返回内容/用量/命中模型/耗时 */
export async function chatOnce(key: string, opts: ChatOptions): Promise<ChatOnceResult> {
  const t0 = performance.now()
  const res = await fetch('/v1/chat/completions', {
    method: 'POST',
    credentials: 'include',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${key}`,
    },
    body: JSON.stringify({
      model: opts.model,
      messages: opts.messages,
      temperature: opts.temperature,
      ...(opts.gatewayPrompt ? { gateway_prompt: opts.gatewayPrompt } : {}),
    }),
  })
  const latencyMs = Math.round(performance.now() - t0)
  if (!res.ok) {
    let message = `HTTP ${res.status}`
    try {
      const body = (await res.json()) as { error?: { message?: string } }
      if (body.error?.message) message = body.error.message
    } catch {
      // 保持默认
    }
    throw new Error(message)
  }
  const body = (await res.json()) as {
    model?: string
    usage?: { prompt_tokens?: number; completion_tokens?: number }
    choices?: { message?: { content?: string } }[]
  }
  return {
    content: body.choices?.[0]?.message?.content ?? '',
    usage: body.usage ?? null,
    model: body.model ?? null,
    latencyMs,
  }
}
