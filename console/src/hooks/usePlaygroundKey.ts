import {clearHistory} from '../features/playground/history'
// ============================================================================
// Playground 业务密钥管理（R-8）：sessionStorage 生命周期。
// 刷新保留（同标签页会话）、关闭标签页消失；只进 Authorization 头，
// 绝不进 URL / 日志 / localStorage。
// ============================================================================

import { useCallback, useEffect, useState } from 'react'

const KEY_STORAGE = 'gw-playground-key'

const CLEARED = 'gateway:business-key-cleared'

export function clearPlaygroundKey() {
  try {
    sessionStorage.removeItem(KEY_STORAGE)
  } catch {
    // 禁用存储时仍清除已挂载组件的内存值。
  }
  window.dispatchEvent(new Event(CLEARED))
}

export function usePlaygroundKey() {
  // 惰性初始化：只在 hook 首挂载时读一次（避免每次渲染都碰 storage）
  const [key, setKeyState] = useState<string>(() => {
    try {
      return sessionStorage.getItem(KEY_STORAGE) ?? ''
    } catch {
      return ''
    }
  })

  useEffect(() => {
    const clear = () => setKeyState('')
    window.addEventListener(CLEARED, clear)
    return () => window.removeEventListener(CLEARED, clear)
  }, [])

  const setKey = useCallback((value: string) => {
    setKeyState(value)
    try {
      if (value) sessionStorage.setItem(KEY_STORAGE, value)
      else sessionStorage.removeItem(KEY_STORAGE)
    } catch {
      // storage 被禁用：仅内存态（刷新即丢，可接受）
    }
  }, [])

  return { key, setKey, hasKey: key.trim().length > 0 }
}

export function clearSessionData(){
  try {sessionStorage.removeItem('gw-runtime-draft')}catch { /* 无存储权限 */ }
  clearPlaygroundKey()
  clearHistory()
}
