// ============================================================================
// 主布局（chrome）：侧栏 + 顶栏 + <Outlet/>。已认证才渲染本组件。
// 结构与 docs/console 原型一致：品牌区 / 分组导航 / 底部用户条（含登出）。
// ============================================================================

import { NavLink, Outlet, useNavigate } from 'react-router'
import { Icon } from './components/basics'
import { menu } from './menu'
import { useLogout } from './hooks/useSession'
import { useSession } from './hooks/useSession'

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
            <span key={item.path}>
              {item.group && <div className="group">{item.group}</div>}
              <NavLink
                to={item.path}
                end={item.path === '/'}
                className={({ isActive }) => `nav${isActive ? ' active' : ''}`}
              >
                <Icon name={item.icon} />
                {item.label}
              </NavLink>
            </span>
          ))}
        </nav>
        <footer>
          <NavLink
            to="/settings"
            className={({ isActive }) => `nav${isActive ? ' active' : ''}`}
          >
            <Icon name="settings" />
            系统设置
          </NavLink>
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
