// ============================================================================
// 路由状态 API：GET /admin/routes（模型配置 + 各供应商熔断状态）。
// ============================================================================

import { api } from './client'
import type { RoutesStatus } from '../types/routes'

export function fetchRoutesStatus(): Promise<RoutesStatus> {
  return api<RoutesStatus>('/admin/routes')
}
