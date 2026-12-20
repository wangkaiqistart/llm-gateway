// ============================================================================
// SSE 流式解析：fetch + ReadableStream 手动分帧（R-7）。
// 后端是标准 OpenAI chunk 流（app/services/gateway.py 的 stream 输出）：
//   data: {"choices":[{"delta":{"content":"..."}}], ...}\n\n
//   data: [DONE]\n\n
// EventSource 不可用的原因：不支持 POST 与自定义 Authorization 头。
// ============================================================================

export interface SseCallbacks {
  /** 每收到一个增量文本片段（可能为空字符串——角色帧等） */
  onDelta: (text: string) => void
  /** 流正常结束（[DONE] 或连接关闭）；usage 为末帧的用量（可能缺失） */
  onDone: (usage: SseUsage | null) => void
  /** 网络层错误（连接中断等） */
  onError: (err: unknown) => void
}

export interface SseUsage {
  prompt_tokens?: number
  completion_tokens?: number
  total_tokens?: number
}

/** 消费一个 SSE Response：分帧 → 解析 data 行 → 回调 */
export async function parseSseStream(res: Response, cb: SseCallbacks): Promise<void> {
  if (!res.body) {
    cb.onError(new Error('响应没有可读流'))
    return
  }
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let lastUsage: SseUsage | null = null
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      // SSE 以空行分帧；跨 chunk 的帧留在 buffer 里拼完整
      const frames = buffer.split('\n\n')
      buffer = frames.pop() ?? ''
      for (const frame of frames) {
        for (const line of frame.split('\n')) {
          if (!line.startsWith('data:')) continue
          const payload = line.slice(5).trim()
          if (payload === '[DONE]') {
            cb.onDone(lastUsage)
            return
          }
          try {
            const chunk = JSON.parse(payload) as {
              choices?: { delta?: { content?: string } }[]
              usage?: SseUsage
            }
            const text = chunk.choices?.[0]?.delta?.content
            if (text) cb.onDelta(text)
            if (chunk.usage) lastUsage = chunk.usage
          } catch {
            // 非 JSON 的 data 行（keep-alive 注释等）忽略
          }
        }
      }
    }
    // 连接正常关闭但没有 [DONE]：视为完成
    cb.onDone(lastUsage)
  } catch (err) {
    cb.onError(err)
  }
}
