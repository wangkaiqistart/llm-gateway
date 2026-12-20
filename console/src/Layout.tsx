// ============================================================================
// 主布局（chrome）：侧栏 + 顶栏 + <Outlet/>。已认证才渲染本组件。
// 结构与 docs/console 原型一致：品牌区 / 分组导航 / 底部用户条（含登出）。
// 注意：导航项用 memo 固定（session 轮询刷新时不重挂载侧栏链接，
// 避免 Playwright/用户点击时元素 detach）。
// ============================================================================

import { memo } from 'react'
import { NavLink, Outlet, useNavigate } from 'react-router'
import { Icon } from './components/basics'
import { menu } from './menu'
import { useLogout, useSession } from './hooks/useSession'

/** 单个导航项（含前置分组标题）——memo 隔离 session 刷新导致的重渲染 */
const NavEntry = memo(function NavEntry({ path, label, icon, group }: {
  path: string; label: string; icon: string; group?: string
}) {
  return (
    <>
      {group && <div className="group">{group}</div>}
      <NavLink to={path} end={path === '/'} className={({ isActive }) => `nav${isActive ? ' active' : ''}`}>
        <Icon name={icon} />
        {label}
      </NavLink>
    </>
  )
})

/** 底部设置项同样 memo（footer 也在 session 刷新的重渲染路径上） */
const SettingsNav = memo(function SettingsNav() {
  return (
    <NavLink to="/settings" className={({ isActive }) => `nav${isActive ? ' active' : ''}`}>
      <Icon name="settings" />
      系统设置
    </NavLink>
  )
})

export function Layout() {
  const navigate = useNavigate()
  const { data: session } = useSession()
  const logout = useLogout()

  const initials = (session?.name ?? 'GW').slice(0, 2).toUpperCase()

  return (
    <>
      <aside>
        <div className="brand">
          <svg viewBox="0 0 32 32" fill="#2859ea" width="22" height="22">
            <path d="M2 9 16 1l14 8-6 3.5L16 8 8 12.5v9L2 18z" />
            <path d="m30 14-6 3.5v4L16 26l-8-4.5-6 3.1 14 7.1 14-8.2z" />
            <path d="m11 14 5-3 5 3v5l-5 3-5-3z" />
          </svg>
          LLM Gateway
        </div>
        <nav>
          {menu.map((item) => (
            <NavEntry key={item.path} {...item} />
          ))}
        </nav>
        <footer>
          <SettingsNav />
          <div className="profile row">
            <span className="avatar">{initials}</span>
            <div className="grow">
              <strong>{session?.name ?? '—'}</strong>
              <br />
              <small>{session?.role ?? '—'}</small>
            </div>
            <button
              type="button"
              className="icon"
              title="退出登录"
              aria-label="退出登录"
              onClick={() =>
                logout.mutate(undefined, {
                  onSuccess: () => navigate('/login', { replace: true }),
                })
              }
            >
              <Icon name="log-out" />
            </button>
          </div>
        </footer>
      </aside>
      <div id="work">
        <header />
        <main>
          <Outlet />
        </main>
      </div>
    </>
  )
}
