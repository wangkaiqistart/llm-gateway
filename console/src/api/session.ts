// ============================================================================
// 会话 API 封装：/admin/session 三端点（契约见 specs/002 contracts/session-api.md）。
// ============================================================================

import { api } from './client'
import type { LoginRequest, SessionInfo } from '../types/session'

/** 登录（创建会话）：成功后服务端 Set-Cookie，浏览器自动保存 */
export function login(body: LoginRequest): Promise<SessionInfo> {
  return api<SessionInfo>('/admin/session', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

/** 探活（whoami）：凭 Cookie 校验会话；401 表示未登录/已过期 */
export function whoami(): Promise<SessionInfo> {
  return api<SessionInfo>('/admin/session')
}

/** 登出（销毁会话）：幂等，204 */
export function logout(): Promise<void> {
  return api<void>('/admin/session', { method: 'DELETE' })
}
