import { useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { fetchConfig } from '../../api/config'
import { DrawerShell, Empty, StatusTag } from '../../components/basics'
import { QueryPanel } from '../../components/widgets'
import { fmtTime, fmtRequestCost } from '../../lib/format'
import './management.css'

interface AppRecord {
  id: number
  name: string
  description: string
  enabled: boolean
  models: string[]
  rpm: number | null
  monthly_budget: number | null
  requests: number
  cost: number
  key_count: number
}
interface KeyRecord {
  fingerprint: string
  name: string
  app_id: number
  enabled: boolean
  created_at: string
  expires_at: string | null
  revoked_at: string | null
  last_used_at: string | null
}
export function AccessPage({ keys = false }: { keys?: boolean }) {
  const client = useQueryClient()
  const [params, change] = useSearchParams()
  const filter = params.get('app') ?? ''
  const apps = useQuery({ queryKey: ['apps'], queryFn: () => api<AppRecord[]>('/admin/apps') })
  const list = useQuery({ queryKey: ['keys'], queryFn: () => api<KeyRecord[]>('/admin/keys'), enabled: keys })
  const config = useQuery({ queryKey: ['config'], queryFn: fetchConfig, enabled: !keys })
  const [editor, edit] = useState<AppRecord | null>()
  const [busy, setBusy] = useState(false)
  const [error, fail] = useState('')
  const [secret, show] = useState('')
  const [copied, copy] = useState('')
  const active = (apps.data ?? []).filter((a) => a.enabled)
  const rows = (list.data ?? []).filter((k) => !filter || String(k.app_id) === filter)
  const action = keys ? '签发密钥' : editor ? '编辑应用' : '新建应用'
  function open(item?: AppRecord) {
    fail('')
    edit(item ?? null)
  }
  // 明文只保留在当前弹窗组件状态中，不放入 Query 的请求缓存。
  async function submit(path: string, data?: unknown, method = 'POST') {
    if (busy) return
    setBusy(true)
    fail('')
    try {
      const result = await api<{ key?: string }>('/admin/' + path, {
        method,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data),
      })
      if (result.key) {
        show(result.key)
        copy('')
        if (data && typeof data === 'object' && 'app_id' in data) change({ app: String(data.app_id) })
      }
      edit(undefined)
      await Promise.all(['apps', 'keys'].map((k) => client.invalidateQueries({ queryKey: [k] })))
    } catch (e) {
      fail((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  const alert = error && (
    <div role="alert" className="bad">
      {error}
    </div>
  )
  return (
    <>
      <div className="head wrap">
        <h1>{keys ? 'API 密钥' : '应用管理'}</h1>
        <div className="row wrap">
          {keys && (
            <select
              className="short"
              aria-label="按应用筛选"
              value={filter}
              onChange={(e) => change(e.target.value ? { app: e.target.value } : {})}
            >
              <option value="">全部应用</option>
              {apps.data?.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
          )}
          <button
            className="btn primary"
            disabled={busy || !apps.isSuccess || (keys ? !active.length : !config.isSuccess)}
            onClick={() => open()}
          >
            {keys ? '签发密钥' : '新建应用'}
          </button>
        </div>
      </div>
      {editor === undefined && alert}
      <section className="box">
        <div className="boxhead wrap">
          <h2>{keys ? '托管密钥' : '接入应用'}</h2>
          <small>
            {keys
              ? '仅签发和轮换时显示明文 · 部署文件中的密钥单独管理'
              : '本月用量按 UTC 统计 · 同一应用下的密钥共享限额'}
          </small>
        </div>
        <QueryPanel query={apps}>
          {keys ? (
            <QueryPanel query={list}>
              {!active.length && (
                <div className="pad">
                  <Link className="blue" to="/apps">
                    先创建或启用应用
                  </Link>
                </div>
              )}
              {rows.length ? (
                <div className="tablewrap">
                  <table>
                    <thead>
                      <tr>
                        {['名称 / 指纹', '所属应用', '状态', '有效期至', '最近使用', '操作'].map((t) => (
                          <th key={t}>{t}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((k) => {
                        const app = apps.data?.find((a) => a.id === k.app_id)
                        const expired = !!k.expires_at && Date.parse(k.expires_at) <= Date.now()
                        const status = k.revoked_at
                          ? '已撤销'
                          : expired
                            ? '已过期'
                            : !app?.enabled
                              ? '应用停用'
                              : k.enabled
                                ? '启用'
                                : '停用'
                        function run(op: string, label: string) {
                          if (
                            confirm(
                              label +
                                '密钥「' +
                                k.name +
                                '」？' +
                                (['rotate', 'revoke'].includes(op) ? '旧密钥将立即失效，无法恢复。' : ''),
                            )
                          )
                            void submit('keys/' + k.fingerprint + '/' + op)
                        }
                        return (
                          <tr key={k.fingerprint}>
                            <td>
                              {k.name}
                              <br />
                              <small className="mono">{k.fingerprint}</small>
                            </td>
                            <td>{app?.name}</td>
                            <td>
                              <StatusTag text={status} tone={status === '启用' ? 'good' : 'warn'} />
                            </td>
                            <td>{k.expires_at ? fmtTime(k.expires_at) : '长期'}</td>
                            <td>{k.last_used_at ? fmtTime(k.last_used_at) : '未使用'}</td>
                            <td>
                              <div className="row">
                                <Link className="blue" to={'/logs?caller=' + k.fingerprint}>
                                  日志
                                </Link>
                                {!k.revoked_at && (
                                  <>
                                    {!expired && (
                                      <button
                                        className="link"
                                        disabled={busy}
                                        onClick={() =>
                                          run(k.enabled ? 'disable' : 'enable', k.enabled ? '停用' : '启用')
                                        }
                                      >
                                        {k.enabled ? '停用' : '启用'}
                                      </button>
                                    )}
                                    {status === '启用' && (
                                      <button
                                        className="link"
                                        disabled={busy}
                                        onClick={() => run('rotate', '轮换')}
                                      >
                                        轮换
                                      </button>
                                    )}
                                    <button className="link" disabled={busy} onClick={() => run('revoke', '撤销')}>
                                      撤销
                                    </button>
                                  </>
                                )}
                              </div>
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              ) : (
                <Empty text="暂无托管密钥" />
              )}
            </QueryPanel>
          ) : (
            <QueryPanel query={config}>
              {apps.data?.length ? (
                <div className="tablewrap">
                  <table>
                    <thead>
                      <tr>
                        {['应用', '状态', '模型授权', '每分钟请求', '本月请求', '费用 / 月预算', '操作'].map(
                          (t) => (
                            <th key={t}>{t}</th>
                          ),
                        )}
                      </tr>
                    </thead>
                    <tbody>
                      {apps.data.map((a) => (
                        <tr key={a.id}>
                          <td>
                            <strong>{a.name}</strong>
                            <br />
                            <small>{a.description}</small>
                          </td>
                          <td>
                            <StatusTag text={a.enabled ? '启用' : '停用'} tone={a.enabled ? 'good' : 'warn'} />
                          </td>
                          <td>{a.models.join('、') || '全部模型'}</td>
                          <td>{a.rpm ?? '跟随网关'}</td>
                          <td>{a.requests}</td>
                          <td>
                            {fmtRequestCost(a.cost)} / {a.monthly_budget ? '$' + a.monthly_budget : '不限'}
                          </td>
                          <td>
                            <div className="row">
                              <button className="link" onClick={() => open(a)}>
                                编辑
                              </button>
                              <Link className="blue" to={'/keys?app=' + a.id}>
                                密钥 ({a.key_count})
                              </Link>
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <Empty text="创建应用后即可签发业务密钥" />
              )}
            </QueryPanel>
          )}
        </QueryPanel>
      </section>
      {editor !== undefined && (
        <DrawerShell
          title={action}
          onClose={() => {
            if (!busy) {
              edit(undefined)
              fail('')
            }
          }}
        >
          <form
            className="stack manage"
            onSubmit={(e) => {
              e.preventDefault()
              const form = new FormData(e.currentTarget)
              const name = String(form.get('name')).trim()
              if (keys) {
                const expiry = String(form.get('expires'))
                void submit('keys', {
                  name,
                  app_id: Number(form.get('app')),
                  expires_at: expiry ? new Date(expiry).toISOString() : null,
                })
              } else {
                if (
                  editor?.enabled &&
                  !form.has('enabled') &&
                  !confirm('停用应用后，全部关联密钥将立即无法调用。确认停用？')
                )
                  return
                void submit(
                  editor ? 'apps/' + editor.id : 'apps',
                  {
                    name,
                    description: form.get('description'),
                    models: form.getAll('model'),
                    enabled: form.has('enabled'),
                    rpm: Number(form.get('rpm')) || null,
                    monthly_budget: Number(form.get('budget')) || null,
                  },
                  editor ? 'PUT' : 'POST',
                )
              }
            }}
          >
            <label className="field">
              {keys ? '密钥名称' : '应用名称'}
              <input name="name" maxLength={80} defaultValue={editor?.name} required />
            </label>
            {keys ? (
              <>
                <label className="field">
                  所属应用
                  <select name="app" required defaultValue={filter || active[0]?.id}>
                    {active.map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  有效期至（本地时间，留空长期有效）
                  <input type="datetime-local" name="expires" />
                </label>
                <small>密钥用于模型列表、Chat 和 Responses 调用，不能管理网关。轮换沿用原有效期。</small>
              </>
            ) : (
              <>
                <label className="field">
                  应用说明
                  <textarea name="description" defaultValue={editor?.description} maxLength={300} />
                </label>
                <label className="row">
                  <input type="checkbox" name="enabled" defaultChecked={editor?.enabled ?? true} />
                  启用应用
                </label>
                <div>
                  授权模型 <small>不勾选时允许全部模型，含未来新增模型</small>
                </div>
                <div className="row wrap">
                  {Object.keys(config.data?.models ?? {}).map((m) => (
                    <label className="row" key={m}>
                      <input type="checkbox" name="model" value={m} defaultChecked={editor?.models.includes(m)} />
                      {m}
                    </label>
                  ))}
                </div>
                <label className="field">
                  每分钟请求上限
                  <input
                    name="rpm"
                    type="number"
                    min={1}
                    max={1000000}
                    defaultValue={editor?.rpm ?? ''}
                    placeholder="留空仅使用网关限流"
                  />
                </label>
                <label className="field">
                  月预算（美元）
                  <input
                    name="budget"
                    type="number"
                    step="any"
                    min={0.0000000001}
                    defaultValue={editor?.monthly_budget ?? ''}
                    placeholder="留空不限"
                  />
                </label>
                <small>按 UTC 自然月已入账费用拦截新请求。未定价模型按零费用入账，并发调用可能超出预算。</small>
              </>
            )}
            {alert}
            <button className="btn primary" disabled={busy}>
              {keys ? '确认签发' : '保存应用'}
            </button>
          </form>
        </DrawerShell>
      )}
      {secret && (
        <DrawerShell title="请立即保存密钥" onClose={() => show('')}>
          <div className="stack manage">
            <p>关闭后无法再次查看明文。请保存在安全位置。</p>
            <pre>{secret}</pre>
            <button
              className="btn primary"
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(secret)
                  copy('已复制')
                } catch {
                  copy('请手动复制上方密钥')
                }
              }}
            >
              复制密钥
            </button>
            <small role="status">{copied}</small>
            <button className="btn" onClick={() => show('')}>
              已保存，关闭
            </button>
          </div>
        </DrawerShell>
      )}
    </>
  )
}
