# ============================================================================
# 指标模块：进程内指标注册表 + Prometheus 文本格式渲染。
#
# 在整体架构中的位置：
#   GatewayService 在请求处理的关键点（请求结束、TTFT、重试、fallback、
#   上游错误分类、结构化修复）旁路调用 MetricsRegistry 的 observe_* 方法；
#   GET /metrics 调用 render_prometheus() 把注册表内容渲染成文本。
#   熔断状态（gauge）不走注册表，渲染时直接从 ModelRouter.status() 拉取，
#   避免同一份真值存两处（见 specs/001 research.md R-3）。
#
# 设计决策（为什么不用 prometheus-client，见 research.md R-1）：
#   - 需要的指标类型只有 Counter（单调递增计数）、Gauge（当前值）、
#     简化直方图三种，Prometheus 文本格式每行一个样本，手写零学习成本
#   - 官方库自带线程锁、多进程模式、Python 运行时指标等大量本场景
#     用不到的能力；宪法原则 VII 禁止无必要的新依赖
#
# 直方图方案（为什么固定桶，见 research.md R-2）：
#   - 每个直方图指标预定义桶边界，每个桶是一个带标签的 Counter，
#     另加 _sum / _count 两个配套系列；Grafana 用 histogram_quantile()
#     按桶插值计算分位数（近似值，误差取决于桶宽）
#   - 内存有界：标签组合数 = 桶数 × 维度基数（endpoint/model 等，
#     全部来自配置文件的有限集合），不随请求数增长
#
# 并发说明：FastAPI 单进程 asyncio 事件循环，没有真正的并行写；
# dict 的单键自增在 GIL 下是原子的，无需加锁。
# ============================================================================

from __future__ import annotations

import math
from typing import Any

# 请求总时延直方图的桶边界（毫秒）。
# 按非流式 LLM 请求的实际量级设计：典型 0.5~10 秒
REQUEST_DURATION_BUCKETS: tuple[float, ...] = (10, 50, 100, 250, 500, 1000, 2500, 5000, 10000)

# 流式首 Token 时延（TTFT）直方图的桶边界（毫秒）。
# TTFT 通常远小于总时延：典型 50ms~2 秒，所以桶边界整体更密更靠前
TTFT_BUCKETS: tuple[float, ...] = (10, 25, 50, 100, 250, 500, 1000, 2500, 5000)


# 一个直方图指标的完整状态：每个桶的计数 + 总和 + 总次数。
# 桶计数是"累积式"（cumulative）：le=500 的桶包含所有 <=500ms 的观测，
# 这是 Prometheus 直方图的惯例，histogram_quantile() 依赖该语义。
class _Histogram:
    def __init__(self, buckets: tuple[float, ...], labels: tuple[tuple[str, str], ...]) -> None:
        # 把 +Inf 拼在末尾：所有观测必然落入最后一个桶，保证各桶计数之和 >= _count
        self.buckets = (*buckets, math.inf)
        self.counts = [0] * len(self.buckets)
        self.sum = 0.0
        self.count = 0
        self.labels = labels

    # 记录一次观测：更新所属桶（累积式，所有 >= value 的桶都 +1）、总和、总次数
    def observe(self, value: float) -> None:
        for index, bound in enumerate(self.buckets):
            if value <= bound:
                self.counts[index] += 1
        self.sum += value
        self.count += 1


