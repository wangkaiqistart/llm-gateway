// ============================================================================
// 根组件：Router + QueryClient + 登录守卫。
//
// 守卫（FR-009）：session query isLoading → 全屏 loading；无会话 → 只渲染
// 登录路由（主界面 DOM 不加载不暴露）；有会话 → Layout + <Outlet/>。
// 401 全局拦截（FR-011）：client.ts 的 onUnauthorized 回调在此注册——
// 清全部缓存 + 跳登录页（登录自身的 401 在 client.ts 里已被豁免）。
// ============================================================================

import { useEffect } from 'react'
import { QueryClient, QueryClientProvider, useQueryClient } from '@tanstack/react-query'
import {
  createBrowserRouter,
  Navigate,
  RouterProvider,
  useLocation,
} from 'react-router'
import { Layout } from './Layout'
import { menu } from './menu'
import { LoginPage } from './features/login/LoginPage'
import { OverviewPage } from './features/dashboard/OverviewPage'
import { LogsPage } from './features/logs/LogsPage'
import { UsagePage } from './features/usage/UsagePage'
import { PlaceholderPage, placeholderDepends } from './features/placeholder/PlaceholderPage'
import { PromptsPage } from './features/prompts/PromptsPage'
import { RoutesPage } from './features/routes/RoutesPage'
import { PlaygroundPage } from './features/playground/PlaygroundPage'
import { ComparePage } from './features/compare/ComparePage'
import { ProvidersPage } from './features/providers/ProvidersPage'
import { ModelsPage } from './features/models/ModelsPage'
import { useQuery } from '@tanstack/react-query'
import { fetchConfig } from './api/config'
import { setUnauthorizedHandler } from './api/client'
import { useSession } from './hooks/useSession'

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
  const { data: session, isLoading } = useSession()
  const location = useLocation()
  if (isLoading) {
    return (
      <div className="pad" style={{ display: 'grid', placeItems: 'center', minHeight: '60dvh' }}>
        <p className="muted">正在验证会话…</p>
      </div>
    )
  }
  if (!session) {
    // 记住来源路径，登录成功后回跳
    return <Navigate to="/login" replace state={{ from: location.pathname }} />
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
        ...['/apps', '/keys'].map(
          (path) => ({
            path,
            element: (
              <PlaceholderPage
                title={menu.find((m) => m.path === path)?.label ?? path}
                depends={placeholderDepends[path] ?? ''}
              />
            ),
          }),
        ),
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
              <span>{session ? new Date(session.expires_at).toLocaleString('zh-CN') : '—'}</span>
            </div>
            <div className="info">
              会话由服务端签发并保存在 HttpOnly Cookie 中，网关重启后需要重新登录。
            </div>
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
        <span className="tag">只读 · 配置来自 gateway.yaml，修改需编辑并重启</span>
      </div>
      <div className="pad stack">
        {c ? (
          <div className="detail">
            <span>服务名称</span><span className="mono">{c.service_name}</span>
            <span>运行环境</span><span>{c.environment}</span>
            <span>客户端密钥数</span><span>{c.api_key_count}</span>
            <span>管理密钥数</span><span>{c.admin_api_key_count}</span>
            <span>限流</span><span>{c.rate_limit.enabled ? `${c.rate_limit.requests_per_minute} 次/分钟（burst ${c.rate_limit.burst}）` : '关闭'}</span>
            <span>重试</span><span>每路由最多 {c.retry.max_attempts_per_route} 次</span>
            <span>熔断</span><span>连续失败 {c.circuit_breaker.failure_threshold} 次触发，冷却 {c.circuit_breaker.cooldown_seconds}s</span>
            <span>数据保留</span><span>用量 {c.retention.usage_retention_days} 天 · 检查点 {c.retention.checkpoint_retention_hours} 小时</span>
            <span>控制台</span><span>{c.console.enabled ? '已启用' : '已关闭'} · 会话 {Math.round(c.console.session_ttl_seconds / 3600)} 小时</span>
            <span>指标端点</span><span>{c.metrics.enabled ? (c.metrics.auth_required ? '开启（需鉴权）' : '开启（公开）') : '关闭'}</span>
          </div>
        ) : (
          <div className="empty">加载中…</div>
        )}
      </div>
    </section>
  )
}

/** 401 拦截注册组件（挂在 provider 内部以拿到 queryClient 与导航） */
function UnauthorizedBridge() {
  const qc = useQueryClient()
  useEffect(() => {
    setUnauthorizedHandler(() => {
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
