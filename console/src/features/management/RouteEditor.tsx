import { useState } from 'react'
import type { Runtime } from './RuntimePage'

type Route = Runtime['models'][string]['routes'][number]

export function firstRoute(d: Runtime, provider?: string): Route {
  const p =
    provider ??
    Object.keys(d.providers).find(
      (k) => d.providers[k]?.enabled && Object.values(d.catalog[k] ?? {}).some((m) => m.enabled),
    ) ??
    Object.keys(d.providers)[0] ??
    ''
  const entries = Object.entries(d.catalog[p] ?? {})
  const [model, spec] = entries.find(([, m]) => m.enabled) ?? entries[0] ?? []
  return { provider: p, model: model ?? '', api: spec?.api ?? 'chat', weight: 1 }
}

export function RouteEditor({ draft, update }: { draft: Runtime; update: (f: (d: Runtime) => void) => void }) {
  const [drag, start] = useState<{ alias: string; index: number }>()
  return (
    <>
      <label className="field">
        默认模型别名
        <select value={draft.default_model} onChange={(e) => update((d) => (d.default_model = e.target.value))}>
          {!Object.hasOwn(draft.models, draft.default_model) && (
            <option value={draft.default_model}>请选择默认别名</option>
          )}
          {Object.keys(draft.models).map((k) => (
            <option key={k}>{k}</option>
          ))}
        </select>
      </label>
      <small>
        新会话和未传 model
        的请求使用默认别名。拖动左侧序号或点击上移调整顺序。权重占比按可用候选估算，实际分配还受接口、能力及熔断状态影响。
      </small>
      {Object.entries(draft.models).map(([alias, m]) => {
        const weighted = m.strategy === 'weighted_round_robin'
        const active = (r: Route) =>
          draft.providers[r.provider]?.enabled && draft.catalog[r.provider]?.[r.model]?.enabled
        const total = m.routes.reduce((n, r) => n + (active(r) ? r.weight : 0), 0)
        function move(i: number, j: number) {
          if (i === j) return
          update((d) => {
            const rows = d.models[alias]!.routes
            rows.splice(j, 0, ...rows.splice(i, 1))
          })
        }
        return (
          <section className="policy stack" key={alias}>
            <div className="between wrap">
              <div className="row">
                <h3>{alias}</h3>
                {draft.default_model === alias && <span className="tag good">默认</span>}
              </div>
              <div className="row wrap">
                <select
                  aria-label={alias + ' 路由策略'}
                  value={m.strategy}
                  onChange={(e) => update((d) => (d.models[alias]!.strategy = e.target.value))}
                >
                  <option value="priority">按优先级</option>
                  <option value="weighted_round_robin">加权轮询</option>
                </select>
                <button className="btn" onClick={() => update((d) => d.models[alias]!.routes.push(firstRoute(d)))}>
                  添加目标
                </button>
                <button
                  className="link"
                  onClick={() =>
                    update((d) => {
                      delete d.models[alias]
                      if (d.default_model === alias) d.default_model = ''
                    })
                  }
                >
                  移除别名
                </button>
              </div>
            </div>
            <div className="routeChain">
              {m.routes.map((r, i) => (
                <span key={i} className="row">
                  <small>{i ? (weighted ? '+' : '→') : ''}</small>
                  <span className={'tag ' + (active(r) ? '' : 'warn')}>
                    {r.provider} / {r.model}{' '}
                    {!active(r)
                      ? '停用'
                      : weighted && total
                        ? ' · ' + ((100 * r.weight) / total).toFixed(1) + '%'
                        : ''}
                  </span>
                </span>
              ))}
            </div>
            {m.routes.map((r, i) => {
              const spec = draft.catalog[r.provider]?.[r.model]
              function patch(values: Partial<Route>) {
                update((d) => Object.assign(d.models[alias]!.routes[i]!, values))
              }
              return (
                <div
                  className={'routeEdit ' + (drag?.alias === alias ? 'dragging' : '')}
                  key={i}
                  onDragOver={(e) => {
                    if (drag?.alias === alias) e.preventDefault()
                  }}
                  onDrop={(e) => {
                    e.preventDefault()
                    if (drag?.alias === alias) move(drag.index, i)
                    start(undefined)
                  }}
                >
                  <span
                    className="grip"
                    title="拖动排序"
                    draggable
                    onDragStart={(e) => {
                      e.dataTransfer.setData('text/plain', String(i))
                      start({ alias, index: i })
                    }}
                    onDragEnd={() => start(undefined)}
                  >
                    ⠿ {i + 1}
                  </span>
                  <label className="field">
                    供应商 {i + 1}
                    <select
                      value={r.provider}
                      onChange={(e) => patch({ ...firstRoute(draft, e.target.value), weight: r.weight })}
                    >
                      {Object.keys(draft.providers).map((p) => (
                        <option key={p}>{p}</option>
                      ))}
                    </select>
                  </label>
                  <label className="field">
                    上游模型
                    <select
                      value={r.model}
                      onChange={(e) =>
                        patch({ model: e.target.value, api: draft.catalog[r.provider]![e.target.value]!.api })
                      }
                    >
                      {!spec && <option value="">请先登记模型</option>}
                      {Object.keys(draft.catalog[r.provider] ?? {}).map((k) => (
                        <option key={k}>{k}</option>
                      ))}
                    </select>
                  </label>
                  <label className="field">
                    接口
                    <select value={r.api} onChange={(e) => patch({ api: e.target.value })}>
                      {['both', 'chat', 'responses'].map((t) => (
                        <option key={t} disabled={!!spec && spec.api !== 'both' && t !== spec.api}>
                          {t}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="field">
                    权重
                    <input
                      type="number"
                      min={1}
                      max={10000}
                      value={r.weight || ''}
                      onChange={(e) => patch({ weight: Number(e.target.value) })}
                    />
                  </label>
                  <div className="row">
                    <button className="link" disabled={!i} onClick={() => move(i, i - 1)}>
                      上移
                    </button>
                    <button
                      disabled={m.routes.length === 1}
                      className="link"
                      onClick={() => update((d) => d.models[alias]!.routes.splice(i, 1))}
                    >
                      移除目标
                    </button>
                  </div>
                </div>
              )
            })}
          </section>
        )
      })}
    </>
  )
}
