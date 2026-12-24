import { Link } from 'react-router'
// ============================================================================
// 根组件：Router + QueryClient + 登录守卫。
//
// 守卫（FR-009）：session query isLoading → 全屏 loading；无会话 → 只渲染
// 登录路由（主界面 DOM 不加载不暴露）；有会话 → Layout + <Outlet/>。
// 401 全局拦截（FR-011）：client.ts 的 onUnauthorized 回调在此注册——
// 清全部缓存 + 跳登录页（登录自身的 401 在 client.ts 里已被豁免）。
// ============================================================================

import { lazy, useEffect } from 'react'
import { QueryClient, QueryClientProvider, useQueryClient } from '@tanstack/react-query'
import { createBrowserRouter, Navigate, RouterProvider, useLocation } from 'react-router'
import { Layout } from './Layout'

import { LoginPage } from './features/login/LoginPage'
import { useQuery } from '@tanstack/react-query'
import { fetchConfig } from './api/config'
import { setUnauthorizedHandler } from './api/client'
import { clearSessionData } from './hooks/usePlaygroundKey'
import { QueryPanel } from './components/widgets'
import { useSession } from './hooks/useSession'

const AccessPage = lazy(() => import('./features/management/AccessPage').then((m) => ({ default: m.AccessPage })))
const RuntimePage = lazy(() =>
  import('./features/management/RuntimePage').then((m) => ({ default: m.RuntimePage })),
)
const OverviewPage = lazy(() =>
  import('./features/dashboard/OverviewPage').then((m) => ({ default: m.OverviewPage })),
)
const LogsPage = lazy(() => import('./features/logs/LogsPage').then((m) => ({ default: m.LogsPage })))
const UsagePage = lazy(() => import('./features/usage/UsagePage').then((m) => ({ default: m.UsagePage })))
const PromptsPage = lazy(() => import('./features/prompts/PromptsPage').then((m) => ({ default: m.PromptsPage })))
const RoutesPage = lazy(() => import('./features/routes/RoutesPage').then((m) => ({ default: m.RoutesPage })))
const PlaygroundPage = lazy(() =>
  import('./features/playground/PlaygroundPage').then((m) => ({ default: m.PlaygroundPage })),
)
const ComparePage = lazy(() => import('./features/compare/ComparePage').then((m) => ({ default: m.ComparePage })))
const ProvidersPage = lazy(() =>
  import('./features/providers/ProvidersPage').then((m) => ({ default: m.ProvidersPage })),
)
const ModelsPage = lazy(() => import('./features/models/ModelsPage').then((m) => ({ default: m.ModelsPage })))

const MOCK = import.meta.env.DEV && import.meta.env.VITE_API_MODE === 'mock'

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // mock 模式关重试（本地数据不会因重试变好，只制造等待）；
      // live 模式沿用默认 3 次重试
      retry: MOCK ? false : undefined,
      refetchOnWindowFocus: true,
    },
  },
})

/** 已认证区域守卫：包住需要登录的路由 */
function RequireSession({ children }: { children: React.ReactNode }) {
  const sessionQuery = useSession()
  const { data: session, isLoading } = sessionQuery
  const location = useLocation()
  const { refetch } = sessionQuery
  useEffect(() => {
    if (!session?.expires_at) return
    const delay = Date.parse(session.expires_at) - Date.now()
    if (!Number.isFinite(delay) || delay > 2_147_483_647) return
    const timer = window.setTimeout(() => void refetch(), Math.max(0, delay + 100))
    return () => window.clearTimeout(timer)
  }, [session?.expires_at, refetch])
  if (isLoading) {
    return (
      <div className="pad" style={{ display: 'grid', placeItems: 'center', minHeight: '60dvh' }}>
        <p className="muted">正在验证会话…</p>
      </div>
    )
  }
  if (sessionQuery.isError && !session) return <QueryPanel query={sessionQuery}>{null}</QueryPanel>
  if (!session) {
    // 记住来源路径，登录成功后回跳
    return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />
  }
  return <>{children}</>
}

