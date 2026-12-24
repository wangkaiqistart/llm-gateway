// ============================================================================
// mock 层：无后端开发模式的 fetch 拦截（~60 行查表实现，不用 MSW——R-10）。
// 只被 api/client.ts 在 DEV 构建且 VITE_API_MODE=mock 时动态 import，
// 生产构建 tree-shaking 后产物零命中（SC-007）。
//
// 支持的路径表：
//   POST   /admin/session           登录（口令 demo / gw-admin-* 前缀）
//   GET    /admin/session           探活（whoami）
//   DELETE /admin/session           登出
//   GET    /admin/usage             原始记录（忽略 since/until 过滤，返回全部种子）
//   GET    /admin/usage/summary     聚合（按 group_by 分发）
//   GET    /admin/routes            路由与熔断状态
// 延迟 ~400ms 模拟网络；错误路径抛与 client.ts 相同语义的 ApiError。
// ============================================================================

import { ApiError } from '../api/client'
import {
  currentMockSession,
  mockActivate,
  mockConfig,
  mockModels,
  mockArchive,
  mockCreatePrompt,
  mockPromptList,
  mockRecent,
  mockRender,
  mockRoutes,
  mockSignIn,
  mockSignOut,
  mockSummary,
} from './data'

const delay = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

/** 按 path + method 查表分发；类型签名与 client.ts 的 mockFetch 对齐 */
export async function handleMock<T>(path: string, init?: RequestInit): Promise<T> {
  await delay(400)
  const method = (init?.method ?? 'GET').toUpperCase()
  // 去掉 query string 后查表
  const [route = ''] = path.split('?')
  const query = new URLSearchParams(path.split('?')[1] ?? '')

  // ── 会话三端点 ──────────────────────────────────────────────
  if (route === '/admin/session' && method === 'POST') {
    const body = JSON.parse(String(init?.body ?? '{}')) as { key?: string }
    if (!body.key) throw new ApiError(422, 'Invalid request', 'validation_error')
    const session = mockSignIn(body.key)
    if (!session) throw new ApiError(401, '管理密钥不正确或已失效', 'invalid_admin_api_key')
    return session as T
  }
  if (route === '/admin/session' && method === 'GET') {
    const session = currentMockSession()
    if (!session) throw new ApiError(401, '会话已失效', 'session_invalid')
    return session as T
  }
  if (route === '/admin/session' && method === 'DELETE') {
    mockSignOut()
    return undefined as T
  }

  // ── 数据端点 ────────────────────────────────────────────────
  if (route === '/admin/usage') {
    const limit = Number(query.get('limit') ?? 100)
    const offset = Number(query.get('offset') ?? 0)
    const keyword = query.get('q')?.toLowerCase() ?? ''
    const rows = mockRecent.filter(r =>
      (!query.get('status') || r.status === query.get('status')) &&
      (!query.get('caller') || r.api_key_hash === query.get('caller')) &&
      (!query.get('model') || r.requested_model === query.get('model')) &&
      (!query.get('provider') || r.provider === query.get('provider')) &&
      [r.request_id, r.api_key_hash, r.requested_model, r.upstream_model]
        .some(v => v?.toLowerCase().includes(keyword)))
    return { data: rows.slice(offset, offset + limit) } as T
  }
  if(route==='/admin/usage/analytics'){
    const start=Date.parse(query.get('since')!)
    const end=Date.parse(query.get('until')!)
    const step=Number(query.get('bucket_hours'))*3600000
    const buckets=Array.from({length:Math.ceil((end-start)/step)},(_,i)=>({ts:new Date(start+i*step).toISOString(),requests:0,tokens:0,cost:0}))
    const flows=[]
    for(const r of mockRecent){
      const bucket=buckets[Math.floor((Date.parse(r.created_at)-start)/step)]
      if(!bucket) continue
      bucket.requests++
      bucket.tokens+=(r.input_tokens??0)+(r.output_tokens??0)
      bucket.cost+=r.cost_usd??0
      flows.push({...r,requests:1})
    }
    return {buckets,flows,latency:null,ttft:null,tokens_per_second:null,providers:[],traced:0,switched:0} as T
  }
  if (route === '/admin/usage/summary') {
    const groupBy = (query.get('group_by') ?? 'model') as 'model' | 'provider' | 'caller'
    return mockSummary(groupBy) as T
  }
  if (route === '/admin/routes') {
    return mockRoutes as T
  }
  if (route === '/admin/config') {
    return mockConfig as T
  }
  if (route === '/v1/models') {
    return mockModels as T
  }

  // ── Prompt 管理（specs/003 US3）────────────────────────────
  if (route === '/v1/prompts' && method === 'GET') {
    return mockPromptList() as T
  }
  if (route === '/v1/prompts' && method === 'POST') {
    const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, string>
    if (body.id === 'archived-demo') {
      throw new ApiError(422, 'Prompt is archived and frozen', 'prompt_archived')
    }
    return mockCreatePrompt(body) as T
  }
  const activateMatch = route.match(/^\/v1\/prompts\/([^/]+)\/activate$/)
  if (activateMatch && method === 'POST') {
    const body = JSON.parse(String(init?.body ?? '{}')) as { version: number }
    return mockActivate(decodeURIComponent(activateMatch[1]!), body.version) as T
  }
  const promptMatch = route.match(/^\/v1\/prompts\/([^/]+)(?:\?.*)?$/)
  if (promptMatch && method === 'DELETE') {
    mockArchive(decodeURIComponent(promptMatch[1]!))
    return undefined as T
  }
  if (method === 'POST' && /^\/v1\/prompts\/[^/]+\/render$/.test(route)) {
    const id = decodeURIComponent(route.slice('/v1/prompts/'.length, -'/render'.length))
    const body = JSON.parse(String(init?.body ?? '{}')) as { variables: Record<string, string>; version?: number }
    return mockRender(id, body.variables ?? {}, body.version) as T
  }

  throw new ApiError(404, `mock 层未实现的路径：${method} ${route}`, 'not_implemented')
}
