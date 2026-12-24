import { useState } from 'react'
import { api } from '../../api/client'
import type { Runtime } from './RuntimePage'

type Props = { draft: Runtime; update: (edit: (d: Runtime) => void) => void }
type Provider = Runtime['providers'][string]
export type Model = {
  enabled: boolean
  api: string
  capabilities: string[] | null
  context_window: number | null
  max_output_tokens: number | null
  price: Runtime['pricing'][string] | null
}
const tags: Record<string, string> = {
  stream: '流式',
  tools: '工具调用',
  vision: '视觉',
  structured: '结构化输出',
  temperature: 'Temperature',
  top_p: 'Top P',
}
export function describe(caps: string[] | null) {
  return caps === null ? '未限制' : caps.map((k) => tags[k]).join(' · ') || '仅基础文本'
}
export function validName(id: string) {
  return !!id && !id.includes('::') && !Object.hasOwn(Object.prototype, id)
}
function blankModel(): Model {
  return {
    enabled: true,
    api: 'chat',
    capabilities: null,
    context_window: null,
    max_output_tokens: null,
    price: null,
  }
}

type ProviderProps = Props & {
  saved: Runtime
  secrets: Record<string, string>
  setSecret: (name: string, value: string) => void
}
export function ProviderEditor(props: ProviderProps) {
  const [id, setId] = useState('')
  const name = id.trim()
  const { draft, update } = props
  return (
    <>
      <div className="row wrap">
        <input
          aria-label="新供应商名称"
          value={id}
          placeholder="供应商标识，例如 openai-cn"
          onChange={(e) => setId(e.target.value)}
        />
        <button
          className="btn"
          disabled={!validName(name) || name.includes('/') || Object.hasOwn(draft.providers, name)}
          onClick={() => {
            update((d) => {
              d.providers[name] = {
                enabled: true,
                base_url: '',
                credential: 'replace',
                timeout_seconds: 120,
                connect_timeout_seconds: 10,
              }
              d.catalog[name] = {}
            })
            setId('')
          }}
        >
          新增供应商
        </button>
      </div>
      <small>新增地址使用公网 HTTPS。连接测试仅请求模型目录，不进行推理。内网服务请在部署文件中配置。</small>
      {Object.entries(draft.providers).map(([k, p]) => (
        <Connection key={k} {...props} name={k} p={p} />
      ))}
    </>
  )
}

