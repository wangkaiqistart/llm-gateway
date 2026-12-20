// ============================================================================
// 供应商页（M4 只读）：脱敏配置浏览（FR-011）——名称/地址/启用/密钥打码。
// 只读标注统一：配置来自 gateway.yaml，修改需编辑并重启。
// ============================================================================

import { useQuery } from '@tanstack/react-query'
import { fetchConfig } from '../../api/config'
import { Empty, StatusTag } from '../../components/basics'

export function ProvidersPage() {
  const config = useQuery({ queryKey: ['config'], queryFn: fetchConfig })
  const providers = Object.entries(config.data?.providers ?? {})

  return (
    <>
      <div className="head">
        <div className="row title">
          <h1>供应商</h1>
          <span className="tag">只读 · 配置来自 gateway.yaml，修改需编辑并重启</span>
        </div>
      </div>
      <div className="box">
        {config.isLoading ? (
          <Empty text="加载中…" />
        ) : providers.length === 0 ? (
          <Empty text="没有配置供应商" />
        ) : (
          <div className="tablewrap">
            <table>
              <thead>
                <tr><th>供应商</th><th>Base URL</th><th>密钥</th><th>超时</th><th>状态</th></tr>
              </thead>
              <tbody>
                {providers.map(([name, p]) => (
                  <tr key={name}>
                    <td><strong>{name}</strong></td>
                    <td><span className="mono">{p.base_url}</span></td>
                    <td><span className="mono">{p.api_key_masked || <span className="muted">未配置</span>}</span></td>
                    <td>{p.timeout_seconds}s</td>
                    <td><StatusTag text={p.enabled ? '已启用' : '已停用'} tone={p.enabled ? 'good' : 'warn'} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </>
  )
}