/** 路由表：/login 独立于 Layout（未认证只见登录屏） */
const router = createBrowserRouter(
  [
    {
      path: '/login',
      element: <LoginPage />,
    },
    {
      element: (
        <RequireSession>
          <Layout />
        </RequireSession>
      ),
      children: [
        { path: '/', element: <OverviewPage /> },
        { path: '/logs', element: <LogsPage /> },
        { path: '/usage', element: <UsagePage /> },
        { path: '/prompts', element: <PromptsPage /> },
        { path: '/routes', element: <RoutesPage /> },
        { path: '/providers', element: <ProvidersPage /> },
        { path: '/models', element: <ModelsPage /> },
        { path: '/playground', element: <PlaygroundPage /> },
        { path: '/compare', element: <ComparePage /> },
        { path: '/apps', element: <AccessPage key="apps" /> },
        { path: '/keys', element: <AccessPage key="keys" keys /> },
        { path: '/settings/runtime', element: <RuntimePage /> },
        { path: '/settings', element: <SettingsPage /> },
      ],
    },
  ],
  { basename: '/console' },
)

/** 系统设置页（M1 简版：登录会话块 + 占位说明） */
function SettingsPage() {
  const { data: session } = useSession()
  return (
    <>
      <div className="head">
        <div className="row title">
          <h1>系统设置</h1>
        </div>
      </div>
      <div className="lower">
        <section className="box">
          <div className="boxhead">
            <h2>登录会话</h2>
          </div>
          <div className="pad stack">
            <div className="detail">
              <span>当前身份</span>
              <span>{session?.name ?? '—'}</span>
              <span>角色</span>
              <span>{session?.role ?? '—'}</span>
              <span>会话有效期至</span>
              <span>{session?.expires_at ? new Date(session.expires_at).toLocaleString('zh-CN') : '—'}</span>
            </div>
            <div className="info">会话由服务端签发并保存在 HttpOnly Cookie 中，网关重启后需要重新登录。</div>
          </div>
        </section>
        <SystemConfigSection />
      </div>
    </>
  )
}

/** 系统配置只读区（M4）：/admin/config 脱敏数据 */
function SystemConfigSection() {
  const config = useQuery({ queryKey: ['config'], queryFn: fetchConfig })
  const c = config.data
  return (
    <section className="box">
      <div className="boxhead">
        <h2>系统配置</h2>
        <Link className="btn" to="/settings/runtime?tab=system">
          动态配置
        </Link>
      </div>
      <QueryPanel query={config}>
        <div className="pad stack">
          {c && (
            <div className="detail">
              <span>服务名称</span>
              <span className="mono">{c.service_name}</span>
              <span>运行环境</span>
              <span>{c.environment}</span>
              <span>未撤销业务密钥数</span>
              <span>{c.api_key_count}</span>
              <span>管理密钥数</span>
              <span>{c.admin_api_key_count}</span>
              <span>限流</span>
              <span>
                {c.rate_limit.enabled
                  ? `${c.rate_limit.requests_per_minute} 次/分钟（burst ${c.rate_limit.burst}）`
                  : '关闭'}
              </span>
              <span>重试</span>
              <span>每路由最多 {c.retry.max_attempts_per_route} 次</span>
              <span>熔断</span>
              <span>
                连续失败 {c.circuit_breaker.failure_threshold} 次触发，冷却 {c.circuit_breaker.cooldown_seconds}s
              </span>
              <span>数据保留</span>
              <span>
                用量 {c.retention.usage_retention_days} 天 · 检查点 {c.retention.checkpoint_retention_hours} 小时
              </span>
              <span>控制台</span>
              <span>
                {c.console.enabled ? '已启用' : '已关闭'} · 会话 {Math.round(c.console.session_ttl_seconds / 3600)}{' '}
                小时
              </span>
              <span>指标端点</span>
              <span>
                {c.metrics.enabled ? (c.metrics.auth_required ? '开启（需鉴权）' : '开启（公开）') : '关闭'}
              </span>
            </div>
          )}
        </div>
      </QueryPanel>
    </section>
  )
}

/** 401 拦截注册组件（挂在 provider 内部以拿到 queryClient 与导航） */
function UnauthorizedBridge() {
  const qc = useQueryClient()
  useEffect(() => {
    setUnauthorizedHandler(() => {
      clearSessionData()
      qc.clear()
      // router.navigate 而非 window.location（不整页刷新）
      void router.navigate('/login', { replace: true })
    })
    return () => setUnauthorizedHandler(() => undefined)
  }, [qc])
  return null
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <UnauthorizedBridge />
      <RouterProvider router={router} />
    </QueryClientProvider>
  )
}
