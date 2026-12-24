import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useBlocker, useSearchParams } from 'react-router'
import { api } from '../../api/client'
import type { SanitizedConfig } from '../../api/config'
import { QueryPanel } from '../../components/widgets'
import { fmtTime } from '../../lib/format'
import { ProviderEditor, CatalogEditor, type Model } from './CatalogEditors'
import { RouteEditor, firstRoute } from './RouteEditor'
import './management.css'

export type Runtime = Pick<SanitizedConfig, 'models' | 'rate_limit' | 'circuit_breaker'> & {
  catalog: Record<string, Record<string, Model>>
  default_model: string
  providers: Record<
    string,
    {
      base_url: string
      credential: string
      enabled: boolean
      timeout_seconds: number
      connect_timeout_seconds: number
    }
  >
  pricing: Record<
    string,
    { input_per_million: number; output_per_million: number; cached_input_per_million: number | null }
  >
  retry: {
    max_attempts_per_route: number
    base_delay_seconds: number
    max_delay_seconds: number
    retry_statuses: number[]
  }
  structured_output_retries: number
}
export type Snapshot = {
  config: Runtime
  version: number
  history: { version: number; actor: string; created_at: string; note: string }[]
}
const tabs = {
  providers: '供应商',
  catalog: '模型目录',
  models: '模型路由',
  pricing: '模型价格',
  system: '网关策略',
  history: '版本历史',
}
const endpoint = '/admin/config/runtime'
export const json = (data: unknown, method = 'POST') => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(data),
})

// 按字段展示变更，移除或添加整条路由时展示完整值。
function changes(a: unknown, b: unknown, path = ''): string[] {
  if (Object.is(a, b)) return []
  if (a && b && typeof a === 'object' && typeof b === 'object') {
    const old = a as Record<string, unknown>,
      next = b as Record<string, unknown>
    return [...new Set([...Object.keys(old), ...Object.keys(next)])].flatMap((k) =>
      changes(old[k], next[k], path ? path + '.' + k : k),
    )
  }
  return [path + '   ' + (JSON.stringify(a) ?? '未设置') + ' → ' + (JSON.stringify(b) ?? '移除')]
}

export function RuntimePage() {
  const source = useQuery({
    queryKey: ['runtime'],
    queryFn: () => api<Snapshot>(endpoint),
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    staleTime: 0,
  })
  return (
    <QueryPanel query={source}>
      {source.data && <Editor key={source.data.version} initial={source.data} />}
    </QueryPanel>
  )
}

