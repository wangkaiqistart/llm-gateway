// ============================================================================
// 调用详情抽屉：行点击展开右侧抽屉，展示 23 列账本中排障相关的全部字段
// （FR-016）：request_id、指纹、请求/最终模型、供应商、状态、耗时、TTFT、
// Token 细分、成本、重试/fallback 次数、错误类型 + 执行时间线视觉。
// ============================================================================

import { useState } from 'react'
import { DrawerShell, Icon, StatusTag } from '../../components/basics'
import { fmtInt, fmtLatency, fmtUsd } from '../../lib/format'
import type { UsageEvent } from '../../types/usage'

export function LogDetailDrawer({ row, onClose }: { row: UsageEvent; onClose: () => void }) {
  const [copied, setCopied] = useState(false)

  async function copyRequestId() {
    if (!row.request_id) return
    await navigator.clipboard.writeText(row.request_id)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  const ok = row.status === 'success'

  return (
    <DrawerShell title="调用详情" onClose={onClose}>
      <div className="detail">
        <span>Request ID</span>
        <span className="row">
          <span className="mono">{row.request_id ?? '—'}</span>
          {row.request_id && (
            <button type="button" className="icon" title="复制 Request ID" aria-label="复制 Request ID" onClick={copyRequestId}>
              <Icon name={copied ? 'check' : 'copy'} />
            </button>
          )}
        </span>
        <span>调用方指纹</span>
        <span className="mono">{row.api_key_hash}</span>
        <span>接口</span>
        <span className="mono">{row.endpoint}</span>
        <span>请求模型</span>
        <span className="mono">{row.model_alias ?? '—'}</span>
        <span>最终模型</span>
        <span>{row.upstream_model ? `${row.provider} / ${row.upstream_model}` : '—'}</span>
        <span>状态</span>
        <span>
          <StatusTag
            text={ok ? '成功' : row.status === 'cancelled' ? '已取消' : '失败'}
            tone={ok ? 'good' : row.status === 'cancelled' ? 'warn' : 'bad'}
          />
          {row.http_status != null && <small className="muted"> HTTP {row.http_status}</small>}
        </span>
        <span>流式</span>
        <span>{row.stream ? '是' : '否'}</span>
        <span>总耗时</span>
        <span>{fmtLatency(row.total_latency_ms)}</span>
        <span>首 Token 延迟</span>
        <span>{fmtLatency(row.first_token_ms)}</span>
        <span>输入 Token</span>
        <span>{fmtInt(row.input_tokens)}</span>
        <span>输出 Token</span>
        <span>{fmtInt(row.output_tokens)}</span>
        <span>缓存 Token</span>
        <span>{fmtInt(row.cached_tokens)}</span>
        <span>预估费用</span>
        <span>{fmtUsd(row.cost_usd)}</span>
        <span>重试次数</span>
        <span>{fmtInt(row.retries)}</span>
        <span>故障转移次数</span>
        <span>{fmtInt(row.fallbacks)}</span>
        <span>错误类型</span>
        <span className="mono">{row.error_type ?? '—'}</span>
        <span>Prompt 版本</span>
        <span>{row.prompt_id ? `${row.prompt_id} v${row.prompt_version}` : '—'}</span>
      </div>

      <h3>执行时间线</h3>
      <div className="timeline">
        <div className="event">
          <strong className="mono">{row.created_at}</strong>
          <p>接收请求，鉴权与限流检查通过</p>
        </div>
        {(row.retries ?? 0) > 0 && (
          <div className="event">
            <strong className="mono">+重试</strong>
            <p>同路由重试 {row.retries} 次（指数退避）</p>
          </div>
        )}
        {(row.fallbacks ?? 0) > 0 && (
          <div className="event">
            <strong className="mono">+切换</strong>
            <p>故障转移 {row.fallbacks} 次，最终路由 {row.provider ?? '无可用供应商'}</p>
          </div>
        )}
        <div className="event">
          <strong className="mono">+{fmtLatency(row.total_latency_ms)}</strong>
          <p>
            请求{ok ? '完成' : row.status === 'cancelled' ? '被客户端取消' : '失败'}
            ，用量已记录{row.first_token_ms != null ? `（首 Token ${fmtLatency(row.first_token_ms)}）` : ''}
          </p>
        </div>
      </div>
    </DrawerShell>
  )
}
