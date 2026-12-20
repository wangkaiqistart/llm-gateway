// ============================================================================
// 模型列表页（M4 只读）：别名展开路由与价格（FR-011）。
// ============================================================================

import { useQuery } from '@tanstack/react-query'
import { fetchConfig } from '../../api/config'
import { Empty } from '../../components/basics'

export function ModelsPage() {
  const config = useQuery({ queryKey: ['config'], queryFn: fetchConfig })
  const models = Object.entries(config.data?.models ?? {})
  const pricing = config.data?.pricing ?? {}

  return (
    <>
      <div className="head">
        <div className="row title">
          <h1>模型列表</h1>
          <span className="tag">只读 · 配置来自 gateway.yaml，修改需编辑并重启</span>
        </div>
      </div>
      <div className="box">
        {config.isLoading ? (
          <Empty text="加载中…" />
        ) : models.length === 0 ? (
          <Empty text="没有配置模型" />
        ) : (
          <div className="tablewrap">
            <table>
              <thead>
                <tr><th>模型别名</th><th>路由目标（供应商 / 真实模型）</th><th>输入价格 / M</th><th>输出价格 / M</th></tr>
              </thead>
              <tbody>
                {models.map(([alias, m]) => (
                  <tr key={alias}>
                    <td><strong className="mono">{alias}</strong><br /><small>{m.strategy === 'priority' ? '优先级' : '加权轮询'}</small></td>
                    <td>
                      {m.routes.map((r, i) => (
                        <div key={`${r.provider}/${r.model}`} className="row" style={{ gap: 6 }}>
                          {i > 0 && <span className="muted">→</span>}
                          <span>{r.provider} / <span className="mono">{r.model}</span></span>
                          {m.strategy !== 'priority' && <small>×{r.weight}</small>}
                        </div>
                      ))}
                    </td>
                    <td>{pricing[m.routes[0]?.model ?? ''] ? `$${pricing[m.routes[0]!.model]!.input_per_million}` : '—'}</td>
                    <td>{pricing[m.routes[0]?.model ?? ''] ? `$${pricing[m.routes[0]!.model]!.output_per_million}` : '—'}</td>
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
