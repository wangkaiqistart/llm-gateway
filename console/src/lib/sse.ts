export interface SseCallbacks {
  onRaw?: (text: string) => void
  onDelta: (text: string) => void
  onDone: (usage: SseUsage | null, model?: string) => void
  onError: (err: unknown) => void
}

export interface SseUsage {
  prompt_tokens?: number
  completion_tokens?: number
  total_tokens?: number
}

interface Chunk {
  error?: { message?: string } | string
  model?: string
  choices?: { delta?: { content?: string } }[]
  usage?: SseUsage
}

// HTTP 200 只表示流已建立。网关可能先发 error 再发 [DONE]，只允许一次终态回调。
export async function parseSseStream(res: Response, cb: SseCallbacks): Promise<void> {
  if (!res.body) return cb.onError(new Error('响应没有可读流'))
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let usage: SseUsage | null = null
  let model: string | undefined
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) throw new Error('连接提前关闭，未收到结束标记')
      const decoded = decoder.decode(value, { stream: true })
      cb.onRaw?.(decoded)
      buffer += decoded
      const frames = buffer.split(/\r?\n\r?\n/)
      buffer = frames.pop() ?? ''
      for (const frame of frames) {
        const lines = frame.split(/\r?\n/)
        const payload = lines
          .filter((line) => line.startsWith('data:'))
          .map((line) => line.slice(5).trimStart())
          .join('\n')
          .trim()
        const failed = lines.some((line) => /^event:\s*error\s*$/.test(line))
        if (!payload && !failed) continue
        if (payload === '[DONE]' && !failed) return cb.onDone(usage, model)
        let chunk: Chunk
        try {
          chunk = JSON.parse(payload)
        } catch {
          throw new Error(failed ? payload || '网关流式请求失败' : '流式响应格式错误')
        }
        if (chunk.error || failed) {
          const error = chunk.error
          throw new Error((typeof error === 'string' ? error : error?.message) || '网关流式请求失败')
        }
        const text = chunk.choices?.[0]?.delta?.content
        if (text) cb.onDelta(text)
        if (chunk.usage) usage = chunk.usage
        if (chunk.model) model = chunk.model
      }
    }
  } catch (err) {
    cb.onError(err)
  } finally {
    reader.releaseLock()
  }
}
