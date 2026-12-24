// ============================================================================
// 会话 Hook：探活 + 登录/登出 mutation。
// - 探活 staleTime 5 分钟 + 窗口聚焦自动 refetch（Query 默认行为），
//   会话过期最迟 5 分钟后被发现
// - 登出 onSuccess 清空全部 Query 缓存（FR-012：防止下一个会话
//   看到上一个身份的数据）
// ============================================================================

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { login, logout, whoami } from '../api/session'
import { clearSessionData } from './usePlaygroundKey'
import { ApiError } from '../api/client'
import { sessionKey } from '../api/keys'

export function useSession() {
  const qc = useQueryClient()
  return useQuery({
    queryKey: sessionKey,
    queryFn: async () => {
      try {
        return await whoami()
      } catch (error) {
        if (!(error instanceof ApiError && error.status === 401)) throw error
        clearSessionData()
        qc.removeQueries({ predicate: query => query.queryKey[0] !== sessionKey[0] })
        return null
      }
    },
    // 401 = 未登录，是正常状态而非错误重试场景
    retry: false,
    staleTime: 5 * 60_000,
    refetchInterval: 5 * 60_000,
  })
}

export function useLogin() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: login,
    onSuccess: (session) => {
      clearSessionData()
      qc.setQueryData(sessionKey, session)
    },
  })
}

export function useLogout() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: logout,
    onMutate: clearSessionData,
    onSuccess: () => qc.clear(),
  })
}
