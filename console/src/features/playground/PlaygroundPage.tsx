import { useSearchParams } from 'react-router'
import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { chatBody, chatOnce, streamChat, type ChatMessage } from '../../api/chat'
import { listPrompts, renderPrompt } from '../../api/prompts'
import { api } from '../../api/client'
import { promptsKey } from '../../api/keys'
import { clearPlaygroundKey, usePlaygroundKey } from '../../hooks/usePlaygroundKey'
import { Icon } from '../../components/basics'
import { QueryPanel } from '../../components/widgets'
import { extractVariables } from '../../lib/prompt'
import { RequestInfo, type RequestMeta } from './RequestInfo'
import { MarkdownAnswer } from '../../components/MarkdownAnswer'
import './playground.css'

import { useConversations, type Answer } from './history'
import { Inspector } from './Inspector'

const MOCK = import.meta.env.DEV && import.meta.env.VITE_API_MODE === 'mock'

export function PlaygroundPage() {
  const { key, setKey, hasKey } = usePlaygroundKey()
  const [streaming, setStreaming] = useState(false)
  const { conversation, items, patch, setTurns, create, select, remove, unsaved } = useConversations(streaming)
  const { selected, promptId, values, temperature, turns, draft, system, topP, maxTokens, stream } = conversation
  const [params, setParams] = useSearchParams()
  const requested = params.get('model')
  const opened = useRef(false)
  useEffect(() => {
    if (!requested || opened.current) return
    opened.current = true
    create(requested)
    setParams({}, { replace: true })
  }, [requested, create, setParams])
  const [inspect, setInspect] = useState<Answer>()
  const validLimit = !maxTokens || (Number.isSafeInteger(Number(maxTokens)) && Number(maxTokens) > 0)
  const threadRef = useRef<HTMLDivElement>(null)
  const active = useRef<AbortController | null>(null)
  useEffect(
    () => () => {
      active.current?.abort()
      active.current = null
    },
    [],
  )
  useEffect(() => {
    const el = threadRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [turns])

  const models = useQuery({
    queryKey: ['models'],
    queryFn: () =>
      api<{
        default_model?: string
        data: {
          id: string
          api?: string[]
          gateway_alias?: string
          capabilities?: string[] | null
          max_output_tokens?: number | null
          context_window?: number | null
        }[]
      }>('/v1/models'),
    retry: 1,
  })
  const prompts = useQuery({ queryKey: promptsKey, queryFn: listPrompts, retry: 1 })
  const aliases = (models.data?.data ?? [])
    .filter((m) => !m.api || m.api.includes('chat'))
    .map((m) => m.id)
    .filter((id) => !id.includes('::') || id === selected)
  const preferred = models.data?.default_model ?? 'smart'
  const model = selected || (aliases.includes(preferred) ? preferred : aliases[0])
  // 以符合当前接口和输出限制的候选为准，避免默认采样参数排除所有目标。
  const targets = (models.data?.data ?? []).filter(
    (t) => (t.gateway_alias === model || t.id === model) && t.id.includes('::') && t.api?.includes('chat'),
  )
  const sized = targets.filter(
    (t) => !maxTokens || Number(maxTokens) <= (t.max_output_tokens ?? t.context_window ?? Infinity),
  )
  const tooLarge = targets.length > 0 && !sized.length
  const supports = (t: (typeof targets)[number], k: string) => t.capabilities == null || t.capabilities.includes(k)
  const streamAvailable = !targets.length || sized.some((t) => supports(t, 'stream'))
  const useStream = stream && streamAvailable
  const eligible = sized.filter((t) => !useStream || supports(t, 'stream'))
  const useTemperature = !targets.length || eligible.some((t) => supports(t, 'temperature'))
  const useTopP =
    !targets.length ||
    eligible.some((t) => supports(t, 'top_p') && (!useTemperature || supports(t, 'temperature')))
  const templates = (prompts.data ?? []).filter((p) => p.is_active && !p.archived)
  const template = templates.find((p) => p.id === promptId)
  const names = extractVariables(template?.content ?? '')
  const variables = Object.fromEntries(
    names.map((name) => [name, Object.hasOwn(values, name) ? values[name]! : '']),
  )
  const missing = names.some((name) => !variables[name]?.trim())
  const preview = useMutation({
    mutationFn: (ref: { id: string; version: number; variables: Record<string, string> }) =>
      renderPrompt(ref.id, { version: ref.version, variables: ref.variables }),
  })
  const prompt = template ? { id: template.id, version: template.version, variables } : undefined
  const ready =
    validLimit &&
    !tooLarge &&
    hasKey &&
    !!model &&
    aliases.includes(model) &&
    models.isSuccess &&
    (!promptId || (prompts.isSuccess && !!prompt && !missing && !preview.isPending && !preview.isError))

  async function send(question: string, regenerate = false) {
    if (!ready || !model || active.current || !question.trim()) return
    const before = regenerate ? turns.slice(0, -1) : turns
    // 失败或停止的整轮都不进入后续上下文，重试不重复用户消息。
    const messages: ChatMessage[] = []
    if (system.trim()) messages.push({ role: 'system', content: system })
    for (const turn of before.filter((t) => !t.error && !t.stopped).slice(-9)) {
      messages.push({ role: 'user', content: turn.question }, { role: 'assistant', content: turn.content })
    }
    messages.push({ role: 'user', content: question })
    const controller = new AbortController()
    active.current = controller
    const start = performance.now()
    let requestId: string | undefined
    const opts = {
      model,
      messages,
      temperature: useTemperature ? temperature : undefined,
      top_p: useTopP ? topP : undefined,
      max_tokens: maxTokens ? Number(maxTokens) : undefined,
      gatewayPrompt: prompt,
    }
    let raw = ''
    setTurns([...before, { question, content: '', request: chatBody(opts, useStream) }])
    setStreaming(true)
    if (!regenerate) patch({ draft: '' })

    function update(change: (turn: Answer) => Answer) {
      if (active.current !== controller) return
      setTurns((prev) => prev.map((turn, index) => (index === prev.length - 1 ? change(turn) : turn)))
    }
    const delta = (text: string) => update((turn) => ({ ...turn, content: turn.content + text }))
    const finish = (result: Partial<Answer>, info: Partial<RequestMeta> = {}) => {
      update((turn) => ({
        ...turn,
        ...result,
        raw,
        meta: { alias: model, elapsed: performance.now() - start, requestId, ...info },
      }))
      if (active.current === controller) {
        active.current = null
        setStreaming(false)
      }
    }
    const fail = (message: string) => finish(controller.signal.aborted ? { stopped: true } : { error: message })
    try {
      if (MOCK) {
        const reply = '这是网关演示响应。请求模型为 ' + model + '。'
        if (!useStream) {
          raw = JSON.stringify({ model, choices: [{ message: { content: reply } }] })
          return finish({ content: reply }, { usage: { total_tokens: reply.length } })
        }
        for (const ch of reply) {
          raw += 'data: ' + JSON.stringify({ choices: [{ delta: { content: ch } }] }) + '\n\n'
          await new Promise((resolve) => setTimeout(resolve, 50))
          if (controller.signal.aborted) return fail('')
          delta(ch)
        }
        raw += 'data: [DONE]\n\n'
        return finish({}, { usage: { total_tokens: reply.length } })
      }
      if (!useStream) {
        const res = await chatOnce(key.trim(), opts, controller.signal, (text, id) => {
          raw = text
          requestId = id
        })
        return controller.signal.aborted
          ? fail('')
          : finish({ content: res.content }, { model: res.model ?? undefined, usage: res.usage })
      }
      await streamChat(
        key.trim(),
        opts,
        {
          onRaw: (text) => {
            raw += text
          },
          onStart: (id) => {
            requestId = id
          },
          onDelta: delta,
          onDone: (info) =>
            controller.signal.aborted ? fail('') : finish({}, { model: info.model, usage: info.usage }),
          onError: fail,
        },
        controller.signal,
      )
    } catch (err) {
      fail(err instanceof Error ? err.message : '请求失败')
    }
  }

  return (
    <>
      <div className="head">
        <h1>在线调试</h1>
        {!hasKey && <span className="tag warn">请先配置业务密钥</span>}
      </div>
      {inspect?.request && (
        <Inspector request={inspect.request} raw={inspect.raw} close={() => setInspect(undefined)} />
      )}
      <div className="sessionBar">
        <select
          aria-label="历史会话"
          disabled={streaming}
          value={conversation.id}
          onChange={(e) => {
            preview.reset()
            select(e.target.value)
          }}
        >
          {items.map((c, i) => (
            <option key={c.id} value={c.id}>
              {c.title.trim() || c.turns[0]?.question.slice(0, 30) || '新会话 ' + (items.length - i)}
            </option>
          ))}
        </select>
        <input
          aria-label="会话名称"
          disabled={streaming}
          placeholder="重命名会话"
          maxLength={60}
          value={conversation.title}
          onChange={(e) => patch({ title: e.target.value })}
        />
        <button
          className="btn"
          disabled={streaming}
          onClick={() => {
            preview.reset()
            create()
          }}
        >
          新建会话
        </button>
        <button
          className="link bad"
          disabled={streaming}
          onClick={() => {
            if (window.confirm('删除当前会话和全部报文？')) {
              preview.reset()
              remove()
            }
          }}
        >
          删除会话
        </button>
        <small className={unsaved ? 'warn' : ''}>
          {unsaved ? '存储空间不足或不可用，刷新将丢失会话' : '对话和报文仅保存在当前标签页，退出登录即清除'}
        </small>
      </div>
      <div className="split playground">
        <section className="box chat">
          <div className="boxhead">
            <div className="row">
              <Icon name="square-terminal" />
              <h2>对话</h2>
            </div>
            {turns.length > 0 && (
              <button type="button" className="btn" disabled={streaming} onClick={() => setTurns([])}>
                清空
              </button>
            )}
          </div>
          <div className="thread" ref={threadRef}>
            {!turns.length && <div className="empty">输入消息开始调试</div>}
            {turns.map((turn, i) => (
              <div key={i} className="playTurn">
                <div className="bubble user">{turn.question}</div>
                <div className="bubble">
                  {turn.content ? <MarkdownAnswer text={turn.content} /> : !turn.meta ? '…' : ''}
                  {turn.error && (
                    <div role="alert" className="bad">
                      {turn.error}
                    </div>
                  )}
                  {turn.stopped && <div className="warn">已停止生成</div>}
                  {turn.meta && <RequestInfo meta={turn.meta} />}
                  {turn.meta && turn.request && (
                    <button className="link" style={{ marginRight: 16 }} onClick={() => setInspect(turn)}>
                      查看报文与代码
                    </button>
                  )}
                  {!streaming && i === turns.length - 1 && (
                    <button className="link" disabled={!ready} onClick={() => void send(turn.question, true)}>
                      <Icon name="rotate-ccw" />
                      重新生成
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
          <form
            className="compose"
            onSubmit={(e) => {
              e.preventDefault()
              void send(draft.trim())
            }}
          >
            <textarea
              name="msg"
              aria-label="消息"
              rows={3}
              value={draft}
              onChange={(e) => patch({ draft: e.target.value })}
              placeholder={hasKey ? 'Enter 发送，Shift + Enter 换行' : '请先配置业务密钥'}
              disabled={!hasKey || streaming}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault()
                  e.currentTarget.form?.requestSubmit()
                }
              }}
            />
            {streaming ? (
              <button key="stop" type="button" className="btn" onClick={() => active.current?.abort()}>
                停止生成
              </button>
            ) : (
              <button key="send" type="submit" className="btn primary" disabled={!ready || !draft.trim()}>
                发送
              </button>
            )}
          </form>
        </section>

        <section className="box settings pad stack">
          <h2>请求设置</h2>
          <div className="stack">
            <label className="field">
              业务密钥（调用方）
              <input
                type="password"
                value={key}
                onChange={(e) => setKey(e.target.value)}
                disabled={streaming}
                autoComplete="off"
                placeholder="sk-…"
                spellCheck={false}
              />
            </label>
            <div className="between">
              <small>仅当前标签页，退出即清除</small>
              {key && (
                <button className="link" disabled={streaming} onClick={clearPlaygroundKey}>
                  清除密钥
                </button>
              )}
            </div>
          </div>
          <QueryPanel query={models}>
            <label className="field">
              模型别名
              <select
                value={model ?? ''}
                disabled={streaming}
                onChange={(e) => patch({ selected: e.target.value })}
              >
                {(!model || !aliases.includes(model)) && (
                  <option value={model ?? ''}>暂无可用选项，请重新选择</option>
                )}
                {aliases.map((id) => (
                  <option key={id} value={id}>
                    {id}
                  </option>
                ))}
              </select>
            </label>
          </QueryPanel>
          <label className="field">
            System Prompt
            <textarea
              rows={3}
              placeholder="可选，作为首条系统消息"
              value={system}
              disabled={streaming}
              onChange={(e) => patch({ system: e.target.value })}
            />
          </label>
          <QueryPanel query={prompts}>
            <label className="field">
              Prompt 模板（可选）
              <select
                value={promptId}
                disabled={streaming}
                onChange={(e) => {
                  patch({ promptId: e.target.value, values: {} })
                  preview.reset()
                }}
              >
                <option value="">不使用模板</option>
                {promptId && !template && <option value={promptId}>模板已失效，请重新选择</option>}
                {templates.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.id} · v{p.version}
                  </option>
                ))}
              </select>
            </label>
            {prompt && (
              <>
                {names.map((name) => (
                  <label key={name} className="field">
                    {name}
                    <input
                      required
                      disabled={streaming}
                      value={variables[name]}
                      onChange={(e) => {
                        patch({ values: { ...values, [name]: e.target.value } })
                        preview.reset()
                      }}
                    />
                  </label>
                ))}
                {missing && <small>请填写所有模板变量后再发送</small>}
                <button
                  className="btn"
                  disabled={missing || streaming || preview.isPending}
                  onClick={() => preview.mutate(prompt)}
                >
                  {preview.isPending ? '渲染中…' : '预览提示词'}
                </button>
                {preview.isError && (
                  <div role="alert" className="bad">
                    {preview.error.message}
                  </div>
                )}
                {preview.data?.version === prompt.version && <pre>{preview.data.content}</pre>}
              </>
            )}
          </QueryPanel>
          <label className="field">
            Temperature {temperature.toFixed(1)}
            <input
              type="range"
              min={0}
              max={2}
              step={0.1}
              value={temperature}
              disabled={streaming || !useTemperature}
              onChange={(e) => patch({ temperature: Number(e.target.value) })}
            />
          </label>
          <label className="field">
            Top P {topP.toFixed(2)}
            <input
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={topP}
              disabled={streaming || !useTopP}
              onChange={(e) => patch({ topP: Number(e.target.value) })}
            />
          </label>
          <label className="field">
            最大输出 Token
            <input
              type="number"
              min={1}
              step={1}
              value={maxTokens}
              placeholder="使用模型默认值"
              disabled={streaming}
              onChange={(e) => patch({ maxTokens: e.target.value })}
            />
          </label>
          {tooLarge && <small className="bad">超过所有候选模型的最大输出限制</small>}
          {!tooLarge && (!useTemperature || !useTopP || !streamAvailable) && (
            <small>当前候选模型不支持的参数已禁用，不会随请求发送。</small>
          )}
          {!validLimit && <small className="bad">请输入正整数</small>}
          <label className="row">
            <input
              type="checkbox"
              checked={useStream}
              disabled={streaming || !streamAvailable}
              onChange={(e) => patch({ stream: e.target.checked })}
            />
            流式输出
          </label>
        </section>
      </div>
    </>
  )
}
