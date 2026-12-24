import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import { usePeriod } from '../../hooks/usePeriod'
import type { FlowGroup } from '../../types/usage'

export interface SankeyNode {
  /** 列：0=调用方 1=模型别名 2=供应商 */
  column: 0 | 1 | 2
  key: string
  label: string
  requests: number
}

export interface SankeyFlow {
  from: string
  to: string
  requests: number
  /** 颜色索引（稳定取模即可） */
  color: number
}

export interface SankeyView {
  nodes: SankeyNode[]
  flows: SankeyFlow[]
  total: number
}

const COLORS = ['#386af2', '#0baa98', '#ee903c', '#8b5cf6', '#e15562']
const COLUMN_NAMES = ['调用方', '模型别名', '供应商']

// 同一批记录同时生成节点和连线，避免混用全量聚合与采样计数。
export function buildSankeyView(rows: FlowGroup[]): SankeyView {
  const nodes = new Map<string, SankeyNode>()
  const flows = new Map<string, SankeyFlow>()
  function node(column: SankeyNode['column'], label: string, count: number) {
    const key = column + ':' + label
    const item = nodes.get(key) ?? { column, key, label, requests: 0 }
    item.requests += count
    nodes.set(key, item)
    return key
  }
  function link(from: string, to: string, count: number) {
    const key = JSON.stringify([from, to])
    const flow = flows.get(key) ?? { from, to, requests: 0, color: flows.size % COLORS.length }
    flow.requests += count
    flows.set(key, flow)
  }
  for (const row of rows) {
    const caller = node(0, row.api_key_hash, row.requests)
    const model = node(1, row.requested_model, row.requests)
    link(caller, model, row.requests)
    if (row.provider) link(model, node(2, row.provider, row.requests), row.requests)
  }
  return {
    nodes: [...nodes.values()],
    flows: [...flows.values()],
    total: rows.reduce((sum, r) => sum + r.requests, 0),
  }
}

// ── 几何（原型 coords/band 的直译）─────────────────────────────────────
/** 每列节点的 y 起点：垂直居中排布（gap 为列内间距比例） */
function coords(sizes: number[], gap: number, height: number): number[] {
  const sum = sizes.reduce((a, b) => a + b, 0)
  let p = (height - sum - gap * (sizes.length - 1)) / 2
  return sizes.map((v) => {
    const a = p
    p += v + gap
    return a
  })
}

/** 一条流量带的贝塞尔 path（原型 band() 的模板直译） */
function bandPath(x: number, y: number, x2: number, y2: number, h: number): string {
  const d = (x2 - x) * 0.45
  return (
    `M${x} ${y} C${x + d},${y} ${x2 - d},${y2} ${x2},${y2} ` +
    `v${h} C${x2 - d},${y2 + h} ${x + d},${y + h} ${x},${y + h} Z`
  )
}

