import './models.css'
import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../../api/client'
import { QueryPanel } from '../../components/widgets'
import { Empty, StatusTag } from '../../components/basics'
import { type Runtime, type Snapshot, json } from '../management/RuntimePage'
import { describe } from '../management/CatalogEditors'
import { fmtLatency } from '../../lib/format'

const endpoint = '/admin/config/runtime'
type Result = { ok: boolean; error?: string; latency_ms?: number; api?: string; request_id?: string }
export function ModelsPage() {
  const query = useQuery({
    queryKey: ['runtime'],
    queryFn: () => api<Snapshot>(endpoint),
    retry: 1,
    refetchOnWindowFocus: false,
  })
  return (
    <QueryPanel query={query}>
      {query.data && <Catalog key={query.data.version} snapshot={query.data} />}
    </QueryPanel>
  )
}

function Catalog({ snapshot: { version, config } }: { snapshot: Snapshot }) {
  const client = useQueryClient()
  const [selected, select] = useState<string[]>([])
  const [results, setResults] = useState<Record<string, Result>>({})
  const [running, setRunning] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, fail] = useState('')
  const [pricing, setPricing] = useState(false)
  const [onlyMissing, filter] = useState(false)
  const abort = useRef<AbortController | null>(null)
  useEffect(() => () => abort.current?.abort(), [])
  const busy = !!running || saving
  const all = Object.entries(config.catalog).flatMap(([provider, models]) =>
    Object.entries(models).map(([id, item]) => {
      const aliases = Object.entries(config.models).filter(([, m]) =>
        m.routes.some((r) => r.provider === provider && r.model === id),
      )
      const dedicated = aliases.find(([, m]) => m.routes.length === 1)?.[0]
      const chat = aliases.find(([, m]) =>
        m.routes.some((r) => r.provider === provider && r.model === id && r.api !== 'responses'),
      )?.[0]
      return {
        id,
        item,
        provider,
        key: provider + '::' + id,
        aliases,
        dedicated,
        chat,
        enabled: !!config.providers[provider]?.enabled && item.enabled,
        price: item.price ?? config.pricing[id],
      }
    }),
  )
  const missing = all.filter((r) => !r.price)
  const rows = onlyMissing ? missing : all
  const picked = rows.filter((r) => selected.includes(r.key))
  const available = picked.filter((r) => r.enabled)

  async function testModels(list: typeof rows) {
    if (
      !list.length ||
      busy ||
      !confirm('将按顺序向 ' + list.length + ' 个模型各发送一次真实请求，最多输出 32 Token，可能产生费用。继续？')
    )
      return
    const controller = new AbortController()
    abort.current = controller
    fail('')
    try {
      for (const { provider, id, key } of list) {
        if (controller.signal.aborted) break
        setRunning(key)
        let result: Result
        try {
          result = await api<Result>('/admin/config/test-model', {
            ...json({ version, provider, model: id }),
            signal: controller.signal,
          })
        } catch (e) {
          if (controller.signal.aborted) break
          if (e instanceof ApiError && [401, 409].includes(e.status)) {
            fail(e.message)
            break
          }
          result = { ok: false, error: (e as Error).message }
        }
        setResults((prev) => ({ ...prev, [key]: result }))
      }
    } finally {
      setRunning('')
      abort.current = null
      void client.invalidateQueries({ queryKey: ['usage'] })
    }
  }

  async function publish(note: string, edit: (d: Runtime) => void) {
    let warning = ''
    try {
      if (sessionStorage.getItem('gw-runtime-draft')) warning = '当前标签页有草稿，发布后旧草稿将无法直接恢复。'
    } catch {
      /* 存储不可用 */
    }
    if (busy || !confirm(note + '？确认后立即发布，影响后续请求。' + warning)) return
    const draft = structuredClone(config)
    edit(draft)
    setSaving(true)
    fail('')
    try {
      await api(endpoint, json({ version, config: draft, note: note.slice(0, 180) }, 'PUT'))
      await Promise.all(
        ['runtime', 'models', 'routes', 'config'].map((k) => client.invalidateQueries({ queryKey: [k] })),
      )
    } catch (e) {
      fail((e as Error).message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
      <div className="head wrap">
        <h1>模型列表</h1>
        <div className="row wrap">
          <Link className="btn" to="/settings/runtime?tab=providers">
            发现并导入
          </Link>
          <Link className="btn primary" to="/settings/runtime?tab=catalog">
            管理模型
          </Link>
        </div>
      </div>
      <section className="box modelCatalog">
        <div className="boxhead wrap">
          <h2>模型目录 · {all.length}</h2>
          <div className="row wrap">
            <label className="row">
              <input
                type="checkbox"
                checked={onlyMissing}
                disabled={busy}
                onChange={(e) => {
                  filter(e.target.checked)
                  select([])
                }}
              />
              仅看未定价 ({missing.length})
            </label>
            <button
              className="btn"
              disabled={busy || !available.length}
              onClick={() => void testModels(available)}
            >
              批量测试 ({available.length})
            </button>
            {running && (
              <button className="btn" onClick={() => abort.current?.abort()}>
                停止测试
              </button>
            )}
            <button className="btn" disabled={busy || !picked.length} onClick={() => setPricing(!pricing)}>
              批量定价 ({picked.length})
            </button>
          </div>
        </div>
        <div className="pad stack">
          <small>输入 / 输出 / 缓存输入按美元每百万 Token 计。测试仅请求启用的模型，双接口优先测试 Chat。</small>
          {!!missing.length && (
            <div className="warn">{missing.length} 个模型未定价，费用按零入账，预算统计可能偏低。</div>
          )}
          {pricing && !!picked.length && (
            <form
              className="row wrap"
              onSubmit={(e) => {
                e.preventDefault()
                const data = new FormData(e.currentTarget)
                const price = {
                  input_per_million: Number(data.get('input')),
                  output_per_million: Number(data.get('output')),
                  cached_input_per_million: data.get('cache') === '' ? null : Number(data.get('cache')),
                }
                void publish('为所选 ' + picked.length + ' 个模型设置独立价格（覆盖已有价格）', (d) => {
                  for (const r of picked) d.catalog[r.provider]![r.id]!.price = price
                })
              }}
            >
              {['输入', '输出', '缓存输入'].map((name, i) => (
                <label className="field" key={name}>
                  {name}
                  <input
                    name={['input', 'output', 'cache'][i]}
                    type="number"
                    min="0"
                    required={i < 2}
                    step="any"
                    placeholder={i === 2 ? '留空沿用输入价' : '美元 / 百万 Token'}
                  />
                </label>
              ))}
              <button className="btn primary" disabled={busy}>
                应用价格
              </button>
              <button type="button" className="btn" onClick={() => setPricing(false)}>
                取消
              </button>
            </form>
          )}
          {error && (
            <div className="bad" role="alert">
              {error}
            </div>
          )}
        </div>
        {!rows.length ? (
          <Empty text={onlyMissing ? '全部模型已定价' : '暂无已登记模型'} />
        ) : (
          <div className="tablewrap">
            <table>
              <thead>
                <tr>
                  <th>
                    <input
                      aria-label="全选当前模型"
                      type="checkbox"
                      disabled={busy}
                      checked={picked.length === rows.length}
                      onChange={(e) => select(e.target.checked ? rows.map((r) => r.key) : [])}
                    />
                  </th>
                  {['模型 / 供应商', '状态 / 路由', '接口与能力', '输入 / 输出 / 缓存', '测试结果', '操作'].map(
                    (h) => (
                      <th key={h}>{h}</th>
                    ),
                  )}
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => {
                  const { provider, id, item, key, price, enabled, aliases, dedicated, chat } = row
                  const result = results[key]
                  const isDefault = aliases.some(([a, m]) => a === config.default_model && m.routes.length === 1)
                  const target = dedicated ?? id
                  const conflict =
                    !dedicated && (Object.hasOwn(config.models, id) || Object.hasOwn(Object.prototype, id))
                  return (
                    <tr key={key}>
                      <td>
                        <input
                          type="checkbox"
                          aria-label={'选择 ' + key}
                          disabled={busy}
                          checked={selected.includes(key)}
                          onChange={(e) =>
                            select(e.target.checked ? [...selected, key] : selected.filter((k) => k !== key))
                          }
                        />
                      </td>
                      <td>
                        <strong>{id}</strong>
                        <br />
                        <small>{provider}</small>
                      </td>
                      <td>
                        <StatusTag
                          text={enabled ? '启用' : item.enabled ? '供应商停用' : '停用'}
                          tone={enabled ? 'good' : 'warn'}
                        />
                        <br />
                        <small>
                          {aliases.map(([a]) => a + (a === config.default_model ? '（默认）' : '')).join('、') ||
                            '未关联'}
                        </small>
                      </td>
                      <td>
                        {item.api === 'both' ? 'Chat · Responses' : item.api}
                        <br />
                        <small>
                          {describe(item.capabilities)} · {item.context_window ?? '—'} /{' '}
                          {item.max_output_tokens ?? '—'} Token
                        </small>
                      </td>
                      <td>
                        {price ? (
                          [
                            price.input_per_million,
                            price.output_per_million,
                            price.cached_input_per_million ?? price.input_per_million,
                          ].join(' / ')
                        ) : (
                          <span className="warn">未定价</span>
                        )}
                      </td>
                      <td
                        aria-live="polite"
                        style={{ whiteSpace: 'normal', minWidth: 110, maxWidth: 220, overflowWrap: 'anywhere' }}
                      >
                        {running === key ? (
                          '测试中…'
                        ) : result ? (
                          <>
                            <span className={result.ok ? 'good' : 'bad'}>{result.ok ? '可用' : result.error}</span>
                            <br />
                            {result.request_id && (
                              <Link
                                to={
                                  '/logs?' +
                                  new URLSearchParams({ q: result.request_id, detail: result.request_id })
                                }
                              >
                                {result.api} · {fmtLatency(result.latency_ms)}
                              </Link>
                            )}
                          </>
                        ) : (
                          '未测试'
                        )}
                      </td>
                      <td>
                        <div className="row modelActions">
                          <button
                            className="link"
                            disabled={!enabled || busy}
                            onClick={() => void testModels([row])}
                          >
                            测试
                          </button>
                          {enabled && chat ? (
                            <Link to={'/playground?' + new URLSearchParams({ model: chat + '::' + key })}>
                              调试
                            </Link>
                          ) : (
                            <span title="需关联已启用的 Chat 路由">
                              <small>调试</small>
                            </span>
                          )}
                          <Link
                            to={
                              '/settings/runtime?' + new URLSearchParams({ tab: 'catalog', provider, model: id })
                            }
                          >
                            编辑
                          </Link>
                          <button
                            className="link"
                            disabled={busy || isDefault}
                            title={isDefault ? '请先切换默认模型' : ''}
                            onClick={() =>
                              void publish((item.enabled ? '停用 ' : '启用 ') + key, (d) => {
                                d.catalog[provider]![id]!.enabled = !item.enabled
                              })
                            }
                          >
                            {item.enabled ? '停用' : '启用'}
                          </button>
                          {isDefault ? (
                            <span className="tag good">默认</span>
                          ) : conflict ? (
                            <Link to="/settings/runtime?tab=models">配置独立别名</Link>
                          ) : (
                            <button
                              className="link"
                              disabled={!enabled || busy}
                              onClick={() =>
                                void publish(
                                  (dedicated ? '' : '新增独立路由并') + '设为默认模型 ' + target,
                                  (d) => {
                                    if (!dedicated)
                                      d.models[id] = {
                                        strategy: 'priority',
                                        routes: [{ provider, model: id, api: item.api, weight: 1 }],
                                      }
                                    d.default_model = target
                                  },
                                )
                              }
                            >
                              设为默认
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  )
}