function Connection({
  draft,
  update,
  saved,
  secrets,
  setSecret,
  name,
  p,
}: ProviderProps & { name: string; p: Provider }) {
  const [list, show] = useState<string[]>()
  const [selected, select] = useState<string[]>([])
  const [error, fail] = useState('')
  const [busy, wait] = useState(false)
  const original = saved.providers[name]
  const options = Array.from(
    new Set(
      [p.credential, original?.base_url === p.base_url ? original.credential : '', 'replace', 'none'].filter(
        Boolean,
      ),
    ),
  )
  const inUse = Object.entries(draft.models)
    .filter(([, m]) => m.routes.some((r) => r.provider === name))
    .map(([alias]) => alias)
  function patch(values: Partial<Provider>) {
    show(undefined)
    fail('')
    select([])
    update((d) => Object.assign(d.providers[name]!, values))
  }
  async function test() {
    wait(true)
    fail('')
    show(undefined)
    select([])
    try {
      const data = await api<{ models: string[] }>('/admin/config/discover', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name,
          provider: p,
          secret: p.credential === 'replace' ? secrets[name] : undefined,
        }),
      })
      show(data.models)
    } catch (e) {
      fail((e as Error).message)
    } finally {
      wait(false)
    }
  }
  const available = (list ?? []).filter((id) => validName(id) && !Object.hasOwn(draft.catalog[name] ?? {}, id))
  return (
    <fieldset className="policy stack" disabled={busy}>
      <div className="between wrap">
        <label className="row">
          <input type="checkbox" checked={p.enabled} onChange={() => patch({ enabled: !p.enabled })} />
          <b>{name}</b>
          {p.enabled ? '启用' : '停用'}
        </label>
        <div className="row wrap">
          <button
            className="btn"
            disabled={!p.base_url || (p.credential === 'replace' && !secrets[name]?.trim())}
            onClick={() => void test()}
          >
            {busy ? '连接中…' : '测试连接并发现模型'}
          </button>
          <button
            className="link"
            disabled={!!inUse.length}
            onClick={() => {
              if (!confirm('移除 ' + name + ' 和该供应商下的模型目录？发布后生效。')) return
              setSecret(name, '')
              update((d) => {
                delete d.providers[name]
                delete d.catalog[name]
              })
            }}
          >
            移除供应商
          </button>
        </div>
      </div>
      <div className="manageGrid">
        <label className="field">
          服务地址
          <input
            type="url"
            value={p.base_url}
            placeholder="https://api.example.com/v1"
            onChange={(e) => {
              setSecret(name, '')
              patch({ base_url: e.target.value, credential: p.credential === 'none' ? 'none' : 'replace' })
            }}
          />
        </label>
        <label className="field">
          凭据
          <select
            value={p.credential}
            onChange={(e) => {
              setSecret(name, '')
              patch({ credential: e.target.value })
            }}
          >
            {options.map((v) => (
              <option value={v} key={v}>
                {v === 'deployment'
                  ? '沿用部署文件'
                  : v === 'none'
                    ? '无密钥'
                    : v === 'replace'
                      ? '输入新密钥'
                      : '保留加密凭据 ' + v}
              </option>
            ))}
          </select>
        </label>
        {p.credential === 'replace' && (
          <label className="field">
            供应商密钥
            <input
              type="password"
              autoComplete="new-password"
              value={secrets[name] ?? ''}
              onChange={(e) => {
                setSecret(name, e.target.value)
                patch({})
              }}
              placeholder="发布时加密保存"
            />
          </label>
        )}
      </div>
      <div className="manageGrid">
        {(['timeout_seconds', 'connect_timeout_seconds'] as const).map((k) => (
          <label className="field" key={k}>
            {k === 'timeout_seconds' ? '请求超时（秒）' : '连接超时（秒）'}
            <input
              type="number"
              min="0.01"
              step="any"
              value={p[k] || ''}
              onChange={(e) => patch({ [k]: Number(e.target.value) })}
            />
          </label>
        ))}
      </div>
      <small>
        {inUse.length ? '被 ' + inUse.join('、') + ' 引用，移除前须先调整路由' : '未被路由引用'} · 目录已有{' '}
        {Object.keys(draft.catalog[name] ?? {}).length} 个模型
      </small>
      {error && (
        <div role="alert" className="bad">
          {error}
        </div>
      )}
      {list && (
        <div className="info stack">
          <div role="status">
            连接成功，发现 {list.length} 个模型，可导入 {available.length} 个
          </div>
          {!!available.length && (
            <>
              <div className="catalogChoices">
                {available.map((id) => (
                  <label key={id} className="row">
                    <input
                      type="checkbox"
                      checked={selected.includes(id)}
                      onChange={(e) =>
                        select(e.target.checked ? [...selected, id] : selected.filter((x) => x !== id))
                      }
                    />
                    {id}
                  </label>
                ))}
              </div>
              <div className="row wrap">
                <button className="link" onClick={() => select(available)}>
                  全选
                </button>
                <button
                  className="btn"
                  disabled={!selected.length}
                  onClick={() => {
                    update((d) => {
                      const items = (d.catalog[name] ??= {})
                      for (const id of selected) items[id] = blankModel()
                    })
                    select([])
                  }}
                >
                  导入所选模型 ({selected.length})
                </button>
              </div>
              <small>默认按 Chat 导入，能力和价格请在模型目录中核实。</small>
            </>
          )}
        </div>
      )}
    </fieldset>
  )
}

