// ============================================================================
// 路由与熔断类型：对照 GET /admin/routes 的实际响应形状（app/api/routes.py）。
// ============================================================================

/** 一条路由目标（供应商 × 真实模型），对应配置的 RouteTarget */
export interface RouteTargetInfo {
  provider: string
  model: string
  weight: number
  api: string
}

/** 一个模型别名的路由配置 */
export interface ModelRouteInfo {
  strategy: string
  routes: RouteTargetInfo[]
}

/** 单个供应商的熔断状态（app/services/router.py status() 的值形状） */
export interface CircuitStatus {
  /** 当前连续失败计数 */
  failures: number
  /** true = 熔断打开（跳过该供应商） */
  open: boolean
}

/** GET /admin/routes 响应体 */
export interface RoutesStatus {
  default_model?:string
  models: Record<string, ModelRouteInfo>
  circuits: Record<string, CircuitStatus>
}
