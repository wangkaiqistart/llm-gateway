import { Link } from 'react-router'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { fetchConfig } from '../../api/config'
import { QueryPanel } from '../../components/widgets'
import { Empty, StatusTag } from '../../components/basics'

function CatalogCheck({ name }: { name: string }) {
  const check = useMutation({
    mutationFn: () =>
      api<{ listed: string[]; missing: string[] }>('/admin/providers/' + encodeURIComponent(name) + '/check'),
  })
  return (
    <div style={{ whiteSpace: 'normal', minWidth: 170 }}>
      <button type="button" className="btn" disabled={check.isPending} onClick={() => check.mutate()}>
        {check.isPending ? '检测中…' : '检测模型目录'}
      </button>
      {check.error && (
        <div role="alert" className="bad">
          {check.error.message}
        </div>
      )}
      {check.data && (
        <div role="status">
          <div className="good">目录连接成功</div>
          {!!check.data.listed.length && <div>已列出 {check.data.listed.join('、')}</div>}
          {!!check.data.missing.length && <div className="warn">未列出 {check.data.missing.join('、')}</div>}
        </div>
      )}
    </div>
  )
}

export function ProvidersPage() {
  const config = useQuery({ queryKey: ['config'], queryFn: fetchConfig, retry: 1 })
  const providers = Object.entries(config.data?.providers ?? {})

  return (
    <>
      <div className="head">
        <div className="row title">
          <h1>供应商</h1>
          <Link className="btn" to="/settings/runtime?tab=providers">
            动态配置
          </Link>
        </div>
      </div>
      <div className="box">
        <QueryPanel query={config}>
          {providers.length === 0 ? (
            <Empty text="没有配置供应商" />
          ) : (
            <div className="tablewrap">
              <table>
                <thead>
                  <tr>
                    <th>供应商</th>
                    <th>Base URL</th>
                    <th>密钥</th>
                    <th>超时</th>
                    <th>状态</th>
                    <th>连接检测</th>
                  </tr>
                </thead>
                <tbody>
                  {providers.map(([name, p]) => (
                    <tr key={name}>
                      <td>
                        <strong>{name}</strong>
                      </td>
                      <td>
                        <span className="mono">{p.base_url}</span>
                      </td>
                      <td>
                        <span className="mono">{p.api_key_masked || <span className="muted">未配置</span>}</span>
                      </td>
                      <td>{p.timeout_seconds}s</td>
                      <td>
                        <StatusTag text={p.enabled ? '已启用' : '已停用'} tone={p.enabled ? 'good' : 'warn'} />
                      </td>
                      <td>{p.enabled ? <CatalogCheck name={name} /> : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </QueryPanel>
      </div>
    </>
  )
}