function Editor({ initial }: { initial: Snapshot }) {
  const client = useQueryClient()
  const [params, setParams] = useSearchParams()
  const tab = params.get('tab') ?? 'providers'
  const [draft, setDraft] = useState(initial.config)
  const [note, setNote] = useState('')
  const [info, message] = useState('')
  const [error, fail] = useState('')
  const [busy, setBusy] = useState(false)
  const [saved, setSaved] = useState(() => {
    try {
      const value = JSON.parse(sessionStorage.getItem('gw-runtime-draft') ?? 'null')
      return value as { version: number; config: Runtime; note: string } | null
    } catch {
      return null
    }
  })
  function discard() {
    try {
      sessionStorage.removeItem('gw-runtime-draft')
    } catch {
      /* 无存储权限 */
    }
    setSaved(null)
  }
  function save() {
    void run(async () => {
      await api('/admin/config/validate', json(draft))
      const config = draft
      const value = { version: initial.version, config, note }
      sessionStorage.setItem('gw-runtime-draft', JSON.stringify(value))
      setSaved(value)
      message('草稿已保存到当前标签页，未发布。恢复后需重新输入新密钥。')
    })
  }
  const [newName, name] = useState('')
  const diff = changes(initial.config, draft)
  const [secrets, setSecrets] = useState<Record<string, string>>({})
  const isSaved = saved?.version === initial.version && saved.note === note && !changes(saved.config, draft).length
  const hasSecrets = Object.entries(secrets).some(([k, v]) => draft.providers[k]?.credential === 'replace' && v)
  useBlocker(
    ({ currentLocation, nextLocation }) =>
      currentLocation.pathname !== nextLocation.pathname &&
      !nextLocation.pathname.endsWith('/login') &&
      ((!!diff.length && !isSaved) || hasSecrets) &&
      !confirm('离开将丢失未保存的修改和本次输入的密钥，确认离开？'),
  )
  const clear = () => setSecrets({})
  const missing = Object.entries(draft.providers)
    .filter(([k, p]) => p.credential === 'replace' && !secrets[k]?.trim())
    .map(([k]) => k)
  function setSecret(k: string, value: string) {
    setSecrets((prev) => ({ ...prev, [k]: value }))
  }
  async function download() {
    const exported = await api<unknown>('/admin/config/export')
    const link = document.createElement('a')
    link.href = URL.createObjectURL(new Blob([JSON.stringify(exported, null, 2)], { type: 'application/json' }))
    link.download = 'gateway-config-v' + initial.version + '.json'
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 1000)
  }
  function upload(file: File) {
    if (diff.length && !confirm('覆盖未发布的草稿？')) return
    void run(async () => {
      if (file.size > 2 * 1024 * 1024) throw new Error('配置文件不能超过 2 MB')
      const content = JSON.parse(await file.text())
      const data = await api<Runtime>('/admin/config/import', json(content))
      clear()
      setDraft(data)
      setNote('导入配置')

      setParams({ tab: 'providers' }, { replace: true })
      message('已导入草稿，请核对凭据和配置差异')
    })
  }
  const update = (edit: (d: Runtime) => void) => {
    const d = structuredClone(draft)
    edit(d)
    setDraft(d)
    message('')
    fail('')
  }
  function number(label: string, value: number | null, apply: (d: Runtime, v: number) => void) {
    return (
      <label className="field">
        {label}
        <input
          type="number"
          step="any"
          value={value === null || Number.isNaN(value) ? '' : value}
          onChange={(e) => {
            const n = e.target.valueAsNumber
            update((d) => apply(d, n))
          }}
        />
      </label>
    )
  }
  async function run(job: () => Promise<void>) {
    setBusy(true)
    fail('')
    message('')
    try {
      await job()
    } catch (e) {
      fail((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  function load(v: number) {
    if (diff.length && !confirm('替换当前未发布的草稿？')) return
    void run(async () => {
      const config = await api<Runtime>('/admin/config/versions/' + v)
      clear()
      setDraft(config)
      setNote('恢复 ' + (v ? 'v' + v : '部署文件配置'))

      message('已载入草稿，校验并发布后才生效')
    })
  }
  function publish() {
    if (!confirm('确认发布 ' + diff.length + ' 项变更？新请求立即使用新配置。')) return
    void run(async () => {
      const result = await api<{ version: number }>(
        endpoint,
        json(
          {
            version: initial.version,
            note,
            config: draft,
            secrets: Object.fromEntries(
              Object.entries(secrets).filter(([k]) => draft.providers[k]?.credential === 'replace'),
            ),
          },
          'PUT',
        ),
      )
      clear()
      discard()
      message('已发布 v' + result.version)
      await Promise.all(
        ['config', 'models', 'routes', 'runtime'].map((k) => client.invalidateQueries({ queryKey: [k] })),
      )
    })
  }
  function add() {
    const key = newName.trim()
    if (
      !key ||
      Object.hasOwn(tab === 'models' ? draft.models : draft.pricing, key) ||
      Object.hasOwn(Object.prototype, key)
    ) {
      fail('请填写未使用的名称')
      return
    }
    update((d) => {
      if (tab === 'models') {
        if (!Object.keys(d.models).length) d.default_model = key
        d.models[key] = {
          strategy: 'priority',
          routes: [firstRoute(d)],
        }
      } else d.pricing[key] = { input_per_million: 0, output_per_million: 0, cached_input_per_million: null }
    })
    name('')
  }
  return (
    <>
      <div className="head wrap">
        <div className="row wrap">
          <h1>动态配置</h1>
          <span className="tag good">{initial.version ? '当前版本 v' + initial.version : '当前使用部署文件'}</span>
        </div>
        <div className="row wrap">
          <button className="btn" disabled={busy} onClick={() => void run(download)}>
            导出当前版本
          </button>
          <label className="btn" style={{ cursor: 'pointer' }}>
            导入配置
            <input
              type="file"
              hidden
              accept=".json,application/json"
              disabled={busy}
              onChange={(e) => {
                const f = e.target.files?.[0]
                if (f) upload(f)
                e.target.value = ''
              }}
            />
          </label>
          <button
            className="btn"
            disabled={busy}
            onClick={() => {
              if (!diff.length || confirm('放弃当前修改并重新加载？')) location.reload()
            }}
          >
            重新加载
          </button>
        </div>
      </div>
      <div className="manage stack">
        <div className="row wrap">
          {Object.entries(tabs).map(([k, v]) => (
            <button
              className={'btn ' + (tab === k ? 'primary' : '')}
              key={k}
              onClick={() => {
                setParams({ tab: k }, { replace: true })
                name('')
              }}
            >
              {v}
            </button>
          ))}
        </div>
        {saved && (
          <div className="row wrap policy">
            <span>
              本标签页已保存 v{saved.version} 草稿
              {saved.version !== initial.version ? '，版本已变化，请核对历史版本后重新编辑' : ''}
            </span>
            {saved.version === initial.version && (
              <button
                className="btn"
                disabled={busy}
                onClick={() => {
                  if (diff.length && !confirm('用已保存的草稿替换当前修改？')) return
                  clear()
                  setDraft(saved.config)
                  setNote(saved.note)
                  fail('')
                  message('已恢复草稿，请核对变更')
                }}
              >
                恢复草稿
              </button>
            )}
            <button
              className="link"
              disabled={busy}
              onClick={() => {
                if (confirm('删除已保存的草稿？')) {
                  discard()
                  message('')
                }
              }}
            >
              删除草稿
            </button>
          </div>
        )}
        {!!diff.length && (
          <div className="between wrap policy">
            <span className="warn">
              有 {diff.length} 项未发布变更{isSaved ? '，草稿已保存（不含新密钥）' : '，离开前请保存草稿'}
            </span>
            <button className="btn" onClick={() => document.getElementById('review')?.scrollIntoView()}>
              查看变更
            </button>
          </div>
        )}
        {!Object.keys(draft.models).length && (
          <div className="policy stack">
            <strong>初始化模型服务</strong>
            <small>
              添加供应商 → 发现或手动登记模型 → 新增路由别名 →
              发布配置。首个别名自动设为默认。发布后到应用管理创建应用并签发业务密钥。
            </small>
            <button
              className="btn"
              disabled={busy}
              onClick={() =>
                setParams(
                  {
                    tab: !Object.keys(draft.providers).length
                      ? 'providers'
                      : !Object.values(draft.catalog).some((items) => Object.keys(items).length)
                        ? 'catalog'
                        : 'models',
                  },
                  { replace: true },
                )
              }
            >
              {!Object.keys(draft.providers).length
                ? '配置供应商'
                : !Object.values(draft.catalog).some((items) => Object.keys(items).length)
                  ? '登记模型'
                  : '添加首条路由'}
            </button>
          </div>
        )}
        <fieldset disabled={busy} className="policy stack">
          {tab === 'providers' && (
            <ProviderEditor
              draft={draft}
              update={update}
              secrets={secrets}
              setSecret={setSecret}
              saved={initial.config}
            />
          )}
          {tab === 'catalog' && (
            <CatalogEditor
              provider={params.get('provider')}
              model={params.get('model')}
              draft={draft}
              update={update}
            />
          )}
          {(tab === 'models' || tab === 'pricing') && (
            <div className="row wrap">
              <input
                placeholder={tab === 'models' ? '模型别名' : '上游真实模型名'}
                value={newName}
                onChange={(e) => name(e.target.value)}
              />
              <button className="btn" disabled={tab === 'models' && !firstRoute(draft).model} onClick={add}>
                {tab === 'models' ? '新增别名' : '新增价格'}
              </button>
            </div>
          )}
          {tab === 'models' && <RouteEditor draft={draft} update={update} />}
          {tab === 'pricing' && (
            <>
              <small>单位为美元 / 百万 Token。缓存输入留空时沿用输入价格，未定价的模型按零费用入账。</small>
              {Object.entries(draft.pricing).map(([k, p]) => (
                <div key={k} className="policy stack">
                  <div className="between">
                    <h3>{k}</h3>
                    <button
                      className="link"
                      onClick={() =>
                        update((d) => {
                          delete d.pricing[k]
                        })
                      }
                    >
                      移除价格
                    </button>
                  </div>
                  <div className="manageGrid">
                    {number('输入', p.input_per_million, (d, n) => (d.pricing[k]!.input_per_million = n))}
                    {number('输出', p.output_per_million, (d, n) => (d.pricing[k]!.output_per_million = n))}
                    {number(
                      '缓存输入',
                      p.cached_input_per_million,
                      (d, n) => (d.pricing[k]!.cached_input_per_million = Number.isNaN(n) ? null : n),
                    )}
                  </div>
                </div>
              ))}
            </>
          )}
          {tab === 'system' && (
            <>
              <h3>入口限流</h3>
              <label className="row">
                <input
                  type="checkbox"
                  checked={draft.rate_limit.enabled}
                  onChange={() => update((d) => (d.rate_limit.enabled = !d.rate_limit.enabled))}
                />
                按密钥限流
              </label>
              <div className="manageGrid">
                {number(
                  '每分钟请求',
                  draft.rate_limit.requests_per_minute,
                  (d, n) => (d.rate_limit.requests_per_minute = n),
                )}
                {number('突发容量', draft.rate_limit.burst, (d, n) => (d.rate_limit.burst = n))}
              </div>
              <h3>重试与熔断</h3>
              <div className="manageGrid">
                {number(
                  '每路由最大尝试次数',
                  draft.retry.max_attempts_per_route,
                  (d, n) => (d.retry.max_attempts_per_route = n),
                )}
                {number(
                  '初始退避（秒）',
                  draft.retry.base_delay_seconds,
                  (d, n) => (d.retry.base_delay_seconds = n),
                )}
                {number(
                  '最大退避（秒）',
                  draft.retry.max_delay_seconds,
                  (d, n) => (d.retry.max_delay_seconds = n),
                )}
                {number(
                  '结构化输出修复次数',
                  draft.structured_output_retries,
                  (d, n) => (d.structured_output_retries = n),
                )}
                {number(
                  '连续失败阈值',
                  draft.circuit_breaker.failure_threshold,
                  (d, n) => (d.circuit_breaker.failure_threshold = n),
                )}
                {number(
                  '冷却时间（秒）',
                  draft.circuit_breaker.cooldown_seconds,
                  (d, n) => (d.circuit_breaker.cooldown_seconds = n),
                )}
              </div>
              <label className="field">
                重试状态码（逗号分隔）
                <input
                  defaultValue={draft.retry.retry_statuses.join(',')}
                  onChange={(e) =>
                    update(
                      (d) =>
                        (d.retry.retry_statuses = e.target.value
                          ? e.target.value.split(',').map((v) => (/^\s*\d{3}\s*$/.test(v) ? Number(v) : 0))
                          : []),
                    )
                  }
                />
              </label>
            </>
          )}
          {tab === 'history' && (
            <>
              {initial.history.map((h) => (
                <div className="between wrap policy" key={h.version}>
                  <div>
                    <strong>
                      v{h.version} · {h.note}
                    </strong>
                    <br />
                    <small>
                      {fmtTime(h.created_at)} · 管理员指纹 {h.actor}
                    </small>
                  </div>
                  <button className="btn" onClick={() => load(h.version)}>
                    载入 v{h.version}
                  </button>
                </div>
              ))}
              <button className="btn" onClick={() => load(0)}>
                载入部署文件配置
              </button>
            </>
          )}
        </fieldset>
        <section id="review" className="box pad stack">
          <div className="between wrap">
            <h2>待发布变更 · {diff.length} 项</h2>
            <small>草稿保存至当前标签页，不保存新密钥。发布时自动校验，重启后保留。</small>
          </div>
          {!!missing.length && <div className="warn">请在供应商页填写密钥或选择无密钥 · {missing.join('、')}</div>}
          {!!diff.length && <pre>{diff.join('\n')}</pre>}
          <label className="field">
            变更说明
            <input
              maxLength={180}
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="说明本次变更原因，请勿填写密钥"
            />
          </label>
          {error && (
            <div role="alert" className="bad">
              {error}
            </div>
          )}
          {info && (
            <div role="status" className="good">
              {info}
            </div>
          )}
          <div className="row wrap">
            <button className="btn" disabled={busy || !diff.length} onClick={save}>
              保存草稿
            </button>
            <button
              className="btn"
              disabled={busy || !!missing.length || !diff.length}
              onClick={() =>
                void run(async () => {
                  await api('/admin/config/validate', json(draft))

                  message('配置校验通过')
                })
              }
            >
              校验配置
            </button>
            <button
              className="btn primary"
              disabled={busy || !!missing.length || !note.trim() || !diff.length}
              onClick={publish}
            >
              发布配置
            </button>
          </div>
        </section>
      </div>
    </>
  )
}
