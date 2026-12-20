// ============================================================================
// Prompt 类型：对照 app/schemas.py 的 PromptCreate/PromptRecord/PromptRender，
// 以及 specs/003 contracts/prompt-management-api.md 的 PromptRecord 扩展（archived）。
// ============================================================================

export interface PromptRecord {
  id: string
  version: number
  name: string
  description: string | null
  role: string
  content: string
  is_active: boolean
  created_at: string
  /** 模板级归档标记（specs/003 新增；list 恒为 false，get 按需返回真实值） */
  archived: boolean
}

export interface PromptCreateRequest {
  id: string
  name: string
  description?: string
  role: string
  content: string
  /** 默认 true：新版本立即成为激活版本 */
  activate?: boolean
}

export interface PromptRenderRequest {
  variables: Record<string, string>
  /** 不传 = 渲染激活版本 */
  version?: number
}

export interface RenderResult {
  prompt: PromptRecord
  rendered: string
}