# 进程内指标注册表。指标名与标签对照 contracts/metrics-api.md 指标清单。
class MetricsRegistry:
    def __init__(self) -> None:
        # Counter 存储：键 = (指标名, 标签键值对元组)，值为 int。
        # 标签用 tuple 而不是 dict 做键，因为 tuple 可哈希且顺序固定，
        # 渲染时能稳定复现同一组标签的输出顺序
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], int] = {}
        # 直方图存储：键同上，值为 _Histogram 实例
        self._histograms: dict[tuple[str, tuple[tuple[str, str], ...]], _Histogram] = {}
        # 指标的帮助文本与类型声明，渲染 # HELP / # TYPE 行用。
        # 首次创建某个指标名时登记，指标清单的单一事实来源
        self._metadata: dict[str, tuple[str, str]] = {}

    # 登记指标元数据（HELP 文本 + 类型）。同名重复登记时以第一次为准（幂等）。
    def _register(self, name: str, metric_type: str, help_text: str) -> None:
        self._metadata.setdefault(name, (metric_type, help_text))

    # Counter 计数 +1（amount 供将来批量自增，目前都是 1）。
    # 参数：
    #   name    指标名，如 "gateway_requests_total"
    #   labels  标签键值对，如 endpoint="chat", model="smart", status="success"
    def inc_counter(self, name: str, amount: int = 1, **labels: str) -> None:
        self._register(name, "counter", _HELP_TEXTS.get(name, ""))
        key = (name, tuple(sorted(labels.items())))
        self._counters[key] = self._counters.get(key, 0) + amount

    # 直方图记一次观测。
    # 参数：
    #   name      直方图指标名（不带 _bucket 后缀），如 "gateway_request_duration_ms"
    #   buckets   该指标使用的桶边界；同一个指标名必须始终传同一组桶，
    #             否则不同调用会创建多个桶边界不一致的直方图实例
    #   value     观测值（毫秒）
    #   labels    除 le 之外的标签
    def observe_histogram(
        self, name: str, value: float, *, buckets: tuple[float, ...], **labels: str
    ) -> None:
        self._register(name, "histogram", _HELP_TEXTS.get(name, ""))
        key = (name, tuple(sorted(labels.items())))
        histogram = self._histograms.get(key)
        if histogram is None:
            histogram = _Histogram(buckets, key[1])
            self._histograms[key] = histogram
        histogram.observe(value)

    # 输出 Prometheus 文本格式（GET /metrics 的响应体）。
    # 参数：
    #   router_status  ModelRouter.status() 的返回值
    #                  {供应商名: {"failures": 连续失败次数, "open": 熔断是否打开}}；
    #                  熔断 gauge 直接从这里拉取，不经过注册表（R-3：避免双份真值）
    def render(self, router_status: dict[str, dict[str, Any]]) -> str:
        lines: list[str] = []
        # 按（注册顺序的）指标名分组输出：先 # HELP / # TYPE，再该指标的全部样本行。
        # sorted 让多次渲染的输出顺序稳定，便于测试断言和 diff
        names = sorted({name for name, _ in self._counters} | {name for name, _ in self._histograms})
        for name in names:
            metric_type, help_text = self._metadata.get(name, ("counter", ""))
            if help_text:
                lines.append(f"# HELP {name} {help_text}")
            lines.append(f"# TYPE {name} {metric_type}")
            # 同名指标的样本行按标签字典序排列，保证输出稳定
            samples = sorted(
                [(labels, value) for (n, labels), value in self._counters.items() if n == name]
            )
            for labels, value in samples:
                lines.append(f"{name}{_format_labels(labels)} {value}")
            histograms = sorted(
                [(labels, h) for (n, labels), h in self._histograms.items() if n == name]
            )
            for labels, histogram in histograms:
                # 直方图按 Prometheus 惯例展开为 _bucket 系列（每个桶一行）+ _sum + _count。
                # strict=True：桶边界和计数必然等长（同在 _Histogram.__init__ 创建），
                # 不等长说明代码有 bug，应该当场炸出来而不是静默丢桶
                for bound, count in zip(histogram.buckets, histogram.counts, strict=True):
                    le = "+Inf" if bound == math.inf else _format_number(bound)
                    lines.append(
                        f"{name}_bucket{_format_labels(labels + (('le', le),))} {count}"
                    )
                lines.append(f"{name}_sum{_format_labels(labels)} {_format_number(histogram.sum)}")
                lines.append(f"{name}_count{_format_labels(labels)} {histogram.count}")
        # 熔断 gauge：从路由器状态拉取，不属于注册表（始终输出，即使全 0，
        # 让抓取方能提前发现这些指标的存在）
        lines.append("# HELP gateway_circuit_open Circuit breaker open flag per provider (1=open).")
        lines.append("# TYPE gateway_circuit_open gauge")
        for provider, status in sorted(router_status.items()):
            lines.append(f'gateway_circuit_open{{provider="{provider}"}} {int(bool(status.get("open")))}')
        lines.append("# HELP gateway_circuit_failures Consecutive failures per provider.")
        lines.append("# TYPE gateway_circuit_failures gauge")
        for provider, status in sorted(router_status.items()):
            lines.append(f'gateway_circuit_failures{{provider="{provider}"}} {status.get("failures", 0)}')
        return "\n".join(lines) + "\n"


# 把标签键值对列表格式化成 Prometheus 的 {k="v",...} 形式，并做标签值转义。
# 转义规则（Prometheus 文本格式规范）：标签值中的反斜杠、双引号、换行
# 必须分别转义成 \\、\"、\n，否则抓取器解析失败。
def _format_labels(labels: tuple[tuple[str, str], ...]) -> str:
    if not labels:
        return ""
    parts = [f'{key}="{_escape_label_value(value)}"' for key, value in labels]
    return "{" + ",".join(parts) + "}"


def _escape_label_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


# 数值格式化：整数不带小数点（Prometheus 惯例），浮点去掉多余尾零
def _format_number(value: float) -> str:
    if value == int(value):
        return str(int(value))
    return repr(value)


# 模块级渲染入口（GET /metrics 调用）：委托给 MetricsRegistry.render。
# 独立成函数而不是让路由直接调 registry.render，是为了让路由层依赖
# 模块级 API（与项目其他 core 模块的用法一致），也方便单独测试渲染逻辑。
def render_prometheus(registry: MetricsRegistry, router_status: dict[str, dict[str, Any]]) -> str:
    return registry.render(router_status)


# 指标的 # HELP 文本（英文，Prometheus 生态惯例）。
# 键 = 指标名。这里就是 contracts/metrics-api.md 指标清单的单一实现侧事实来源。
_HELP_TEXTS: dict[str, str] = {
    "gateway_requests_total": "Total completed gateway requests.",
    "gateway_request_errors_total": "Total failed gateway requests by error type.",
    "gateway_request_duration_ms": "Gateway request duration in milliseconds.",
    "gateway_ttft_ms": "Time to first token for streaming requests in milliseconds.",
    "gateway_retries_total": "Total same-route retries.",
    "gateway_fallbacks_total": "Total route fallbacks (each route switch counts as 1).",
    "gateway_upstream_errors_total": "Total upstream failures by retryability.",
    "gateway_structured_repairs_total": "Total structured-output repair retries.",
}
