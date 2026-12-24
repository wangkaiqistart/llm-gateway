import { useEffect, useState } from 'react'
import type { RequestMeta } from './RequestInfo'

export interface Answer {
  question: string
  content: string
  error?: string
  stopped?: boolean
  meta?: RequestMeta
  request?: string
  raw?: string
}
function blank() {
  return {
    id: crypto.randomUUID?.() ?? crypto.getRandomValues(new Uint32Array(4)).join('-'),
    title: '',
    turns: [] as Answer[],
    draft: '',
    system: '',
    selected: '',
    promptId: '',
    values: {} as Record<string, string>,
    temperature: 0.7,
    topP: 1,
    maxTokens: '',
    stream: true,
  }
}
type Conversation = ReturnType<typeof blank>
type History = { current: string; items: Conversation[] }
const storage = 'gw-playground-history-v1'
function initial(): History {
  const item = blank()
  return { current: item.id, items: [item] }
}
function restore(): History {
  try {
    const saved = JSON.parse(sessionStorage.getItem(storage) ?? 'null') as History | null
    if (saved?.items.some((c) => c.id === saved.current) && saved.items.every((c) => Array.isArray(c.turns)))
      return saved
  } catch {
    /* 存储不可用时使用内存 */
  }
  return initial()
}

export function clearHistory() {
  try {
    sessionStorage.removeItem(storage)
  } catch {
    /* 仅内存模式 */
  }
  window.dispatchEvent(new Event('gateway:clear-history'))
}

export function useConversations(busy: boolean) {
  const [history, set] = useState(restore)
  const [unsaved, setUnsaved] = useState(false)
  const conversation = history.items.find((c) => c.id === history.current)!
  useEffect(() => {
    const clear = () => set(initial())
    window.addEventListener('gateway:clear-history', clear)
    return () => window.removeEventListener('gateway:clear-history', clear)
  }, [])
  useEffect(() => {
    if (busy) return
    try {
      sessionStorage.setItem(storage, JSON.stringify(history))
      setUnsaved(false)
    } catch {
      try {
        sessionStorage.removeItem(storage)
      } catch {
        /* 存储不可用 */
      }
      setUnsaved(true)
    }
  }, [history, busy])
  function patch(changes: Partial<Conversation>) {
    set((prev) => ({
      ...prev,
      items: prev.items.map((c) => (c.id === conversation.id ? { ...c, ...changes } : c)),
    }))
  }
  function setTurns(value: Answer[] | ((turns: Answer[]) => Answer[])) {
    set((prev) => ({
      ...prev,
      items: prev.items.map((c) =>
        c.id === conversation.id
          ? {
              ...c,
              turns: typeof value === 'function' ? value(c.turns) : value,
            }
          : c,
      ),
    }))
  }
  return {
    conversation,
    items: history.items,
    patch,
    setTurns,
    unsaved,
    create: (selected = '') => {
      const c = { ...blank(), selected }
      set({ current: c.id, items: [c, ...history.items] })
    },
    select: (current: string) => set({ ...history, current }),
    remove: () => {
      const items = history.items.filter((c) => c.id !== conversation.id)
      set(items[0] ? { current: items[0].id, items } : initial())
    },
  }
}
