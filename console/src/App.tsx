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
        ...['/providers', '/models', '/routes', '/prompts', '/apps', '/keys', '/playground', '/compare'].map(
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
        <section className="box">
          <div className="boxhead">
            <h2>系统配置</h2>
          </div>
          <div className="empty" style={{ padding: '48px 16px' }}>
            配置来自 gateway.yaml 静态文件，只读浏览接口属 M4（/admin/config）
          </div>
        </section>
      </div>
    </>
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
