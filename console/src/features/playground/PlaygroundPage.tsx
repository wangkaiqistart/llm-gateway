// ============================================================================
// 在线调试 Playground（M3）：SSE 流式对话 + 参数面板 + 业务密钥会话内存。
// 布局复用原型 .chat/.thread/.bubble/.compose/.split 样式。
// 完成后小字回显命中模型 / Token / 耗时（FR-007）。
// mock 模式：模拟逐字输出（50ms/字）。
// ============================================================================

import { useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { streamChat, type ChatMessage } from '../../api/chat'
import { listPrompts } from '../../api/prompts'
import { api } from '../../api/client'
import { promptsKey } from '../../api/keys'
import { usePlaygroundKey } from '../../hooks/usePlaygroundKey'
import { Icon } from '../../components/basics'
import { fmtLatency } from '../../lib/format'

interface Turn extends ChatMessage {
  /** 完成后的回显信息 */
  meta?: { model?: string; tokens?: number; latency?: number }
  error?: string
}

interface ModelEntry {
  id: string
  gateway_alias?: string
}

const MOCK = import.meta.env.DEV && import.meta.env.VITE_API_MODE === 'mock'

export function PlaygroundPage() {
  const { key, setKey, hasKey } = usePlaygroundKey()
  const [model, setModel] = useState('smart')
  const [promptId, setPromptId] = useState('')
  const [temperature, setTemperature] = useState(0.7)
  const [turns, setTurns] = useState<Turn[]>([])
  const [streaming, setStreaming] = useState(false)
  const threadRef = useRef<HTMLDivElement>(null)

  const models = useQuery({
    queryKey: ['models'],
    queryFn: () => api<{ data: ModelEntry[] }>('/v1/models'),
  })
  const prompts = useQuery({ queryKey: promptsKey, queryFn: listPrompts })

  const aliasOptions = (models.data?.data ?? []).filter((m) => !m.id.includes('::'))

  function appendTurn(turn: Turn) {
    setTurns((prev) => [...prev, turn])
    requestAnimationFrame(() => {
      threadRef.current?.scrollTo({ top: threadRef.current.scrollHeight })
    })
  }

  function patchLastTurn(patch: Partial<Turn>) {
    setTurns((prev) => prev.map((t, i) => (i === prev.length - 1 ? { ...t, ...patch } : t)))
  }

  function appendDelta(text: string) {
    setTurns((prev) =>
      prev.map((t, i) => (i === prev.length - 1 && t.role === 'assistant' ? { ...t, content: t.content + text } : t)),
    )
  }

  async function send(text: string) {
    if (!hasKey || streaming || !text.trim()) return
    const history: ChatMessage[] = [...turns.filter((t) => !t.error).map(({ role, content }) => ({ role, content })), { role: 'user' as const, content: text }]
    appendTurn({ role: 'user', content: text })
    appendTurn({ role: 'assistant', content: '' })
    setStreaming(true)
    const t0 = performance.now()

    if (MOCK) {
      // mock：模拟逐字输出（50ms/字）
      const reply = `这是网关演示响应。请求将按 ${model} 路由发送${promptId ? `，并注入模板 ${promptId}` : ''}。正式接入后这里显示真实模型的流式回复。`
      for (const ch of reply) {
        await new Promise((r) => setTimeout(r, 50))
        appendDelta(ch)
      }
      patchLastTurn({ meta: { model, tokens: reply.length, latency: Math.round(performance.now() - t0) } })
      setStreaming(false)
      return
    }

    await streamChat(
      key,
      {
        model,
        messages: history.slice(-20),
        temperature,
        ...(promptId ? { gatewayPrompt: { id: promptId } } : {}),
      },
      {
        onDelta: appendDelta,
        onDone: ({ usage }) => {
          patchLastTurn({
            meta: {
              model,
              tokens: usage?.total_tokens,
              latency: Math.round(performance.now() - t0),
            },
          })
          setStreaming(false)
        },
        onError: (message) => {
          patchLastTurn({ error: message })
          setStreaming(false)
        },
      },
    )
  }

  return (
    <>
      <div className="head">
        <div className="row title">
          <h1>在线调试</h1>
        </div>
        {!hasKey && <span className="tag warn">先在右侧配置业务密钥</span>}
      </div>

      <div className="split">
        <section className="box chat">
          <div className="boxhead">
            <div className="row">
              <span className="modelmark" style={{ background: 'var(--soft)', color: 'var(--blue)' }}>
                <Icon name="square-terminal" />
              </span>
              <h2>对话</h2>
            </div>
            {turns.length > 0 && (
              <button type="button" className="btn" onClick={() => setTurns([])}>
                <Icon name="rotate-ccw" />
                清空
              </button>
            )}
          </div>
          <div className="thread" ref={threadRef}>
            {turns.length === 0 ? (
              <div className="empty" style={{ margin: 'auto' }}>输入消息开始调试（真实请求经网关路由）</div>
            ) : (
              turns.map((t, i) => (
                <div key={i} className={`bubble ${t.role === 'user' ? 'user' : ''}`}>
                  {t.role === 'user' ? t.content : t.error ? <span className="bad">⚠ {t.error}</span> : t.content || (streaming && i === turns.length - 1 ? '…' : '')}
                  {t.meta && (
                    <div className="small muted" style={{ marginTop: 8 }}>
                      {t.meta.model} · {t.meta.tokens != null ? `${t.meta.tokens} tokens · ` : ''}
                      {fmtLatency(t.meta.latency ?? 0)}
                    </div>
                  )}
                </div>
              ))
            )}
          </div>
          <form
            className="compose"
            onSubmit={(e) => {
              e.preventDefault()
              const el = (e.currentTarget.elements.namedItem('msg') as HTMLTextAreaElement | null)
              const text = el?.value.trim() ?? ''
              if (!text) return
              if (el) el.value = ''
              void send(text)
            }}
          >
            <textarea
              name="msg"
              rows={3}
              placeholder={hasKey ? '输入消息，Enter 发送' : '请先在右侧配置业务密钥'}
              disabled={!hasKey || streaming}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault()
                  e.currentTarget.form?.requestSubmit()
                }
              }}
            />
            <button type="submit" className="icon" title="发送" aria-label="发送" disabled={!hasKey || streaming}>
              <Icon name="send-horizontal" />
            </button>
          </form>
        </section>

        <section className="box settings pad stack">
          <h2>请求设置</h2>
          <label className="field">
            业务密钥（调用方）
            <input
              type="password"
              value={key}
              onChange={(e) => setKey(e.target.value)}
              placeholder="sk-… / test-key"
              spellCheck={false}
            />
            <small className="muted">仅存于本浏览器会话（sessionStorage），关闭标签页即消失</small>
          </label>
          <label className="field">
            模型别名
            <select value={model} onChange={(e) => setModel(e.target.value)}>
              {(aliasOptions.length ? aliasOptions : [{ id: 'smart' }]).map((m) => (
                <option value={m.id} key={m.id}>{m.id}</option>
              ))}
            </select>
          </label>
          <label className="field">
            Prompt 模板（可选）
            <select value={promptId} onChange={(e) => setPromptId(e.target.value)}>
              <option value="">不使用模板</option>
              {[...new Set((prompts.data ?? []).map((p) => p.id))].map((id) => (
                <option value={id} key={id}>{id}</option>
              ))}
            </select>
          </label>
          <label className="field">
            Temperature {temperature.toFixed(1)}
            <input
              type="range"
              min={0}
              max={2}
              step={0.1}
              value={temperature}
              onChange={(e) => setTemperature(Number(e.target.value))}
            />
          </label>
        </section>
      </div>
    </>
  )
}
