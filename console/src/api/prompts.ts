// ============================================================================
// Prompt API：既有 5 端点 + specs/003 新增的激活/归档两端点。
// 契约见 specs/003 contracts/prompt-management-api.md（行为矩阵同源）。
// 鉴权注意：/v1/prompts 走业务 Key（Identity）——Playground 场景由调用方
// 传 Authorization；控制台 Prompt 页则使用管理员会话代理读写
// （specs/003 沿用 specs/002 的会话 Cookie 通道——/v1/prompts 的 Identity
// 在开发模式下放行；生产部署下控制台管理 Prompt 的鉴权通道见 README 边界）。
// ============================================================================

import { api } from './client'
import type {
  PromptCreateRequest,
  PromptRecord,
  PromptRenderRequest,
} from '../types/prompt'

/** 列出全部模板的全部版本（后端过滤 archived=0；按 id 升序、版本降序） */
export function listPrompts(): Promise<PromptRecord[]> {
  return api<PromptRecord[]>('/v1/prompts')
}

/** 查询单个模板：不传 version = 激活版本（归档模板按 ID 仍可查） */
export function getPrompt(id: string, version?: number): Promise<PromptRecord> {
  const q = version != null ? `?version=${version}` : ''
  return api<PromptRecord>(`/v1/prompts/${encodeURIComponent(id)}${q}`)
}

/** 创建新版本（activate 默认 true 立即激活；归档模板 422 prompt_archived） */
export function createPromptVersion(body: PromptCreateRequest): Promise<PromptRecord> {
  return api<PromptRecord>('/v1/prompts', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

/** 渲染预览（缺变量/语法错 → 422，message 为后端原文）。
 *  注意：HTTP 端点返回扁平形状 {id, version, role, content}（app/api/routes.py
 *  的 render_prompt），与 repository 内部的 (PromptRecord, str) 不同 */
export async function renderPrompt(
  id: string,
  body: PromptRenderRequest,
): Promise<{ id: string; version: number; role: string; content: string }> {
  return api(`/v1/prompts/${encodeURIComponent(id)}/render`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

/** 激活指定历史版本（幂等；版本不存在 404；归档模板 422） */
export function activatePromptVersion(id: string, version: number): Promise<PromptRecord> {
  return api<PromptRecord>(`/v1/prompts/${encodeURIComponent(id)}/activate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ version }),
  })
}

/** 归档模板（软删除，幂等 204；不可逆——恢复 = 新建同内容模板） */
export function archivePrompt(id: string): Promise<void> {
  return api<void>(`/v1/prompts/${encodeURIComponent(id)}`, { method: 'DELETE' })
}
