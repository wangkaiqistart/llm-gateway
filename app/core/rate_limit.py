# ============================================================================
# 限流模块：基于令牌桶（token bucket）算法，限制每个调用方的请求速率。
#
# 令牌桶算法原理：
#   - 每个调用方有一个容量为 burst 的“桶”，桶里装着令牌，初始是满的。
#   - 令牌按 requests_per_minute / 60 个每秒的速度持续补充，最多补到桶满。
#   - 每个请求消耗 1 个令牌；桶里不足 1 个令牌时拒绝请求，返回 429。
#   效果：既允许短时间突发 burst 个请求，又把长期平均速率限制在 requests_per_minute。
#
# 在整体架构中的位置：
#   app/api/routes.py 的 limited_identity 依赖先鉴权拿到调用方身份，再调用 check(identity)。
# ============================================================================

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

from app.config import RateLimitConfig
from app.core.errors import GatewayError


# 单个调用方的令牌桶状态。
# 这里用“惰性补充”：不开后台定时器补令牌，而是每次请求到来时，
# 根据距上次更新经过的时间一次性算出应补多少令牌，实现简单且没有额外开销。
@dataclass
class Bucket:
    # 当前剩余令牌数，用浮点数是因为按时间补充会产生小数（例如每秒补 1.5 个）
    tokens: float
    # 上次更新令牌数的时间点（time.monotonic() 的值）
    updated_at: float


class InMemoryRateLimiter:
    # 下面这行英文 docstring 的意思：这是进程内的令牌桶；部署多个副本时应改用 Redis。
    # 原因：桶存在当前进程的内存里，多副本之间不共享，每个副本各自限流，
    # 总速率会变成 副本数 × requests_per_minute；进程重启后计数也会清零。
    """Process-local token bucket. Use Redis when running multiple replicas."""

    def __init__(self, config: RateLimitConfig) -> None:
        self.config = config
        # 调用方身份 → 令牌桶。身份是 API Key 的哈希指纹或客户端 IP 的哈希（见 security.py）
        # 注意：这个字典只增不减，调用方数量极多时会持续占用内存，生产环境需要定期清理或改用 Redis
        self._buckets: dict[str, Bucket] = {}
        # 异步锁：保证“读取令牌数 → 计算 → 扣减”这一串操作是原子的。
        # 虽然 asyncio 是单线程，但代码在 await 处可能切换协程；加锁可以防止
        # 并发请求交错执行，导致令牌被重复扣减或漏扣。
        self._lock = asyncio.Lock()

    # 检查并消耗调用方的一个令牌。
    # 参数 identity：调用方身份标识
    # 返回值：无；令牌充足时直接返回，请求继续处理
    # 可能抛出：GatewayError（429，rate_limit_exceeded），表示超出限流
    async def check(self, identity: str, *, rpm: int | None = None) -> None:
        # 关闭限流时直接放行
        if not self.config.enabled:
            return
        # 用 monotonic（单调时钟）而不是 time.time()：系统时间被手动修改或 NTP 校时
        # 都不会让它倒退，所以计算时间差更可靠
        now = time.monotonic()
        # 每秒补充的令牌数
        refill_per_second = (rpm or self.config.requests_per_minute) / 60
        # 桶容量
        capacity = float(rpm or self.config.burst)
        async with self._lock:
            # 新调用方第一次请求时创建一个装满令牌的桶，让它一开始就能使用突发额度
            bucket = self._buckets.setdefault(identity, Bucket(capacity, now))
            # 惰性补充：经过的秒数 × 每秒补充量，再用 min 截断，令牌数不超过桶容量
            bucket.tokens = min(capacity, bucket.tokens + (now - bucket.updated_at) * refill_per_second)
            bucket.updated_at = now
            if bucket.tokens < 1:
                # 估算还要等多少秒才能攒够 1 个令牌：(还差的令牌数) / (每秒补充量)
                # int() 向下取整，max(1, ...) 保证至少提示 1 秒
                retry_after = max(1, int((1 - bucket.tokens) / refill_per_second))
                raise GatewayError(
                    f"Rate limit exceeded. Retry in {retry_after}s",
                    status_code=429,
                    error_type="rate_limit_error",
                    code="rate_limit_exceeded",
                )
            # 放行，消耗 1 个令牌
            bucket.tokens -= 1
