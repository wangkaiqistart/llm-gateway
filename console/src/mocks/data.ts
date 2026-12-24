// ============================================================================
// mock 种子数据：从 docs/console 原型的 logData/summary 数组平移改写，
// 形状对齐后端真实响应（types/usage.ts）——mock 与 live 共用同一套类型，
// 防止契约漂移。仅 DEV 构建 + VITE_API_MODE=mock 时被引用（见 api/client.ts）。
// ============================================================================

import type { UsageEvent, UsageSummary } from '../types/usage'
import type { RoutesStatus } from '../types/routes'
import type { SessionInfo } from '../types/session'

// 生成过去 24 小时内均匀分布的时间戳，保持“最近调用”语义
function hoursAgo(h: number): string {
  return new Date(Date.now() - h * 3600_000).toISOString().replace('Z', '+00:00')
}

/** 原型 logData 的 10 行改写为 UsageEvent 形状（指纹代替应用名） */
export const mockRecent: UsageEvent[] = [
  ['0.42', 'smart', 'openai', 'gpt-5.4', 'success', 4860, 1840, 0.0094, 0],
  ['1.10', 'fast', 'deepseek', 'deepseek-flash', 'success', 2140, 920, 0.0011, 0],
  ['0.39', 'smart', 'deepseek', 'deepseek-flash', 'success', 3820, 4620, 0.0068, 1],
  ['0.28', 'vision', 'google', 'gemini-2.5-flash', 'success', 8211, 2100, 0.0074, 0],
  ['0.36', 'smart', null, null, 'error', null, 12000, null, 2],
  ['0.34', 'fast', 'openai', 'gpt-5.4-mini', 'success', 1640, 740, 0.0007, 0],
  ['0.32', 'vision', 'google', 'gemini-2.5-flash', 'success', 6100, 1760, 0.0056, 0],
  ['0.29', 'smart', 'openai', 'gpt-5.4', 'success', 5309, 2410, 0.0102, 0],
  ['0.25', 'fast', 'deepseek', 'deepseek-flash', 'success', 2318, 3180, 0.0029, 1],
  ['0.21', 'vision', 'google', 'gemini-2.5-flash', 'success', 3804, 1330, 0.0031, 0],
].map(([caller, alias, provider, upstream, status, tokens, latency, cost, retries], i) => ({
  request_id: `req_mock_${String(i + 1).padStart(4, '0')}`,
  created_at: hoursAgo(Number(caller as string)),
  api_key_hash: `a1b2c3d4e5f6${String(410 + (i % 3) * 7).padStart(4, '0')}`,
  endpoint: '/v1/chat/completions',
  requested_model: alias as string,
  provider: provider as string | null,
  upstream_model: upstream as string | null,
  status: status as UsageEvent['status'],
  status_code: status === 'success' ? 200 : 502,
  error_type: status === 'error' ? 'upstream_error' : null,
  error_message: status === 'error' ? '上游 502' : null,
  input_tokens: tokens === null ? 0 : Math.floor((tokens as number) * 0.8),
  output_tokens: tokens === null ? 0 : Math.ceil((tokens as number) * 0.2),
  cached_tokens: 0,
  cost_usd: cost as number,
  latency_ms: latency as number,
  first_token_ms: latency === null ? null : Math.floor((latency as number) * 0.2),
  retries: retries as number,
  fallbacks: retries as number,
  prompt_id: null,
  prompt_version: null,
  stream: i % 3 === 0 ? 1 : 0,
}))

const group = (
  key: string,
  requests: number,
  error: number,
  cost: number,
  inTok: number,
  outTok: number,
): UsageSummary['groups'][number] => ({
  key,
  requests,
  success: requests - error,
  error,
  cancelled: 0,
  error_rate: error / requests,
  input_tokens: inTok,
  output_tokens: outTok,
  cached_tokens: 0,
  cost_usd: cost,
  latency_ms: { p50: 1840, p95: 4620, p99: 12000 },
  ttft_ms: { p50: 368, p95: 924, p99: 2400 },
})