// ── 组件 ──────────────────────────────────────────────────────────────
export function SankeyChart({ view }: { view: SankeyView }) {
  const wrapRef = useRef<HTMLDivElement>(null)
  const [size, setSize] = useState({ w: 0, h: 0 })
  const [hover, setHover] = useState<string | null>(null)
  const [tip, setTip] = useState<{ x: number; y: number; text: string } | null>(null)
  const navigate = useNavigate()
  const [period] = usePeriod()
  const maxCount = Math.max(...[0, 1, 2].map((c) => view.nodes.filter((n) => n.column === c).length))

  // ResizeObserver 替代原型的 window resize 事件
  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    const ro = new ResizeObserver(() => {
      setSize({ w: el.clientWidth, h: el.clientHeight })
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const geom = useMemo(() => {
    const { w, h } = size
    if (!w || !h || !view.total) return null
    const sm = window.innerWidth <= 720
    const mid = window.innerWidth <= 1120
    // 三列的 x 坐标（原型：左列锚点、中列右缘、右列锚点）
    const ax = sm ? 68 : 140
    const mx = w * (sm ? 0.45 : 0.48)
    const rx = sm ? 32 : mid ? 48 : 60
    const bx = w - (sm ? 98 : mid ? 168 : 188)

    // 每列节点目标高度（k 系数：占比 × 可用高度；55% 给内容留呼吸）
    const k = Math.min(h * 0.55, 150) / view.total
    const colNodes = (c: 0 | 1 | 2) => view.nodes.filter((n) => n.column === c)
    const sizes = (c: 0 | 1 | 2) => colNodes(c).map((n) => Math.max(n.requests * k, 6))
    const gap = 56
    const ys = ([0, 1, 2] as const).map((c) => coords(sizes(c), gap, h))

    // 节点 key → (y, height)，边的两端从这里取
    const layout = new Map<string, { y: number; h: number; col: 0 | 1 | 2; idx: number }>()
    ;([0, 1, 2] as const).forEach((c) => {
      const heights = sizes(c)
      colNodes(c).forEach((n, i) => {
        const y = ys[c]?.[i] ?? 0
        layout.set(n.key, { y, h: heights[i] ?? 6, col: c, idx: i })
      })
    })

    // 节点下方累计偏移（同源边的堆叠起点）
    const offset = new Map<string, number>()
    const takeOffset = (key: string) => offset.get(key) ?? 0
    const pushOffset = (key: string, delta: number) => {
      offset.set(key, (offset.get(key) ?? 0) + delta)
    }

    const bands = view.flows.flatMap((f) => {
      const from = layout.get(f.from)
      const to = layout.get(f.to)
      if (!from || !to) return []
      const fh = f.requests * k
      const x1 = from.col === 0 ? ax : mx + rx
      const x2 = from.col === 0 ? mx - rx : bx
      const y1 = from.y + takeOffset('out:' + f.from)
      pushOffset('out:' + f.from, fh)
      const y2 = to.y + takeOffset(f.to)
      pushOffset(f.to, fh)
      return {
        key: `${f.from}|${f.to}`,
        path: bandPath(x1, y1, x2, y2, fh),
        color: f.color,
        from: f.from,
        to: f.to,
      }
    })

    return { ax, bx, ys, sizes, colNodes, bands, layout }
  }, [size, view])

  if (!view.total || !view.nodes.length) {
    return (
      <div className="flowarea" style={{ display: 'grid', placeItems: 'center', minHeight: 240 }}>
        <span className="muted">当前时间范围内没有调用数据</span>
      </div>
    )
  }

  const hovered = hover

  return (
    <div className="flowarea">
      <div className="colnames">
        <span>{COLUMN_NAMES[0]}</span>
        <span>{COLUMN_NAMES[1]}</span>
        <span>{COLUMN_NAMES[2]}</span>
      </div>
      <div className="flowScroll">
        <div className="ribbons" ref={wrapRef} style={{ minHeight: maxCount * 66 + 130 }}>
          {geom && size.w > 0 && (
            <>
              <svg viewBox={`0 0 ${size.w} ${size.h}`} style={{ position: 'absolute', inset: 0 }}>
                {geom.bands.map((b) => (
                  <path
                    key={b.key}
                    className="ribbon"
                    d={b.path}
                    fill={COLORS[b.color]}
                    opacity={
                      hovered == null
                        ? 0.34
                        : hovered === b.key || hovered.includes(b.from) || hovered.includes(b.to)
                          ? 0.68
                          : 0.13
                    }
                    onMouseMove={(e) => {
                      const n = view.flows.find((f) => `${f.from}|${f.to}` === b.key)?.requests ?? 0
                      setTip({ x: e.nativeEvent.offsetX, y: e.nativeEvent.offsetY, text: `${n} 次请求` })
                    }}
                    onMouseEnter={() => setHover(b.key)}
                    onMouseLeave={() => {
                      setHover(null)
                      setTip(null)
                    }}
                  />
                ))}
                <g pointerEvents="none">
                  {view.nodes.map((n) => {
                    const lay = geom.layout.get(n.key)!
                    const x = n.column === 0 ? geom.ax : n.column === 2 ? geom.bx : 0
                    return n.column !== 1 ? (
                      <rect
                        key={n.key}
                        x={x - 2.5}
                        y={lay.y}
                        width={5}
                        height={lay.h}
                        rx={2.5}
                        fill={COLORS[lay.idx % COLORS.length]}
                      />
                    ) : null
                  })}
                </g>
              </svg>
              {view.nodes.map((n) => {
                const lay = geom.layout.get(n.key)!
                const yMid = lay.y + lay.h / 2
                const cls = `node ${['a', 'r', 'm'][n.column]}`
                return (
                  <button
                    type="button"
                    key={n.key}
                    className={cls}
                    title={n.label}
                    style={
                      {
                        position: 'absolute',
                        left: n.column === 0 ? 0 : n.column === 2 ? 'auto' : 'var(--middle)',
                        right: n.column === 2 ? 0 : 'auto',
                        transform: n.column === 1 ? 'translate(-50%, -50%)' : 'translateY(-50%)',
                        top: yMid,
                        '--h': `${Math.max(48, lay.h + 6)}px`,
                        '--tone': COLORS[lay.idx % COLORS.length],
                      } as React.CSSProperties
                    }
                    onClick={() => {
                      // 点击节点 → 日志页带筛选（query 形状与 LogsPage 约定）
                      const param =
                        n.column === 0
                          ? `caller=${encodeURIComponent(n.label)}`
                          : n.column === 1
                            ? `model=${encodeURIComponent(n.label)}`
                            : `provider=${encodeURIComponent(n.label)}`
                      navigate(`/logs?period=${period}&${param}`)
                    }}
                    onMouseEnter={() => setHover(null)}
                  >
                    <span>
                      {n.label}
                      <small>{n.requests.toLocaleString('en-US')}</small>
                    </span>
                  </button>
                )
              })}
              {tip && (
                <div
                  className="tip"
                  style={{ position: 'absolute', left: tip.x + 12, top: tip.y + 12, pointerEvents: 'none' }}
                >
                  {tip.text}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  )
}
