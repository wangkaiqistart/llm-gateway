# ============================================================================
# 模型路由模块：根据客户端请求的模型别名，决定按什么顺序尝试哪些上游路由，
# 并维护每个供应商的熔断状态。
#
# 在整体架构中的位置：
#   GatewayService 每处理一个请求，先调用 candidates() 拿到有序的候选路由列表，
#   然后依次尝试：第一个是首选路由，后面的都是故障转移（fallback）备选；
#   每次调用上游成功或失败后，再调用 record_success / record_failure 更新熔断状态。
#
# 熔断器（circuit breaker）状态机：
#   关闭（closed，正常放行）──连续失败达到 failure_threshold──► 打开（open，跳过该供应商）
#   打开 ──经过 cooldown_seconds──► 自动回到关闭（失败计数清零）
#   任意状态下一次成功 ──► 重置为关闭
#   说明：这是简化版实现，冷却后直接完全恢复，没有标准熔断器中“半开（half-open）只放少量试探请求”的状态。
#
# 注意：熔断状态和轮询计数器都保存在进程内存中，多副本部署时各副本独立统计。
# ============================================================================

from __future__ import annotations

import itertools
import time
from dataclasses import dataclass
from typing import Any

from app.config import CircuitBreakerConfig, GatewayConfig, RouteTarget
from app.core.errors import GatewayError
from app.services.capabilities import filter_targets


# 单个供应商的熔断状态
@dataclass
class CircuitState:
    # 连续失败次数（一旦成功就会被整体重置为 0）
    failures: int = 0
    # 熔断打开的时间点（time.monotonic() 的值）；None 表示熔断处于关闭状态
    opened_at: float | None = None


class ModelRouter:
    def __init__(self, config: GatewayConfig) -> None:
        self.config = config
        self.circuit_config: CircuitBreakerConfig = config.circuit_breaker
        # 供应商名 → 熔断状态。只有出过失败或成功的供应商才会有记录
        self._circuits: dict[str, CircuitState] = {}
        # 模型别名 → 无限递增计数器（0, 1, 2, ...），加权轮询时用来决定这次轮到谁
        self._counters: dict[str, itertools.count] = {}

    def reconfigured(self, config: GatewayConfig) -> ModelRouter:
        # 发布价格或路由时，已打开的熔断器仍须保护同一批上游。
        router = ModelRouter(config)
        router._circuits = self._circuits
        return router

    # 计算某个模型别名的候选路由列表（已排好尝试顺序）。
    # 参数：
    #   model  客户端请求中的模型别名，对应配置 models 的键
    #   api    当前请求的接口类型："chat" 或 "responses"
    # 返回值：RouteTarget 列表，下标 0 是首选路由，其余按顺序作为 fallback 备选
    # 可能抛出：
    #   GatewayError 404 model_not_found    别名不存在
    #   GatewayError 503 no_healthy_route   所有路由都被过滤掉（已禁用 / 不支持该 API / 熔断中）
    def candidates(
        self, model: str, api: str, body: dict[str, Any] | None = None, *, preview: bool = False
    ) -> list[RouteTarget]:
        route_config = self.config.models.get(model)
        selected_provider: str | None = None
        selected_upstream: str | None = None
        if route_config is None and model.count("::") == 2:
            alias, selected_provider, selected_upstream = model.split("::", 2)
            route_config = self.config.models.get(alias)
        if route_config is None and preview:
            return []
        if route_config is None:
            raise GatewayError(
                f"Unknown model alias: {model}",
                status_code=404,
                error_type="invalid_request_error",
                code="model_not_found",
                param="model",
            )
        # 过滤出当前可用的路由，三个条件必须同时满足：
        #   1. 路由所属的供应商在配置里是启用状态（enabled=True）
        #   2. 路由支持当前 API 类型（api 字段等于当前类型，或者是 "both"）
        #   3. 该供应商没有处于熔断打开状态
        available = [
            route
            for route in route_config.routes
            if self.config.providers[route.provider].enabled
            and route.api in (api, "both")
            and (selected_provider is None or route.provider == selected_provider)
            and (selected_upstream is None or route.model == selected_upstream)
        ]
        available = filter_targets(self.config, available, api, body or {})
        if preview:
            return available
        available = [r for r in available if self._is_available(r.provider)]
        if not available:
            raise GatewayError(
                f"No healthy route supports {api!r} for model {model!r}",
                status_code=503,
                error_type="service_unavailable_error",
                code="no_healthy_route",
            )
        # 优先级策略：保持配置中的顺序不变，总是先试第一条
        if route_config.strategy == "priority":
            return available

        # 加权轮询（weighted round robin）策略：
        # 第 1 步：按权重把路由展开成列表。例如 A 权重 2、B 权重 1，展开后为 [A, A, B]
        weighted = [route for route in available for _ in range(route.weight)]
        # 第 2 步：取这个别名的计数器（第一次使用时创建），每次请求加 1，
        #          对展开后的列表长度取模，得到这次的首选位置。
        #          上例中连续请求的首选依次是 A、A、B、A、A、B……，A 被选中的比例是 2/3
        counter = self._counters.setdefault(model, itertools.count())
        offset = next(counter) % len(weighted)
        primary = weighted[offset]
        # 第 3 步：首选放第一位，其余可用路由保持原顺序跟在后面作为 fallback。
        #          这样轮询只负责分摊流量，首选失败时仍有备选可以接替
        return [primary, *[route for route in available if route != primary]]

    # 记录某个供应商调用成功：直接用新的 CircuitState 覆盖，失败计数清零、熔断关闭
    def record_success(self, provider: str) -> None:
        self._circuits[provider] = CircuitState()

    # 记录某个供应商调用失败：失败计数加 1，达到阈值时打开熔断并记下打开时间
    def record_failure(self, provider: str) -> None:
        state = self._circuits.setdefault(provider, CircuitState())
        state.failures += 1
        # 已经打开的熔断再次失败时会刷新 opened_at，相当于重新开始计算冷却时间
        if state.failures >= self.circuit_config.failure_threshold:
            state.opened_at = time.monotonic()

    # 判断某个供应商当前能否接收请求（即熔断是否处于关闭状态）。
    # 副作用：如果熔断已打开且冷却期已过，会顺带把状态重置为关闭。
    def _is_available(self, provider: str) -> bool:
        state = self._circuits.get(provider)
        # 从未记录过，或熔断未打开：可用
        if not state or state.opened_at is None:
            return True
        # 熔断已打开，但冷却时间已到：重置状态，重新允许请求
        if time.monotonic() - state.opened_at >= self.circuit_config.cooldown_seconds:
            state.failures = 0
            state.opened_at = None
            return True
        # 熔断打开且仍在冷却期内：不可用
        return False

    # 返回所有供应商的熔断状态快照，供 GET /admin/routes 管理接口展示。
    # 返回值：{供应商名: {"failures": 连续失败次数, "open": 熔断当前是否打开}}
    def status(self) -> dict[str, dict[str, object]]:
        return {
            provider: {
                "failures": state.failures,
                # 先看 opened_at，再用 _is_available 判断冷却是否已结束；
                # 冷却已结束的条目在这里会被顺带重置
                "open": state.opened_at is not None and not self._is_available(provider),
            }
            for provider, state in self._circuits.items()
        }