/** 三维聚合的 mock（数值与 mockRecent 同量级即可，不追求逐行可对账） */
export const mockSummary = (groupBy: 'model' | 'provider' | 'caller'): UsageSummary => {
  const by: Record<typeof groupBy, UsageSummary['groups']> = {
    model: [group('fast', 3, 0, 0.0047, 6378, 1740), group('smart', 4, 1, 0.0264, 11811, 8870), group('vision', 3, 0, 0.0161, 18115, 5190)],
    provider: [group('deepseek', 3, 0, 0.0108, 8278, 8740), group('google', 3, 0, 0.0161, 18115, 5190), group('openai', 3, 0, 0.0199, 11809, 4990)],
    caller: [group('a1b2c3d4e5f60410', 4, 1, 0.0264, 15400, 13270), group('a1b2c3d4e5f60417', 3, 0, 0.0047, 6378, 1740), group('a1b2c3d4e5f60424', 3, 0, 0.0161, 14526, 1790)],
  }
  const base: UsageSummary = { since: null, until: null, group_by: groupBy, groups: by[groupBy] }
  if (groupBy === 'provider') base.unattributed_requests = 1
  return base
}

/** /admin/routes 的 mock：三个供应商，deepseek 熔断打开演示徽标 */
export const mockRoutes: RoutesStatus = {
  models: {
    fast: {
      strategy: 'weighted_round_robin',
      routes: [
        { provider: 'openai', model: 'gpt-5.4-mini', weight: 3, api: 'chat' },
        { provider: 'deepseek', model: 'deepseek-flash', weight: 1, api: 'chat' },
      ],
    },
    smart: {
      strategy: 'priority',
      routes: [
        { provider: 'openai', model: 'gpt-5.4', weight: 1, api: 'chat' },
        { provider: 'deepseek', model: 'deepseek-flash', weight: 1, api: 'chat' },
      ],
    },
    vision: {
      strategy: 'priority',
      routes: [{ provider: 'google', model: 'gemini-2.5-flash', weight: 1, api: 'chat' }],
    },
  },
  circuits: {
    deepseek: { failures: 3, open: true },
    google: { failures: 0, open: false },
    openai: { failures: 0, open: false },
  },
}

/** 会话 mock：登录态保存在模块变量里，模拟服务端内存会话 */
let mockSession: SessionInfo | null = null

export const mockSignIn = (key: string): SessionInfo | null => {
  // 演示口令与原型一致：demo 或 gw-admin- 前缀
  if (key !== 'demo' && !key.startsWith('gw-admin-')) return null
  mockSession = {
    name: '管理员',
    role: 'admin',
    fingerprint: 'a1b2c3d4e5f60718',
    expires_at: new Date(Date.now() + 24 * 3600_000).toISOString(),
  }
  return mockSession
}

export const mockSignOut = (): void => {
  mockSession = null
}

export const currentMockSession = (): SessionInfo | null => mockSession

// ── Prompt 管理 mock（specs/003 US3）──────────────────────────────────
import type { PromptRecord } from '../types/prompt'

/** 模板存储（模块内存——页面刷新即重置，与演示语义一致） */
const promptStore: PromptRecord[] = [
  { id: 'waybill-analyzer', version: 2, name: '运单异常分析', description: '分析运单异常原因',
    role: 'system', content: '请分析运单 {{ waybill_no }} 的异常原因，用 {{ language }} 给出建议。',
    is_active: true, created_at: hoursAgo(26), archived: false },
  { id: 'waybill-analyzer', version: 1, name: '运单异常分析', description: '分析运单异常原因',
    role: 'system', content: '请分析运单 {{ waybill_no }} 的异常原因。',
    is_active: false, created_at: hoursAgo(50), archived: false },
  { id: 'code-review', version: 1, name: '代码审查', description: null,
    role: 'system', content: '请审查这段 {{ language }} 代码，指出影响运行的问题。',
    is_active: true, created_at: hoursAgo(72), archived: false },
]

export function mockPromptList(): PromptRecord[] {
  return promptStore.filter((p) => !p.archived)
}

export function mockCreatePrompt(body: Record<string, unknown>): PromptRecord {
  const id = String(body.id ?? '')
  const existing = promptStore.filter((p) => p.id === id)
  const version = existing.length ? Math.max(...existing.map((p) => p.version)) + 1 : 1
  const record: PromptRecord = {
    id, version,
    name: String(body.name ?? id),
    description: (body.description as string | undefined) ?? null,
    role: String(body.role ?? 'system'),
    content: String(body.content ?? ''),
    is_active: body.activate !== false,
    created_at: new Date().toISOString(),
    archived: false,
  }
  if (record.is_active) {
    for (const p of existing) p.is_active = false
  }
  promptStore.push(record)
  return record
}

