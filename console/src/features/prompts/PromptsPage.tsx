// ============================================================================
// Prompt 模板页（M3 全功能）：模板库列表 + 新建 + 版本历史抽屉
// （激活回滚/归档/渲染预览在 PromptDetailDrawer）。
// 数据：/v1/prompts 系列（api/prompts.ts）；操作成功统一失效 prompts key（R-12）。
// ============================================================================

import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  activatePromptVersion,
  archivePrompt,
  createPromptVersion,
  listPrompts,
} from '../../api/prompts'
import { promptsKey } from '../../api/keys'
import { QueryPanel } from '../../components/widgets'
import { Empty, Icon } from '../../components/basics'
import { fmtTime } from '../../lib/format'
import { PromptDetailDrawer } from './PromptDetailDrawer'
import type { PromptRecord } from '../../types/prompt'

export function PromptsPage() {
  const qc = useQueryClient()
  const [openId, setOpenId] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)

  const prompts = useQuery({ queryKey: promptsKey, queryFn: listPrompts, retry: 1 })

  // list 返回全部版本（id 升序、版本降序）——按 id 分组：组内首行为最新版本
  const grouped = useMemo(() => {
    const byId = new Map<string, PromptRecord[]>()
    for (const p of prompts.data ?? []) {
      const list = byId.get(p.id) ?? []
      list.push(p)
      byId.set(p.id, list)
    }
    // 组元数据：名称取最新版本、激活版本取 is_active 行、更新时间取组首（版本最大）
    return [...byId.entries()].map(([id, versions]) => {
      const active = versions.find((v) => v.is_active)
      const latest = versions[0]!
      return { id, versions, name: latest.name, activeVersion: active?.version ?? null, updatedAt: latest.created_at, role: latest.role }
    })
  }, [prompts.data])

  const invalidate = () => qc.invalidateQueries({ queryKey: promptsKey })
  const createMutation = useMutation({
    mutationFn: createPromptVersion,
    onSuccess: () => {
      invalidate()
      setCreating(false)
    },
  })

  const openTemplate = grouped.find((g) => g.id === openId) ?? null

  return (
    <>
      <div className="head">
        <div className="row title">
          <h1>Prompt 模板</h1>
          {prompts.isSuccess && <span className="small">{grouped.length} 个模板</span>}
        </div>
        <div className="row">
          <button type="button" className="btn primary" onClick={() => setCreating(true)}>
            <Icon name="plus" />
            新建模板
          </button>
        </div>
      </div>

      <div className="lower">
        <section className="box">
          <div className="boxhead">
            <h2>模板库</h2>
            <small>变量使用双花括号占位，请求时渲染注入</small>
          </div>
          <QueryPanel query={prompts}>
            {grouped.length === 0 ? (
              <Empty text="还没有模板，点击右上角新建" />
            ) : (
              <div className="tablewrap">
                <table>
                  <thead>
                    <tr>
                      <th>名称</th>
                      <th>模板 ID</th>
                      <th>角色</th>
                      <th>当前激活版本</th>
                      <th>最近更新</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {grouped.map((g) => (
                      <tr key={g.id} data-hit tabIndex={0} onClick={() => setOpenId(g.id)}
                          onKeyDown={(e) => e.key === 'Enter' && setOpenId(g.id)}>
                        <td><strong>{g.name}</strong></td>
                        <td><span className="mono">{g.id}</span></td>
                        <td><span className="tag">{g.role}</span></td>
                        <td>{g.activeVersion ? <span className="tag good">v{g.activeVersion}</span> : '—'}</td>
                        <td>{fmtTime(g.updatedAt)}</td>
                        <td><Icon name="chevron-right" /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </QueryPanel>
        </section>
      </div>

      {/* 版本历史/激活/归档/渲染预览抽屉 */}
      {openTemplate && (
        <PromptDetailDrawer
          template={openTemplate}
          onClose={() => setOpenId(null)}
          onArchived={() => {
            setOpenId(null)
            void invalidate()
          }}
        />
      )}

      {/* 新建模板表单（复用抽屉壳） */}
      {creating && (
        <CreatePromptDrawer
          pending={createMutation.isPending}
          error={createMutation.error instanceof Error ? createMutation.error.message : null}
          onSubmit={(body) => createMutation.mutate(body)}
          onClose={() => setCreating(false)}
        />
      )}
    </>
  )
}

/** 新建模板抽屉（也用于为既有 ID 新建版本——后端按 id 追加版本号） */
function CreatePromptDrawer({
  pending,
  error,
  onSubmit,
  onClose,
}: {
  pending: boolean
  error: string | null
  onSubmit: (body: { id: string; name: string; role: string; content: string; description?: string }) => void
  onClose: () => void
}) {
  return (
    <Drawer onClose={onClose} title="新建 Prompt 模板">
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          const f = new FormData(e.currentTarget)
          onSubmit({
            id: String(f.get('id') ?? '').trim(),
            name: String(f.get('name') ?? '').trim(),
            description: String(f.get('description') ?? '').trim() || undefined,
            role: String(f.get('role') ?? 'system'),
            content: String(f.get('content') ?? ''),
          })
        }}
      >
        <label className="field">
          模板 ID
          <input name="id" required placeholder="例如 waybill-analyzer" pattern="[a-zA-Z0-9_-]+" />
        </label>
        <label className="field">
          模板名称
          <input name="name" required placeholder="例如 运单异常分析" />
        </label>
        <label className="field">
          说明（可选）
          <input name="description" placeholder="用于说明业务场景" />
        </label>
        <label className="field">
          消息角色
          <select name="role" defaultValue="system">
            <option value="system">system</option>
            <option value="developer">developer</option>
          </select>
        </label>
        <label className="field">
          模板内容
          <textarea name="content" rows={8} required placeholder={'输入模板内容，变量使用 {{ variable }} 占位'} />
        </label>
        {error && (
          <div className="err show" style={{ display: 'flex' }}>
            <Icon name="circle-alert" />
            {error}
          </div>
        )}
        <div className="actions">
          <button type="button" className="btn" onClick={onClose}>取消</button>
          <button type="submit" className="btn primary" disabled={pending}>
            {pending ? '保存中…' : '保存模板'}
          </button>
        </div>
      </form>
    </Drawer>
  )
}

/** 轻量居中弹层（新建表单；DrawerShell 是右抽屉，这里用 dialog 样式） */
function Drawer({ title, children, onClose }: { title: string; children: React.ReactNode; onClose: () => void }) {
  return (
    <>
      <div className="shade open" onClick={onClose} />
      <div className="drawerPanel box" style={{ top: '50%', right: '50%', transform: 'translate(50%,-50%)', width: 'min(520px,94vw)', height: 'auto', maxHeight: '90dvh' }}>
        <div className="boxhead">
          <h2>{title}</h2>
          <button type="button" className="icon" title="关闭" aria-label="关闭" onClick={onClose}>
            <Icon name="x" />
          </button>
        </div>
        <div className="dialogBody stack" style={{ padding: '0 24px 24px' }}>{children}</div>
      </div>
    </>
  )
}

/** 归档二次确认（不可逆操作） */
export function ArchiveConfirm({
  onConfirm,
  onCancel,
  pending,
}: {
  onConfirm: () => void
  onCancel: () => void
  pending: boolean
}) {
  return (
    <div className="info" role="alertdialog" aria-label="归档确认">
      <strong>归档后模板将从列表消失且不可恢复</strong>
      <p className="small">
        版本与历史用量关联会保留（可审计），但无法再新建版本、激活或被请求引用。
        如需恢复请新建同内容模板。
      </p>
      <div className="actions">
        <button type="button" className="btn" onClick={onCancel}>取消</button>
        <button type="button" className="btn primary" onClick={onConfirm} disabled={pending}>
          {pending ? '归档中…' : '确认归档'}
        </button>
      </div>
    </div>
  )
}

/** 供抽屉复用的激活/归档 mutation 工厂（这里集中定义避免两处漂移） */
export function usePromptMutations(templateId: string, onArchived: () => void) {
  const qc = useQueryClient()
  const activate = useMutation({
    mutationFn: (version: number) => activatePromptVersion(templateId, version),
    onSuccess: () => qc.invalidateQueries({ queryKey: promptsKey }),
  })
  const archive = useMutation({
    mutationFn: () => archivePrompt(templateId),
    onSuccess: onArchived,
  })
  return { activate, archive }
}
