// ============================================================================
// 会话类型：对照 specs/002-console-react/contracts/session-api.md（单一真源）。
// ============================================================================

/** GET /admin/session 与 POST /admin/session 成功响应体 */
export interface SessionInfo {
  /** 单角色固定文案（多管理员命名属 M5+） */
  name: string
  role: string
  /** 登录密钥的 SHA-256 前 16 位指纹 */
  fingerprint: string
  /** ISO 8601 UTC 过期时间（不续期） */
  expires_at: string
}

/** POST /admin/session 请求体 */
export interface LoginRequest {
  key: string
}
