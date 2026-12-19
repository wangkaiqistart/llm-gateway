# ============================================================================
# 管理会话存储：控制台登录（POST /admin/session）签发的会话保存在这里。
#
# 在整体架构中的位置：
#   app/api/routes.py 的三个 /admin/session 端点读写本存储；
#   app/core/security.py 的 authenticate_admin 在 header 通道缺失时
#   凭 Cookie gw_admin_session 走 validate()（specs/002 R-8 双通道顺序）。
#
# 设计决策（specs/002-console-react/research.md R-6 / R-7）：
#   - 进程内存 dict 存储：单副本边界（与限流/熔断同约定，宪法 VII），
#     重启即全员登出——重新登录即可，可接受且登记 README「当前边界」
#   - 令牌用 secrets.token_urlsafe(32)（43 字符 URL-safe，密码学安全随机），
#     只存在于 Cookie 与内存 dict 的键，不进任何响应体/日志
#   - 会话与密钥的关联只到 SHA-256 指纹为止（宪法 V：无明文 Key）
#   - 惰性过期：validate 命中过期项时移除；登录成功时顺带全表清扫
#     （会话数为管理员量级，O(n) 可忽略，不引入定时器）
#   - 不做滑动续期：固定 TTL 到期重新登录，简单性优先
# ============================================================================

from __future__ import annotations

import secrets
import time


class AdminSessionStore:
    """管理会话的内存存储：token → (fingerprint, expires_at)。"""

    def __init__(self, ttl_seconds: int) -> None:
        # 会话有效期（秒）；由 ConsoleConfig.session_ttl_seconds 传入，
        # 启动时 Pydantic 已保证 >= 60
        self._ttl_seconds = ttl_seconds
        # token → (登录密钥指纹, 过期时间戳 time.time() 计)
        self._sessions: dict[str, tuple[str, float]] = {}

    # 登录成功后签发会话。
    # 参数 fingerprint：登录密钥的 SHA-256 前 16 位指纹（key_fingerprint 的结果）
    # 返回值：(token, expires_at)；token 下发到 Cookie，expires_at 进响应体
    def sign_in(self, fingerprint: str) -> tuple[str, float]:
        now = time.time()
        expires_at = now + self._ttl_seconds
        token = secrets.token_urlsafe(32)
        self._sessions[token] = (fingerprint, expires_at)
        # 顺带清扫全表过期项：登录是低频动作，此时清理无需额外调度器
        self._sweep(now)
        return token, expires_at

    # 校验会话令牌。
    # 返回值：有效时返回该会话关联的指纹；无效/已过期/不存在返回 None。
    # 惰性过期：命中过期项时移除后再返回 None
    def validate(self, token: str) -> str | None:
        entry = self._sessions.get(token)
        if entry is None:
            return None
        fingerprint, expires_at = entry
        if time.time() >= expires_at:
            # 过期才移除（del 对不存在的键也安全，但这里已确认存在）
            del self._sessions[token]
            return None
        return fingerprint

    # 登出：销毁会话。幂等——不存在的 token 静默忽略
    def revoke(self, token: str) -> None:
        self._sessions.pop(token, None)

    # 全表清扫过期会话（内部方法）
    def _sweep(self, now: float) -> None:
        expired = [token for token, (_, exp) in self._sessions.items() if now >= exp]
        for token in expired:
            del self._sessions[token]