export function mockActivate(id: string, version: number): PromptRecord {
  const all = promptStore.filter((p) => p.id === id)
  if (!all.length) throw new ApiErrorMock(404, `Prompt '${id}' was not found`, 'prompt_not_found')
  if (!all.some((p) => p.version === version)) {
    throw new ApiErrorMock(404, `Prompt '${id}' version ${version} was not found`, 'prompt_not_found')
  }
  for (const p of all) p.is_active = p.version === version
  return all.find((p) => p.version === version)!
}

export function mockArchive(id: string): void {
  const all = promptStore.filter((p) => p.id === id)
  if (!all.length) throw new ApiErrorMock(404, `Prompt '${id}' was not found`, 'prompt_not_found')
  for (const p of all) p.archived = true
}

export function mockRender(id: string, variables: Record<string, string>, version?: number): { id: string; version: number; role: string; content: string } {
  const active = promptStore.find(p => p.id === id && !p.archived && (version == null ? p.is_active : p.version === version))
  if (!active) throw new ApiErrorMock(404, `Prompt '${id}' was not found`, 'prompt_not_found')
  let out = active.content
  for (const m of active.content.matchAll(/\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}/g)) {
    const name = m[1]!
    if (!(name in variables)) {
      throw new ApiErrorMock(422, `Prompt rendering failed: 变量 ${name} 缺失（StrictUndefined）`, 'prompt_render_error')
    }
    out = out.replaceAll(m[0], variables[name]!)
  }
  return { id, version: active.version, role: active.role, content: out }
}

// 本文件不能 import api/client（循环依赖），mock 专用错误类
class ApiErrorMock extends Error {
  constructor(
    public status: number,
    message: string,
    public code: string,
  ) {
    super(message)
  }
}

// ── M4：config / models mock ──────────────────────────────────────────
export const mockConfig = {
  service_name: 'llm-gateway',
  environment: 'development',
  api_key_count: 1,
  admin_api_key_count: 1,
  providers: {
    openai: { base_url: 'https://api.openai.com/v1', enabled: true, timeout_seconds: 120, api_key_masked: '***4f2a' },
    deepseek: { base_url: 'https://api.deepseek.com/v1', enabled: true, timeout_seconds: 120, api_key_masked: '' },
    google: { base_url: 'https://generativelanguage.googleapis.com/v1', enabled: false, timeout_seconds: 120, api_key_masked: '***9x2e' },
  },
  models: {
    fast: { strategy: 'weighted_round_robin', routes: [
      { provider: 'openai', model: 'gpt-5.4-mini', weight: 3, api: 'chat' },
      { provider: 'deepseek', model: 'deepseek-flash', weight: 1, api: 'chat' },
    ]},
    smart: { strategy: 'priority', routes: [
      { provider: 'openai', model: 'gpt-5.4', weight: 1, api: 'both' },
      { provider: 'deepseek', model: 'deepseek-flash', weight: 1, api: 'chat' },
    ]},
    vision: { strategy: 'priority', routes: [{ provider: 'google', model: 'gemini-2.5-flash', weight: 1, api: 'chat' }]},
  },
  pricing: {
    'gpt-5.4': { input_per_million: 1.75, output_per_million: 14 },
    'gpt-5.4-mini': { input_per_million: 0.25, output_per_million: 2 },
    'deepseek-flash': { input_per_million: 0.28, output_per_million: 0.42 },
    'gemini-2.5-flash': { input_per_million: 0.3, output_per_million: 2.5 },
  },
  rate_limit: { enabled: true, requests_per_minute: 60, burst: 10 },
  retry: { max_attempts_per_route: 2 },
  circuit_breaker: { failure_threshold: 5, cooldown_seconds: 30 },
  retention: { usage_retention_days: 90, checkpoint_retention_hours: 24 },
  console: { enabled: true, session_ttl_seconds: 86400, login_rate_per_minute: 5 },
  metrics: { enabled: true, auth_required: false },
}

export const mockModels = {
  data: [
    { id: 'fast', created: 0 },
    { id: 'fast::openai::gpt-5.4-mini', created: 0, gateway_alias: 'fast' },
    { id: 'fast::deepseek::deepseek-flash', created: 0, gateway_alias: 'fast' },
    { id: 'smart', created: 0 },
    { id: 'smart::openai::gpt-5.4', created: 0, gateway_alias: 'smart' },
    { id: 'vision', created: 0 },
    { id: 'vision::google::gemini-2.5-flash', created: 0, gateway_alias: 'vision' },
  ],
}
