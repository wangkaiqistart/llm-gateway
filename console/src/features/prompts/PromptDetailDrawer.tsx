// ============================================================================
// Prompt 版本历史抽屉：全版本列表 + 激活徽标 + 内容查看 + 激活回滚 + 归档 +
// 渲染预览（动态变量输入框 + 422 错误原文展示）。
// 归档模板的抽屉禁用全部操作（契约行为矩阵）。
// ============================================================================

import { useMemo, useState } from 'react'
import { DrawerShell, Icon, StatusTag } from '../../components/basics'
import { renderPrompt } from '../../api/prompts'
import { ApiError } from '../../api/client'
import type { PromptRecord } from '../../types/prompt'
import { ArchiveConfirm, usePromptMutations } from './PromptsPage'

interface TemplateGroup {
  id: string
  versions: PromptRecord[]
  name: string
  activeVersion: number | null
  role: string
}

/** 从模板内容解析 {{ var }} 占位变量名（去重、保序） */
function extractVariables(content: string): string[] {
  const names: string[] = []
  for (const m of content.matchAll(/\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}/g)) {
    const name = m[1]
    if (name && !names.includes(name)) names.push(name)
  }
  return names
}

export function PromptDetailDrawer({
  template,
  onClose,
  onArchived,
}: {
  template: TemplateGroup
  onClose: () => void
  onArchived: () => void
}) {
  const { activate, archive } = usePromptMutations(template.id, onArchived)
  const [viewVersion, setViewVersion] = useState<number | null>(null)
  const [confirmingArchive, setConfirmingArchive] = useState(false)
  const [previewVars, setPreviewVars] = useState<Record<string, string>>({})
  const [previewResult, setPreviewResult] = useState<string | null>(null)
  const [previewError, setPreviewError] = useState<string | null>(null)
  const [previewPending, setPreviewPending] = useState(false)

  const viewRecord = template.versions.find((v) => v.version === (viewVersion ?? template.activeVersion))
    ?? template.versions[0]
  const archived = viewRecord?.archived ?? false
  const variables = useMemo(
    () => extractVariables(viewRecord?.content ?? ''),
    [viewRecord?.content],
  )

  async function runPreview() {
    if (!viewRecord) return
    setPreviewPending(true)
    setPreviewError(null)
    setPreviewResult(null)
    try {
      const res = await renderPrompt(template.id, {
        variables: previewVars,
        version: viewRecord.version,
      })
      setPreviewResult(res.content)
    } catch (err) {
      // 422（缺变量/语法错/沙箱限制）原样展示后端 message（FR-006 场景 6）
      setPreviewError(err instanceof ApiError ? err.message : err instanceof Error ? err.message : '渲染失败')
    } finally {
      setPreviewPending(false)
    }
  }

  return (
    <DrawerShell title={`${template.name} · 版本历史`} onClose={onClose}>
      <div className="detail">
        <span>模板 ID</span><span className="mono">{template.id}</span>
        <span>角色</span><span className="mono">{template.role}</span>
        <span>版本数</span><span>{template.versions.length}</span>
        <span>当前激活</span>
        <span>{template.activeVersion ? <span className="tag good">v{template.activeVersion}</span> : '—'}</span>
      </div>

      <h3>版本列表</h3>
      <div className="tablewrap">
        <table className="compact">
          <thead>
            <tr><th>版本</th><th>状态</th><th>创建时间</th><th /></tr>
          </thead>
          <tbody>
            {template.versions.map((v) => (
              <tr key={v.version} data-hit tabIndex={0}
                  onClick={() => setViewVersion(v.version)}
                  onKeyDown={(e) => e.key === 'Enter' && setViewVersion(v.version)}>
                <td><span className="mono">v{v.version}</span></td>
                <td>{v.is_active ? <StatusTag text="激活中" tone="good" /> : null}</td>
                <td className="small">{new Date(v.created_at).toLocaleString('zh-CN')}</td>
                <td className="row">
                  {!v.is_active && !archived && (
                    <button
                      type="button"
                      className="btn sm"
                      disabled={activate.isPending}
                      onClick={(e) => {
                        e.stopPropagation()
                        activate.mutate(v.version)
                      }}
                    >
                      激活此版本
                    </button>
                  )}
                  <Icon name="chevron-right" />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h3>内容（v{viewRecord?.version ?? '—'}）</h3>
      <pre>{viewRecord?.content ?? '—'}</pre>

      <h3>渲染预览</h3>
      {variables.length === 0 ? (
        <div className="info">此版本没有变量占位，渲染结果即原文。</div>
      ) : (
        <div className="stack">
          {variables.map((name) => (
            <label className="field" key={name}>
              {name}
              <input
                value={previewVars[name] ?? ''}
                onChange={(e) => setPreviewVars((prev) => ({ ...prev, [name]: e.target.value }))}
                placeholder={`示例值（${name}）`}
              />
            </label>
          ))}
        </div>
      )}
      <div className="actions">
        <button type="button" className="btn primary" onClick={runPreview} disabled={previewPending || archived}>
          {previewPending ? '渲染中…' : '渲染预览'}
        </button>
      </div>
      {previewResult != null && <pre>{previewResult}</pre>}
      {previewError && (
        <div className="err show" style={{ display: 'flex' }}>
          <Icon name="circle-alert" />
          {previewError}
        </div>
      )}

      {archived && <div className="info">此模板已归档：操作全部禁用（历史记录可查）。</div>}

      <hr />
      {confirmingArchive ? (
        <ArchiveConfirm
          pending={archive.isPending}
          onConfirm={() => archive.mutate()}
          onCancel={() => setConfirmingArchive(false)}
        />
      ) : (
        <div className="actions">
          <button type="button" className="btn" disabled={archived} onClick={() => setConfirmingArchive(true)}>
            <Icon name="trash-2" />
            归档模板
          </button>
        </div>
      )}
    </DrawerShell>
  )
}
