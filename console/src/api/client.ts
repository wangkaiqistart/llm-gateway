// ============================================================================
// 前端统一 API 客户端：唯一的后端出入口。
//
// 职责：
//   - fetch 封装：credentials:'include'（同源部署 + Vite dev proxy 下 Cookie
//     自动往返，登录会话的 HttpOnly Cookie 由此携带）
//   - mock 分发：仅 DEV 构建且 VITE_API_MODE=mock 时走本地模拟层（R-10 双保险：
//     import.meta.env.DEV 守卫 + 生产构建恒为 live，mock 代码不进产物）
//   - 错误归一化：非 2xx 一律抛 ApiError（解析网关的 OpenAI 风格错误体）
//   - 401 全局拦截：非 /admin/session 路径收到 401 → 调用 onUnauthorized 回调
//     （App.tsx 注入：清 Query 缓存并跳登录页，FR-011）。登录自身的 401 是
//     “密钥错误”正常分支，不触发拦截（防死循环）
// ============================================================================

/** 后端错误体（OpenAI 风格 {"error": {message, type, param, code}}）的解析结果 */
export class ApiError extends Error {
  readonly status: number
  readonly code: string | null

  constructor(status: number, message: string, code: string | null) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

// 401 拦截回调：App.tsx 在启动时注册（清缓存 + 跳登录页）
let onUnauthorized: (() => void) | null = null

export function setUnauthorizedHandler(handler: () => void): void {
  onUnauthorized = handler
}

// mock 层延迟引入：生产构建中 import.meta.env.DEV 为 false 时，
// 这段条件分支连同 mocks 模块一起被 tree-shaking 掉（SC-007 产物零命中的保证）
const MOCK = import.meta.env.DEV && import.meta.env.VITE_API_MODE === 'mock'

async function mockFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const { handleMock } = await import('../mocks/handlers')
  return handleMock<T>(path, init)
}

/** 发起 API 请求并解析 JSON 响应；失败抛 ApiError */
export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  if (MOCK) return mockFetch<T>(path, init)
  let res: Response
  try {
    res = await fetch(path, { ...init, credentials: 'include' })
  } catch (err) {
    // fetch 只在网络层失败（连不上/中断）时 reject TypeError；
    // 4xx/5xx 都是正常 resolve——这里把网络错误归一成无 status 的 ApiError，
    // 登录页据此提示“无法连接网关”而不是误报密钥错误
    throw new ApiError(0, err instanceof Error ? err.message : '网络错误', 'network_error')
  }
  if (res.status === 401 && !path.startsWith('/admin/session')) {
    // 会话过期/丢失：全局拦截（登录端点自身的 401 除外）
    onUnauthorized?.()
    throw new ApiError(401, '会话已失效', 'session_invalid')
  }
  if (!res.ok) {
    // 解析 OpenAI 风格错误体；解析失败（如网关返回非 JSON）时退化为状态码文案
    let message = `请求失败（HTTP ${res.status}）`
    let code: string | null = null
    try {
      const body = (await res.json()) as { error?: { message?: string; code?: string } }
      if (body.error?.message) message = body.error.message
      code = body.error?.code ?? null
    } catch {
      // 保持默认文案
    }
    throw new ApiError(res.status, message, code)
  }
  // 204 No Content（登出端点）没有响应体
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}
