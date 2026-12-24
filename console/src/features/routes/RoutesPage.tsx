import { fetchRecent } from '../../api/usage'
import { attemptsFrom, attemptLabel, switches } from '../logs/attempts'
import { fmtTime, fmtLatency } from '../../lib/format'
import { Link } from 'react-router'
import { useQuery } from '@tanstack/react-query'
import { fetchRoutesStatus } from '../../api/routes'
import { routesStatusKey } from '../../api/keys'
import { QueryPanel } from '../../components/widgets'
import { Empty, Icon, StatusTag } from '../../components/basics'

export function RoutesPage() {
  const status = useQuery({
    queryKey: routesStatusKey,
    queryFn: fetchRoutesStatus,
    retry: 1,
    refetchInterval: 30_000,
  })

  const recent = useQuery({
    queryKey: ['usage', 'recent', 'route-trace'],
    queryFn: () => fetchRecent(100),
    refetchInterval: 30000,
    retry: 1,
  })
  const models = Object.entries(status.data?.models ?? {})
  const circuits = Object.entries(status.data?.circuits ?? {})

  return (
    <>
      <div className="head">
        <div className="row title">
          <h1>模型路由</h1>
          <Link className="btn" to="/settings/runtime?tab=models">
            动态配置
          </Link>
        </div>
      </div>

      <QueryPanel query={status}>
        {models.length === 0 ? (
          <Empty text="没有配置模型路由" />
        ) : (
          <div className="routes">
            {models.map(([alias, route]) => {
              const calls =
                recent.data?.data.filter(
                  (r) => r.requested_model === alias || r.requested_model.startsWith(alias + '::'),
                ) ?? []
              const hit = calls.find((r) => r.status === 'success')
              const switched = calls.find((r) => switches(r) > 0)
              const trace = switched ? attemptsFrom(switched) : []
              return (
                <section className="box" key={alias}>
                  <div className="boxhead">
                    <div className="row">
                      <span className="appmark" style={{ background: 'var(--soft)', color: 'var(--blue)' }}>
                        <Icon name="workflow" />
                      </span>
                      <h2 className="mono">{alias}</h2>
                      {alias === status.data?.default_model && <span className="tag good">默认</span>}
                    </div>
                    <span className="tag">{route.strategy === 'priority' ? '优先级路由' : '加权轮询'}</span>
                  </div>
                  <div className="chain">
                    {route.routes.map((target, i) => (
                      <div className="targets" key={`${target.provider}/${target.model}`} style={{ flex: 1 }}>
                        <div className="target">
                          <div className="between">
                            <strong>{target.provider}</strong>
                            {route.strategy === 'weighted_round_robin' && (
                              <span className="tag">
                                {((target.weight * 100) / route.routes.reduce((s, r) => s + r.weight, 0)).toFixed(
                                  1,
                                )}
                                %
                              </span>
                            )}
                            {route.strategy === 'priority' && i === 0 && <span className="tag good">首选</span>}
                            {route.strategy === 'priority' && i > 0 && <span className="tag">备选 {i}</span>}
                          </div>
                          <div className="mono small" style={{ marginTop: 8 }}>
                            {target.model}
                          </div>
                          <div className="between small" style={{ marginTop: 8 }}>
                            <span>权重 {target.weight}</span>
                            <span className="tag">{target.api === 'both' ? 'Chat · Responses' : target.api}</span>
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                  <div className="pad stack">
                    {recent.isError ? (
                      <span className="warn">调用记录加载失败</span>
                    ) : recent.isPending ? (
                      <small>加载调用记录…</small>
                    ) : (
                      <>
                        <small>
                          最近 100 条网关调用中 ·{' '}
                          {hit
                            ? '最近成功命中 ' +
                              hit.provider +
                              ' / ' +
                              hit.upstream_model +
                              ' · ' +
                              fmtTime(hit.created_at)
                            : '暂无成功命中'}
                        </small>
                        {switched && (
                          <details>
                            <summary style={{ cursor: 'pointer' }}>
                              最近一次故障切换 · {switches(switched)} 次 ·{' '}
                              {switched.status === 'success' ? '成功' : '未成功'} · {fmtTime(switched.created_at)}
                            </summary>
                            {trace.map((a, i) => (
                              <div key={i} className="row wrap">
                                <span>
                                  {i + 1}. {a.provider} / {a.model}
                                </span>
                                <span className={a.result === 'success' ? 'good' : 'bad'}>{attemptLabel(a)}</span>
                                <small>{fmtLatency(a.elapsed_ms)}</small>
                              </div>
                            ))}
                            {switched.request_id && (
                              <Link
                                to={
                                  '/logs?' +
                                  new URLSearchParams({ q: switched.request_id, detail: switched.request_id })
                                }
                              >
                                查看切换详情
                              </Link>
                            )}
                          </details>
                        )}
                      </>
                    )}
                  </div>
                </section>
              )
            })}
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
                    {c.failures > 0 && <small className={c.open ? 'bad' : 'warn'}>连续失败 {c.failures}</small>}
                    <StatusTag text={c.open ? '熔断打开' : '正常'} tone={c.open ? 'bad' : 'good'} />
                  </span>
                </div>
              ))
            )}
          </div>
        </section>
      </QueryPanel>
    </>
  )
}
