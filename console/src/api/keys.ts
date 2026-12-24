// ============================================================================
// Query key 工厂：TanStack Query 的缓存键全部集中在此定义，
// 组件里禁止手写字符串拼接 key（保证失效/预取引用同一份键）。
// ============================================================================

/** 会话探活（GET /admin/session） */
export const sessionKey = ['session'] as const

/** 用量原始记录（GET /admin/usage） */
export const usageRecentKey = (period: string) =>
  ['usage', 'recent', period] as const

/** 用量聚合（GET /admin/usage/summary） */
export const usageSummaryKey = (
  groupBy: 'model' | 'provider' | 'caller',
  period: string,
) => ['usage', 'summary', groupBy, period] as const

/** 路由与熔断状态（GET /admin/routes） */
export const routesStatusKey = ['routes', 'status'] as const

/** Prompt 模板列表（GET /v1/prompts；激活/新建/归档成功后整体失效，R-12） */
export const promptsKey = ['prompts'] as const

/** 渲染预览（独立 key——不在 prompts 失效范围，避免预览抖动） */
export const promptPreviewKey = (id: string, version: number | undefined, vars: string) =>
  ['prompts', 'preview', id, version ?? null, vars] as const

export const logPageKey = (filters: URLSearchParams) => ['usage', 'logs', filters.toString()] as const

export const analyticsKey = (period: string) => ['usage', 'analytics', period] as const
