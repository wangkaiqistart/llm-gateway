// ============================================================================
// 模型路由页（M3 真数据只读）：每别名一张链式卡片（策略/主备目标/权重）+
// 供应商熔断徽标。数据：GET /admin/routes（既有端点）；30s 轮询。
// 只读页（FR-005）：修改需编辑 gateway.yaml 并重启，无写入口。
// ============================================================================

import { useQuery } from '@tanstack/react-query'
import { fetchRoutesStatus } from '../../api/routes'
import { routesStatusKey } from '../../api/keys'
import { Empty, Icon, StatusTag } from '../../components/basics'

export function RoutesPage() {
  const status = useQuery({
    queryKey: routesStatusKey,
    queryFn: fetchRoutesStatus,
    refetchInterval: 30_000,
  })

  const models = Object.entries(status.data?.models ?? {})
  const circuits = Object.entries(status.data?.circuits ?? {})

  return (
    <>
      <div className="head">
        <div className="row title">
          <h1>模型路由</h1>
          <span className="tag">只读 · 修改需编辑 gateway.yaml 并重启</span>
        </div>
      </div>

      {status.isLoading ? (
        <Empty text="加载中…" />
      ) : models.length === 0 ? (
        <Empty text="没有配置模型路由" />
      ) : (
        <div className="routes">
          {models.map(([alias, route]) => (
            <section className="box" key={alias}>
              <div className="boxhead">
                <div className="row">
                  <span className="appmark" style={{ background: 'var(--soft)', color: 'var(--blue)' }}>
                    <Icon name="workflow" />
                  </span>
                  <h2 className="mono">{alias}</h2>
                </div>
                <span className="tag">{route.strategy === 'priority' ? '优先级路由' : '加权轮询'}</span>
              </div>
              <div className="chain">
                {route.routes.map((target, i) => (
                  <div className="targets" key={`${target.provider}/${target.model}`} style={{ flex: 1 }}>
                    <div className="target">
                      <div className="between">
                        <strong>{target.provider}</strong>
                        {i === 0 && <span className="tag good">首选</span>}
                        {i > 0 && <span className="tag">备选 {i}</span>}
                      </div>
                      <div className="mono small" style={{ marginTop: 8 }}>{target.model}</div>
                      <div className="between small" style={{ marginTop: 8 }}>
                        <span>权重 {target.weight}</span>
                        <span className="tag">{target.api === 'both' ? 'Chat · Responses' : target.api}</span>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          ))}
        </div>
      )}

      <section className="box" style={{ marginTop: 16 }}>
        <div className="boxhead">
          <h2>供应商熔断状态</h2>
          <small>30 秒自动刷新</small>
        </div>
        <div className="pad stack">
          {circuits.length === 0 ? (
            <Empty text="尚无熔断记录（全部供应商未触发过连续失败）" />
          ) : (
            circuits.map(([provider, c]) => (
              <div className="between" key={provider}>
                <span>{provider}</span>
                <span className="row">
                  {c.failures > 0 && (
                    <small className={c.open ? 'bad' : 'warn'}>连续失败 {c.failures}</small>
                  )}
                  <StatusTag text={c.open ? '熔断打开' : '正常'} tone={c.open ? 'bad' : 'good'} />
                </span>
              </div>
            ))
          )}
        </div>
      </section>
    </>
  )
}