export function CatalogEditor({
  draft,
  update,
  provider,
  model,
}: Props & { provider: string | null; model: string | null }) {
  const names = Object.keys(draft.providers)
  const [selected, choose] = useState(provider && names.includes(provider) ? provider : (names[0] ?? ''))
  const [newId, input] = useState('')
  const id = newId.trim()
  const items = draft.catalog[selected] ?? {}
  return (
    <>
      <div className="row wrap">
        <select aria-label="目录供应商" value={selected} onChange={(e) => choose(e.target.value)}>
          {names.map((k) => (
            <option key={k}>{k}</option>
          ))}
        </select>
        <input placeholder="上游真实模型 ID" value={newId} onChange={(e) => input(e.target.value)} />
        <button
          className="btn"
          disabled={!selected || !validName(id) || Object.hasOwn(items, id)}
          onClick={() => {
            update((d) => {
              ;(d.catalog[selected] ??= {})[id] = blankModel()
            })
            input('')
          }}
        >
          新增模型
        </button>
      </div>
      <small>
        也可以在供应商页测试连接后批量导入。价格单位为美元 / 百万 Token，供应商独立价格优先于同名通用价格。
      </small>
      {!Object.keys(items).length && <div className="empty">该供应商暂无模型</div>}
      {Object.entries(items)
        .sort(([a], [b]) => Number(b === model) - Number(a === model))
        .map(([k, m]) => {
          const patch = (values: Partial<Model>) => update((d) => Object.assign(d.catalog[selected]![k]!, values))
          const aliases = Object.entries(draft.models)
            .filter(([, v]) => v.routes.some((r) => r.provider === selected && r.model === k))
            .map(([a]) => a)
          const price = m.price ?? draft.pricing[k]
          return (
            <div key={k} className="policy stack">
              <div className="between wrap">
                <label className="row">
                  <input type="checkbox" checked={m.enabled} onChange={() => patch({ enabled: !m.enabled })} />
                  <strong>{k}</strong>
                  {m.enabled ? '启用' : '停用'}
                </label>
                <div className="row">
                  <small>{aliases.join('、') || '未被路由引用'}</small>
                  <button
                    className="link"
                    disabled={!!aliases.length}
                    onClick={() =>
                      update((d) => {
                        delete d.catalog[selected]![k]
                      })
                    }
                  >
                    移除模型
                  </button>
                </div>
              </div>
              <div className="manageGrid">
                <label className="field">
                  支持的接口
                  <select value={m.api} onChange={(e) => patch({ api: e.target.value })}>
                    {['chat', 'responses', 'both'].map((v) => (
                      <option key={v}>{v}</option>
                    ))}
                  </select>
                </label>
                {(['context_window', 'max_output_tokens'] as const).map((field) => (
                  <label className="field" key={field}>
                    {field === 'context_window' ? '上下文窗口' : '最大输出 Token'}
                    <input
                      type="number"
                      min={1}
                      placeholder="未声明"
                      value={m[field] ?? ''}
                      onChange={(e) => patch({ [field]: e.target.value ? Number(e.target.value) : null })}
                    />
                  </label>
                ))}
              </div>
              <label className="row">
                <input
                  type="checkbox"
                  checked={m.capabilities !== null}
                  onChange={(e) => patch({ capabilities: e.target.checked ? Object.keys(tags) : null })}
                />
                限制模型能力 <small>{describe(m.capabilities)}</small>
              </label>
              {m.capabilities !== null && (
                <div className="row wrap">
                  {Object.entries(tags).map(([v, label]) => (
                    <label className="row" key={v}>
                      <input
                        type="checkbox"
                        checked={m.capabilities!.includes(v)}
                        onChange={(e) =>
                          patch({
                            capabilities: e.target.checked
                              ? [...m.capabilities!, v]
                              : m.capabilities!.filter((t) => t !== v),
                          })
                        }
                      />
                      {label}
                    </label>
                  ))}
                </div>
              )}
              <label className="row">
                <input
                  type="checkbox"
                  checked={!!m.price}
                  onChange={(e) =>
                    patch({
                      price: e.target.checked
                        ? {
                            ...(price ?? {
                              input_per_million: 0,
                              output_per_million: 0,
                              cached_input_per_million: null,
                            }),
                          }
                        : null,
                    })
                  }
                />
                独立价格 <small>{!m.price && (price ? '沿用同名通用价格' : '未定价')}</small>
              </label>
              {m.price && (
                <div className="manageGrid">
                  {(['input_per_million', 'output_per_million', 'cached_input_per_million'] as const).map(
                    (field, i) => (
                      <label key={field} className="field">
                        {['输入', '输出', '缓存输入'][i]}
                        <input
                          type="number"
                          min={0}
                          step="any"
                          value={m.price![field] ?? ''}
                          onChange={(e) =>
                            patch({
                              price: {
                                ...m.price!,
                                [field]: !e.target.value && i === 2 ? null : Number(e.target.value),
                              },
                            })
                          }
                        />
                      </label>
                    ),
                  )}
                </div>
              )}
            </div>
          )
        })}
    </>
  )
}
