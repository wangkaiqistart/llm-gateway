import type { Analytics, Quantiles } from '../../types/usage'
import { fmtLatency, fmtPct, fmtInt } from '../../lib/format'

function quantiles(values: Quantiles | null) {
  return values ? [values.p50, values.p95, values.p99].map(fmtLatency).join(' / ') : '—'
}

export function Performance({ data }: { data: Analytics }) {
  const total = data.buckets.reduce((n, b) => n + b.requests, 0)
  if (!total) return null
  return (
    <section className="box">
      <div className="boxhead">
        <h2>性能与可靠性</h2>
        <small>
          完整尝试记录 {fmtInt(data.traced)} / {fmtInt(total)} 条
        </small>
      </div>
      <div className="performanceStats">
        <div>
          总耗时 · P50 / P95 / P99<strong>{quantiles(data.latency)}</strong>
        </div>
        <div>
          首 Token · P50 / P95 / P99<strong>{quantiles(data.ttft)}</strong>
        </div>
        <div>
          流式生成速度<strong>{data.tokens_per_second == null ? '—' : data.tokens_per_second + ' Token/s'}</strong>
        </div>
        <div>
          请求切换供应商比例<strong>{data.traced ? fmtPct(data.switched / data.traced) : '—'}</strong>
        </div>
      </div>
      {data.providers.length > 0 && (
        <div className="tablewrap">
          <table>
            <thead>
              <tr>
                <th>供应商</th>
                <th>尝试次数</th>
                <th>成功率</th>
                <th>超时率</th>
                <th>故障转移率</th>
              </tr>
            </thead>
            <tbody>
              {data.providers.map((p) => (
                <tr key={p.name}>
                  <td>{p.name}</td>
                  <td>{fmtInt(p.attempts)}</td>
                  <td>{fmtPct(p.success / p.attempts)}</td>
                  <td>{fmtPct(p.timeout / p.attempts)}</td>
                  <td>{fmtPct(p.switches / p.attempts)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="pad">
        <small>
          按供应商尝试次数计算，转移指下一次尝试切换到其他供应商。缺少尝试记录的请求不参与比例计算。生成速度按成功流式请求的输出量和首包后耗时估算。
        </small>
      </div>
    </section>
  )
}
