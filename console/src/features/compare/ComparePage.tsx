// ============================================================================
// 模型对比页（M3）：同一条消息并行发到最多三个目标（别名或
// 「别名::供应商::模型」锁定形式），结果并排卡片（FR-008）。
// 目标选择器数据来自 /v1/models；提交前校验（R-9）。
// ============================================================================

import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { chatOnce } from '../../api/chat'
import { api } from '../../api/client'
import { Icon, StatusTag } from '../../components/basics'
import { usePlaygroundKey } from '../../hooks/usePlaygroundKey'
import { fmtLatency } from '../../lib/format'

interface Target {
  id: string
  gateway_alias?: string
}

interface CompareResult {
  target: string
  status: 'loading' | 'done' | 'error'
  content?: string
  error?: string
  latencyMs?: number
  tokens?: number
  model?: string | null
}

export function ComparePage() {
  const { key, hasKey } = usePlaygroundKey()
  const [message, setMessage] = useState('')
  const [targets, setTargets] = useState<string[]>(['', '', ''])
  const [results, setResults] = useState<CompareResult[]>([])

  const models = useQuery({
    queryKey: ['models'],
    queryFn: () => api<{ data: Target[] }>('/v1/models'),
  })
  // 展开项（锁定形式）优先展示——对比场景的常态
  const options = (models.data?.data ?? []).map((m) => m.id)
  const validIds = new Set(options)

  function setTarget(i: number, value: string) {
    setTargets((prev) => prev.map((t, idx) => (idx === i ? value : t)))
  }

  async function run() {
    const chosen = targets.map((t) => t.trim()).filter(Boolean)
    // 提交前校验（R-9）：全部目标必须存在于 /v1/models 响应
    const invalid = chosen.filter((t) => !validIds.has(t))
    if (invalid.length) {
      setResults(invalid.map((t) => ({ target: t, status: 'error', error: '目标不存在（请从下拉选择或检查拼写）' })))
      return
    }
    if (!message.trim() || !chosen.length) return
    // 三路并行（Promise.allSettled——各自独立成败，FR-008）
    setResults(chosen.map((t) => ({ target: t, status: 'loading' })))
    await Promise.allSettled(
      chosen.map(async (target, i) => {
        try {
          const r = await chatOnce(key, {
            model: target,
            messages: [{ role: 'user', content: message }],
          })
          setResults((prev) =>
            prev.map((item, idx) =>
              idx === i
                ? { target, status: 'done', content: r.content, latencyMs: r.latencyMs, tokens: ((r.usage?.prompt_tokens ?? 0) + (r.usage?.completion_tokens ?? 0)) || undefined, model: r.model }
                : item,
            ),
          )
        } catch (err) {
          setResults((prev) =>
            prev.map((item, idx) =>
              idx === i ? { target, status: 'error', error: err instanceof Error ? err.message : '请求失败' } : item,
            ),
          )
        }
      }),
    )
  }

  const MOCK = import.meta.env.DEV && import.meta.env.VITE_API_MODE === 'mock'

  async function runMock() {
    const chosen = targets.map((t) => t.trim()).filter(Boolean)
    setResults(chosen.map((t) => ({ target: t, status: 'loading' })))
    await Promise.all(
      chosen.map(async (target, i) => {
        const delay = [600, 1100, 850][i % 3]!
        await new Promise((r) => setTimeout(r, delay))
        setResults((prev) =>
          prev.map((item, idx) =>
            idx === i
              ? { target, status: 'done', content: `（${target} 的模拟回复）订单在干线运输阶段出现延误。建议先确认承运商的签收节点。`, latencyMs: delay, tokens: 120 + i * 30, model: target }
              : item,
          ),
        )
      }),
    )
  }

  return (
    <>
      <div className="head">
        <div className="row title">
          <h1>模型对比</h1>
        </div>
        {!hasKey && <span className="tag warn">需先配置业务密钥（同在线调试）</span>}
      </div>

      <section className="box">
        <div className="boxhead">
          <h2>对比设置</h2>
          <small>同一消息并行发送，最多三个目标</small>
        </div>
        <div className="pad stack">
          <label className="field">
            测试消息
            <textarea rows={3} value={message} onChange={(e) => setMessage(e.target.value)} placeholder="例如：分析这单运单的异常原因" />
          </label>
          <div className="two" style={{ display: 'grid', gridTemplateColumns: 'repeat(3,1fr)', gap: 12 }}>
            {targets.map((t, i) => (
              <label className="field" key={i}>
                目标 {i + 1}
                <input
                  list="compare-targets"
                  value={t}
                  onChange={(e) => setTarget(i, e.target.value)}
                  placeholder="别名或 别名::供应商::模型"
                  spellCheck={false}
                />
              </label>
            ))}
          </div>
          <datalist id="compare-targets">
            {options.map((id) => (
              <option value={id} key={id} />
            ))}
          </datalist>
          <div className="actions">
            <button
              type="button"
              className="btn primary"
              disabled={!hasKey || !message.trim() || streaming()}
              onClick={() => (MOCK ? runMock() : run())}
            >
              <Icon name="play" />
              开始对比
            </button>
          </div>
        </div>
      </section>

      {results.length > 0 && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(280px,1fr))', gap: 16, marginTop: 16 }}>
          {results.map((r) => (
            <section className="box pad" key={r.target}>
              <div className="between">
                <strong className="mono small">{r.target}</strong>
                {r.status === 'done' && <StatusTag text="完成" tone="good" />}
                {r.status === 'loading' && <StatusTag text="请求中…" tone="warn" />}
                {r.status === 'error' && <StatusTag text="失败" tone="bad" />}
              </div>
              {r.status === 'loading' ? (
                <p className="muted" style={{ marginTop: 16 }}>请求中…</p>
              ) : r.status === 'error' ? (
                <p className="bad" style={{ marginTop: 16 }}>⚠ {r.error}</p>
              ) : (
                <>
                  <p style={{ marginTop: 16 }}>{r.content}</p>
                  <hr />
                  <div className="between small">
                    <span>
                      {fmtLatency(r.latencyMs ?? 0)} · {r.tokens ?? '—'} tokens
                    </span>
                    <span className="mono small">{r.model ?? '—'}</span>
                  </div>
                </>
              )}
            </section>
          ))}
        </div>
      )}
    </>
  )

  function streaming() {
    return results.some((r) => r.status === 'loading')
  }
}
