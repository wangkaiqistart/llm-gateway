// ============================================================================
// 登录页：从原型登录屏平移（loginCard/brandmark/err/shake 样式同源）。
// 错误分三类（FR-010 / T017 修订）：
//   - 401 ApiError → 密钥错误（文案与后端一致）
//   - 429 ApiError → 登录限速，提示稍后重试
//   - status=0 的 ApiError（fetch TypeError 归一化）→ 无法连接网关
// 成功后跳转来源页（redirect state，App.tsx RequireSession 记录的 from）。
// ============================================================================

import { useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router'
import { useLogin } from '../../hooks/useSession'
import { ApiError } from '../../api/client'
import { Icon } from '../../components/basics'

export function LoginPage() {
  const navigate = useNavigate()
  const location = useLocation()
  const login = useLogin()
  const [visible, setVisible] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [shake, setShake] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)

  const from = (location.state as { from?: string } | null)?.from ?? '/'

  function onSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const key = inputRef.current?.value.trim() ?? ''
    setError(null)
    login.mutate(
      { key },
      {
        onSuccess: () => navigate(from, { replace: true }),
        onError: (err) => {
          if (err instanceof ApiError) {
            if (err.status === 401) setError('管理密钥不正确或已失效，请重试。')
            else if (err.status === 429) setError('尝试过于频繁，请稍后再试。')
            else if (err.status === 0) setError('无法连接网关，请确认服务已启动。')
            else setError(err.message)
          } else {
            setError(err instanceof Error ? err.message : '登录失败')
          }
          // 抖动动画重放
          setShake(false)
          requestAnimationFrame(() => setShake(true))
          inputRef.current?.focus()
        },
      },
    )
  }

  return (
    <div id="login">
      <form className={`loginCard${shake ? ' shake' : ''}`} onSubmit={onSubmit} autoComplete="on">
        <div>
          <div className="brandmark">
            <svg viewBox="0 0 32 32" fill="#2859ea">
              <path d="M2 9 16 1l14 8-6 3.5L16 8 8 12.5v9L2 18z" />
              <path d="m30 14-6 3.5v4L16 26l-8-4.5-6 3.1 14 7.1 14-8.2z" />
              <path d="m11 14 5-3 5 3v5l-5 3-5-3z" />
            </svg>
          </div>
          <h1>LLM Gateway 控制台</h1>
          <p className="hint">输入管理员密钥登录。密钥仅在验证时使用一次，浏览器不会保存。</p>
        </div>
        <label className="field">
          管理员密钥
          <span className="keywrap">
            <input
              ref={inputRef}
              type={visible ? 'text' : 'password'}
              name="password"
              placeholder="gw-admin-…"
              required
              autoFocus
              spellCheck={false}
            />
            <button
              type="button"
              className="icon"
              title={visible ? '隐藏密钥' : '显示密钥'}
              aria-label={visible ? '隐藏密钥' : '显示密钥'}
              onClick={() => setVisible((v) => !v)}
            >
              <Icon name="eye" />
            </button>
          </span>
        </label>
        {error && (
          <div className="err show">
            <Icon name="circle-alert" />
            {error}
          </div>
        )}
        <button className="btn primary" type="submit" disabled={login.isPending}>
          {login.isPending ? '验证中…' : '登录'}
        </button>
        <footer>
          <span className="row" style={{ gap: 6 }}>
            会话有效期 24 小时
          </span>
          <span>·</span>
          <span>登出后需重新验证</span>
        </footer>
      </form>
    </div>
  )
}
