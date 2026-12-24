# ============================================================================
# 网关核心编排模块：把路由、上游调用、重试、故障转移、结构化输出校验、
# Prompt 注入和用量记录串成一次完整的请求处理流程。
#
# 在整体架构中的位置：
#   app/api/routes.py ──► GatewayService ──┬─► PromptRepository   渲染 Prompt 模板
#                                          ├─► ModelRouter        选择候选路由 / 记录熔断
#                                          ├─► UpstreamClient     调用上游供应商
#                                          ├─► structured         JSON Schema 校验与修复
#                                          └─► UsageRepository    记录用量、成本、检查点
#
# 一次非流式请求（call_json）的完整流程：
#   1. 生成 request_id，创建 UsageEvent 准备记录用量
#   2. 向 ModelRouter 要候选路由列表（首选 + 备选）
#   3. 逐条路由尝试；每条路由内部最多尝试 max_attempts_per_route 次（可重试错误才会重试，重试前指数退避）
#   4. 某条路由成功后，如果请求要求了 JSON Schema，就在本地校验；
#      校验失败且还有修复次数时，把“上次的输出 + 修复提示”追加进对话，回到第 2 步重新请求
#   5. finally 中计算延迟和成本，写入用量记录（无论成功还是失败都会记录）
#
# 一次流式请求（stream）的关键区别：
#   - 一旦向客户端发出了第一个字节，就不能再切换路由：客户端已经收到前一个模型的部分输出，
#     换模型重新生成会让内容前后对不上。所以只在“首字节发出之前”允许重试和故障转移
#   - 边转发边解析 SSE 事件，用来提取 Token 用量和文本增量（写入流式检查点）
#   - 每转发一块数据前检查客户端是否已断开，断开就立即停止，不再浪费上游的 Token
# ============================================================================

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
from fastapi import Request

from app.config import GatewayConfig, RouteTarget
from app.core.errors import GatewayError, StructuredOutputError, UpstreamError, error_payload
from app.core.metrics import (
    REQUEST_DURATION_BUCKETS,
    TTFT_BUCKETS,
    MetricsRegistry,
)
from app.schemas import PromptReference
from app.services.prompts import PromptRepository
from app.services.router import ModelRouter
from app.services.structured import (
    content_from_response,
    repair_instruction,
    schema_from_request,
    validate_response,
)
from app.services.upstream import UpstreamClient
from app.services.usage import UsageEvent, UsageRepository, usage_from_payload

logger = logging.getLogger(__name__)


def _record_attempt(
    event: UsageEvent, target: RouteTarget, started: float, error: UpstreamError | None = None,
    *, cancelled: bool = False,
) -> None:
    # 只保留排障字段，避免将上游原始响应或请求正文写入轨迹。
    if event.metadata is None:
        event.metadata = {}
    event.metadata.setdefault("attempts", []).append({
        "provider": target.provider,
        "model": target.model,
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
        "result": "cancelled" if cancelled else error.reason if error else "success",
        "http_status": error.upstream_status if error else None,
    })


class GatewayService:
    # 依赖的各个组件都通过构造函数传入（依赖注入），测试时可以替换成假对象。
    # 整个应用只创建一个 GatewayService 实例（见 app/main.py 的 lifespan）。
    # metrics 是可选的：不传时所有埋点静默跳过（向后兼容既有调用方）
    def __init__(
        self,
        config: GatewayConfig,
        router: ModelRouter,
        upstream: UpstreamClient,
        prompts: PromptRepository,
        usage: UsageRepository,
        metrics: MetricsRegistry | None = None,
    ) -> None:
        self.config = config
        self.router = router
        self.upstream = upstream
        self.prompts = prompts
        self.usage = usage
        self.metrics = metrics

    # 指标旁路上报的统一入口：任何观测失败只记日志，绝不影响业务请求。
    # 与 _record_usage_safely 同一哲学（宪法原则 V：观测是辅助功能）。
    # 参数与 MetricsRegistry 方法一一对应，直接转发
    def _observe(self, method: str, *args: Any, **kwargs: Any) -> None:
        if self.metrics is None:
            return
        try:
            getattr(self.metrics, method)(*args, **kwargs)
        except Exception:
            logger.exception("Failed to record metric %s", method)

    # 请求级指标收尾（成功/失败/取消统一入口）。
    # 参数：
    #   api      "chat" 或 "responses"（指标 endpoint 标签用短名，data-model.md §2.1）
    #   event    已填充完毕的用量事件，指标字段全部从它读取
    #   duration_ms  请求总耗时（毫秒）
    def _report_request_metrics(self, api: str, event: UsageEvent, duration_ms: float) -> None:
        # 指标中的 model 标签统一用客户端请求的别名；锁定路由（别名::供应商::模型）
        # 时取别名部分，避免标签基数膨胀
        model_label = event.requested_model.split("::")[0]
        self._observe(
            "inc_counter", "gateway_requests_total", endpoint=api, model=model_label, status=event.status
        )
        if event.status == "error" and event.error_type:
            self._observe(
                "inc_counter",
                "gateway_request_errors_total",
                endpoint=api,
                model=model_label,
                error_type=event.error_type,
            )
        self._observe(
            "observe_histogram",
            "gateway_request_duration_ms",
            duration_ms,
            buckets=REQUEST_DURATION_BUCKETS,
            endpoint=api,
            model=model_label,
        )
        # TTFT 不在这里计入：非流式请求的 first_token_ms 恒为 None（现有行为），
        # 流式请求的 TTFT 已在首字节时刻单独计入（见 stream 的埋点），
        # 收尾再计会重复。留此注释说明口径，防止将来误加。

    # 预处理请求体：去掉网关扩展字段，并把 Prompt 模板的渲染结果注入请求。
    # 参数：
    #   api         "chat" 或 "responses"
    #   raw_body    客户端请求体（已用 model_dump 转成字典）
    #   prompt_ref  请求中的 gateway_prompt 字段；None 表示没有引用模板
    # 返回值：(处理后的请求体, (模板 ID, 模板版本))；没有引用模板时第二项是 (None, None)
    # 可能抛出：GatewayError 404（模板不存在）/ 422（渲染失败），由 PromptRepository.render 抛出
    async def prepare_body(
        self,
        api: str,
        raw_body: dict[str, Any],
        prompt_ref: PromptReference | None,
    ) -> tuple[dict[str, Any], tuple[str | None, int | None]]:
        # 浅拷贝一份再修改，不改动调用方传入的字典
        body = dict(raw_body)
        # gateway_prompt 是网关私有字段，上游不认识，必须删掉，否则部分供应商会因为未知参数报 400
        body.pop("gateway_prompt", None)
        if prompt_ref is None:
            return body, (None, None)
        # 归档拦截（specs/003 FR-003）：引用已归档模板按“不存在”处理，
        # 但 message 明确提及 archived 与模板 ID——防止“幽灵模板”静默生效，
        # 也让排障方一眼看出是归档而非拼写错误（SC-007）。
        existing = await self.prompts.get(prompt_ref.id, prompt_ref.version)
        if existing.archived:
            raise GatewayError(
                f"Prompt {prompt_ref.id!r} is archived (archived templates are rejected)",
                status_code=404,
                error_type="invalid_request_error",
                code="prompt_not_found",
            )
        prompt, rendered = await self.prompts.render(prompt_ref.id, prompt_ref.variables, prompt_ref.version)
        if api == "chat":
            # Chat API：渲染结果作为一条消息，角色用模板配置的 role（system 或 developer）
            message = {"role": prompt.role, "content": rendered}
            # 复制一份消息列表再插入，避免修改原列表
            messages = list(body.get("messages", []))
            if prompt_ref.position == "append":
                messages.append(message)
            else:
                # 默认插到最前面，这是 system 消息的常规位置
                messages.insert(0, message)
            body["messages"] = messages
        else:
            # Responses API 没有 system 消息，系统指令放在 instructions 字段中。
            # 客户端自己也写了 instructions 时，模板内容放在前面，中间空一行拼接，两者都保留
            existing = body.get("instructions")
            body["instructions"] = f"{rendered}\n\n{existing}" if existing else rendered
        # 返回模板 ID 和版本，后续写进用量记录，便于按模板版本统计
        return body, (prompt.id, prompt.version)

    # 处理非流式请求：带重试、故障转移和结构化输出修复。
    # 参数：
    #   api             "chat" 或 "responses"
    #   body            prepare_body 处理后的请求体
    #   identity        调用方身份指纹
    #   prompt_meta     (模板 ID, 模板版本)
    #   client_request  可选的客户端请求对象；传入时把 request_id 回写到
    #                   request.state，供访问日志中间件在响应阶段读取。
    #                   默认 None 保持既有调用方（如测试直接调服务层）兼容
    # 返回值：(上游响应体, 网关请求 ID)
    # 可能抛出：
    #   GatewayError       路由不存在（404）/ 没有健康路由（503）
    #   UpstreamError      所有路由都失败，抛出最后一次的错误
    #   StructuredOutputError  修复次数用完后输出仍不合格（422）
    async def call_json(
        self,
        api: str,
        body: dict[str, Any],
        identity: str,
        prompt_meta: tuple[str | None, int | None],
        client_request: Request | None = None,
    ) -> tuple[dict[str, Any], str]:
        # 请求 ID：req_ 前缀 + 32 位随机十六进制，同时作为用量记录的主键
        request_id = f"req_{uuid.uuid4().hex}"
        # 回写请求 ID 给访问日志中间件（生成即写，后续任何失败路径都能拿到）
        if client_request is not None:
            client_request.state.request_id = request_id
        # perf_counter 是高精度计时器，适合测量耗时（不受系统时间调整影响）
        started = time.perf_counter()
        requested_model = str(body["model"])
        event = UsageEvent(
            request_id=request_id,
            api_key_hash=identity,
            endpoint=f"/v1/{'chat/completions' if api == 'chat' else 'responses'}",
            requested_model=requested_model,
            prompt_id=prompt_meta[0],
            prompt_version=prompt_meta[1],
        )
        # 请求要求的 JSON Schema；None 表示不需要做结构化输出校验
        schema = schema_from_request(api, body)
        # 当前要发送的请求体；结构化输出修复时会往里追加对话，所以单独复制一份
        working_body = dict(body)
        # 记住最后一次上游错误，所有路由都失败时把它抛给客户端，比笼统的“全部失败”更有排查价值
        last_error: GatewayError | None = None
        # 已经进行的结构化输出修复次数
        structured_attempt = 0
        try:
            # 外层循环：每一轮是一次“完整的路由尝试 + 结构化校验”；
            # 只有结构化校验失败、需要修复时才会进入下一轮
            while True:
                result: dict[str, Any] | None = None
                selected: RouteTarget | None = None
                # 每一轮都重新获取候选路由：熔断状态可能已经变化，轮询计数器也会前进
                candidates = self.router.candidates(requested_model, api, working_body)
                # 中层循环：按顺序尝试每条路由（故障转移）
                for route_index, target in enumerate(candidates):
                    selected = target
                    # 把别名替换成上游真实模型名，并强制非流式
                    upstream_body = {**working_body, "model": target.model, "stream": False}
                    # 内层循环：同一路由的重试
                    for attempt in range(self.config.retry.max_attempts_per_route):
                        attempt_started = time.perf_counter()
                        try:
                            result = await self.upstream.request_json(
                                target.provider,
                                "/v1/chat/completions" if api == "chat" else "/v1/responses",
                                upstream_body,
                                request_id,
                            )
                            # 成功：重置该供应商的熔断计数
                            _record_attempt(event, target, attempt_started)
                            self.router.record_success(target.provider)
                            # Token 用累加（+=）而不是赋值：结构化输出修复会多次调用上游，
                            # 每一次调用都真实消耗了 Token，都要计入成本
                            input_tokens, output_tokens, cached_tokens = usage_from_payload(result)
                            event.input_tokens += input_tokens
                            event.output_tokens += output_tokens
                            event.cached_tokens += cached_tokens
                            # 修复请求可能切换供应商，每次按实际目标计费。
                            event.cost_usd += self.usage.calculate_cost(
                                target.model, input_tokens, output_tokens, cached_tokens,
                                provider=target.provider,
                            )
                            break
                        except UpstreamError as exc:
                            _record_attempt(event, target, attempt_started, exc)
                            last_error = exc
                            # 每次失败都计入熔断统计（包括重试中的失败）
                            self.router.record_failure(target.provider)
                            # 指标：上游错误按可重试性分类计数（FR-005）
                            self._observe(
                                "inc_counter",
                                "gateway_upstream_errors_total",
                                provider=target.provider,
                                retryable=str(exc.retryable).lower(),
                            )
                            # 不可重试的错误（如 400、401），或者重试次数已经用完：放弃这条路由，换下一条
                            if not exc.retryable or attempt + 1 >= self.config.retry.max_attempts_per_route:
                                break
                            event.retries += 1
                            # 指标：同路由重试计数（FR-004）
                            self._observe(
                                "inc_counter",
                                "gateway_retries_total",
                                provider=target.provider,
                                model=requested_model.split("::")[0],
                            )
                            # 等待一段时间再重试，给上游恢复的时间
                            await self._backoff(attempt)
                    if result is not None:
                        # 记录成功路由在候选列表中的下标，0 表示首选路由就成功了，没有发生故障转移
                        event.fallbacks = route_index
                        # 指标：每次路由切换 +1（route_index > 0 意味着经历了 route_index 次切换，
                        # 与 UsageEvent.fallbacks 候选下标口径独立，见 contracts/metrics-api.md 契约第 6 条）
                        if route_index > 0:
                            self._observe(
                                "inc_counter",
                                "gateway_fallbacks_total",
                                amount=route_index,
                                model=requested_model.split("::")[0],
                            )
                        break
                # 所有路由都失败了。正常情况下 last_error 一定有值，"or" 后面的默认错误只是兜底
                if result is None or selected is None:
                    raise last_error or GatewayError("All upstream routes failed", status_code=502)

                event.provider = selected.provider
                event.upstream_model = selected.model
                # 不需要结构化校验，直接返回
                if schema is None:
                    return result, request_id
                try:
                    validate_response(api, result, schema)
                    return result, request_id
                except StructuredOutputError as exc:
                    # 修复次数用完，把校验错误抛给客户端（422）
                    if structured_attempt >= self.config.structured_output_retries:
                        raise
                    structured_attempt += 1
                    event.retries += 1
                    # 指标：结构化输出修复重试计数
                    self._observe(
                        "inc_counter",
                        "gateway_structured_repairs_total",
                        model=requested_model.split("::")[0],
                    )
                    # 构造修复请求：在原对话后追加“模型上次的输出”和“修复指令”，
                    # 让模型看到自己错在哪里，然后进入下一轮 while 循环重新请求
                    working_body = self._body_with_repair(
                        api, working_body, result, repair_instruction(exc, schema)
                    )
        except GatewayError as exc:
            # 记录失败信息后重新抛出，由全局异常处理器转成 HTTP 错误响应
            event.status = "error"
            event.status_code = exc.status_code
            event.error_type = exc.error_type
            event.error_message = exc.message
            raise
        finally:
            # 无论成功、失败还是出现未预料的异常都会执行：保证每个请求都有用量记录
            event.latency_ms = round((time.perf_counter() - started) * 1000, 3)
            event.cost_usd = round(event.cost_usd, 10)
            # 指标：请求级收尾（计数 + 延迟直方图；流式场景无 TTFT，非流式才有 first_token）
            self._report_request_metrics(api, event, event.latency_ms)
            await self._record_usage_safely(event)

    # 处理流式（SSE）请求。
    # 参数：
    #   api             "chat" 或 "responses"
    #   body            prepare_body 处理后的请求体
    #   identity        调用方身份指纹
    #   prompt_meta     (模板 ID, 模板版本)
    #   client_request  客户端的请求对象，用来检测客户端是否已断开
    # 返回值：(异步字节生成器, 网关请求 ID)，生成器交给 StreamingResponse 逐块发送
    # 注意：流式请求不做结构化输出校验和修复，因为内容已经实时发给客户端，事后无法撤回。
    # 所有错误都不会以异常形式抛出，而是转成 SSE 错误事件写进流里。
    async def stream(
        self,
        api: str,
        body: dict[str, Any],
        identity: str,
        prompt_meta: tuple[str | None, int | None],
        client_request: Request,
    ) -> tuple[AsyncIterator[bytes], str]:
        request_id = f"req_{uuid.uuid4().hex}"
        # 回写请求 ID 给访问日志中间件（流式场景：响应头 X-Request-ID 与日志能对上）。
        # getattr 防御：测试里传入的假请求对象可能没有 state 属性，回写失败不影响业务
        state = getattr(client_request, "state", None)
        if state is not None:
            state.request_id = request_id
        requested_model = str(body["model"])
        event = UsageEvent(
            request_id=request_id,
            api_key_hash=identity,
            endpoint=f"/v1/{'chat/completions' if api == 'chat' else 'responses'}",
            requested_model=requested_model,
            stream=True,
            prompt_id=prompt_meta[0],
            prompt_version=prompt_meta[1],
        )

        # 内部异步生成器：每 yield 一次，就向客户端发送一块字节。
        # 在 SSE 响应头送出前返回参数错误，预检不消耗轮询序号。
        self.router.candidates(requested_model, api, body, preview=True)
        # 它是闭包，可以直接使用外层的 event、body、request_id 等变量。
        # 注意：stream() 返回时这里的代码还没开始执行，要等 StreamingResponse 开始迭代时才运行，
        # 所以路由错误（如别名不存在）也只能在这里以 SSE 错误事件的形式返回，此时 HTTP 状态码已经是 200。
        async def generate() -> AsyncIterator[bytes]:
            started = time.perf_counter()
            # 是否已经向客户端发出过数据。这是能否重试 / 故障转移的分界线
            emitted = False
            # 上游流是否正常读完
            completed = False
            last_error: GatewayError | None = None
            # 累计的文本增量，用于流式检查点
            checkpoint_content = ""
            # 上次检查点落盘的时间
            last_checkpoint_flush = started
            try:
                candidates = self.router.candidates(requested_model, api, body)
                # 与 call_json 相同的两层循环：外层故障转移，内层同一路由重试
                for route_index, target in enumerate(candidates):
                    upstream_body = {**body, "model": target.model, "stream": True}
                    for attempt in range(self.config.retry.max_attempts_per_route):
                        attempt_started = time.perf_counter()
                        # 先置为 None，finally 中据此判断是否需要关闭连接
                        opened = None
                        try:
                            opened = await self.upstream.open_stream(
                                target.provider,
                                "/v1/chat/completions" if api == "chat" else "/v1/responses",
                                upstream_body,
                                request_id,
                            )
                            # 连接已建立且上游返回了成功状态码，先记下当前路由信息
                            event.provider = target.provider
                            event.upstream_model = target.model
                            event.fallbacks = route_index
                            # 指标：每次路由切换 +1。流式在成功建立连接时更新路由信息，
                            # 切到非首选路由说明前面的路由尝试失败了
                            if route_index > 0:
                                self._observe(
                                    "inc_counter",
                                    "gateway_fallbacks_total",
                                    amount=route_index,
                                    model=requested_model.split("::")[0],
                                )
                            # SSE 解析缓冲区：网络分块的边界和 SSE 事件的边界不一定对齐，
                            # 一个事件可能被拆进两个 chunk，所以要先拼接，再按完整事件解析
                            parse_buffer = ""
                            async for chunk in opened.response.aiter_bytes():
                                # 客户端已断开：立即停止读取，return 后 finally 会关闭上游连接，
                                # 上游随之停止生成，不再浪费 Token。499 表示客户端主动关闭了连接
                                if await client_request.is_disconnected():
                                    _record_attempt(event, target, attempt_started, cancelled=True)
                                    event.status = "cancelled"
                                    event.status_code = 499
                                    return
                                # 收到第一块非空数据：记录首 Token 延迟 TTFT（Time To First Token）
                                if chunk and not emitted:
                                    emitted = True
                                    event.first_token_ms = round((time.perf_counter() - started) * 1000, 3)
                                    # 指标：TTFT 直方图（model 维度，FR-002）。首字节时刻就计入，
                                    # 即使后续流出错也不撤回——TTFT 反映的是首包速度，与最终状态独立
                                    self._observe(
                                        "observe_histogram",
                                        "gateway_ttft_ms",
                                        event.first_token_ms,
                                        buckets=TTFT_BUCKETS,
                                        model=requested_model.split("::")[0],
                                    )
                                # errors="ignore"：一个多字节的 UTF-8 字符（如中文）
                                # 可能被拆在两个 chunk 之间，
                                # 解码失败的字节直接丢弃而不是抛异常。这只影响检查点和用量的解析，
                                # 转发给客户端的仍是原始字节（下面 yield chunk），客户端收到的内容是完整的
                                parse_buffer += chunk.decode("utf-8", errors="ignore")
                                # 解析缓冲区里所有完整的 SSE 事件：更新 event 中的 Token 用量，
                                # 返回剩余未完整的部分和本次新增的文本
                                parse_buffer, delta = self._collect_stream_data(parse_buffer, event)
                                if self.config.stream_checkpoint.enabled and delta:
                                    # 追加文本后只保留末尾 max_chars 个字符，防止内存和数据库占用无限增长
                                    checkpoint_content = (checkpoint_content + delta)[
                                        -self.config.stream_checkpoint.max_chars :
                                    ]
                                    now = time.perf_counter()
                                    # 距上次落盘超过间隔才写库，控制写入频率
                                    if (
                                        now - last_checkpoint_flush
                                        >= self.config.stream_checkpoint.flush_interval_seconds
                                    ):
                                        await self._save_checkpoint_safely(
                                            request_id,
                                            api,
                                            requested_model,
                                            "streaming",
                                            checkpoint_content,
                                        )
                                        last_checkpoint_flush = now
                                # 透明转发：把上游的原始字节原封不动地发给客户端，不做任何改写
                                yield chunk
                            # 上游流正常结束
                            _record_attempt(event, target, attempt_started)
                            self.router.record_success(target.provider)
                            completed = True
                            return
                        except asyncio.CancelledError:
                            _record_attempt(event, target, attempt_started, cancelled=True)
                            raise
                        except (UpstreamError, httpx.HTTPError) as exc:
                            # 统一转成 UpstreamError。读取流的过程中发生的 httpx 异常（如连接中断）
                            # 只有在还没向客户端发出数据时才可以重试
                            if isinstance(exc, UpstreamError):
                                upstream_error = exc
                            else:
                                upstream_error = UpstreamError(
                                    f"{target.provider}: stream interrupted: {type(exc).__name__}",
                                    retryable=not emitted,
                                    reason=(
                                        "timeout"
                                        if isinstance(exc, httpx.TimeoutException)
                                        else "interrupted"
                                    ),
                                )
                            _record_attempt(event, target, attempt_started, upstream_error)
                            last_error = upstream_error
                            self.router.record_failure(target.provider)
                            # 指标：上游错误按可重试性分类计数（流式读流阶段的错误
                            # 只有未发出数据时才可重试，retryable 已按此设置）
                            self._observe(
                                "inc_counter",
                                "gateway_upstream_errors_total",
                                provider=target.provider,
                                retryable=str(upstream_error.retryable).lower(),
                            )
                            # 已经向客户端发出过数据：不能再切换路由（客户端已收到部分内容，换模型会接不上），
                            # 只能发一个 SSE 错误事件和结束标记 [DONE]，通知客户端流异常结束
                            if emitted:
                                event.status = "error"
                                event.status_code = 502
                                event.error_type = "stream_error"
                                event.error_message = upstream_error.message
                                yield self._sse_error(upstream_error)
                                yield b"data: [DONE]\n\n"
                                return
                            # 还没发出数据：与非流式相同，不可重试或次数用完就换下一条路由
                            if (
                                not upstream_error.retryable
                                or attempt + 1 >= self.config.retry.max_attempts_per_route
                            ):
                                break
                            event.retries += 1
                            # 指标：同路由重试计数
                            self._observe(
                                "inc_counter",
                                "gateway_retries_total",
                                provider=target.provider,
                                model=requested_model.split("::")[0],
                            )
                            await self._backoff(attempt)
                        finally:
                            # 无论正常结束、出错还是客户端断开，都关闭上游响应，释放连接回连接池
                            if opened is not None:
                                await opened.response.aclose()
                # 走到这里说明所有路由都失败了，并且失败时还没有向客户端发出过数据。
                # 因为 HTTP 200 响应头已经发出，只能用 SSE 事件的形式告诉客户端出错了
                error = last_error or GatewayError("All upstream routes failed", status_code=502)
                event.status = "error"
                event.status_code = error.status_code
                event.error_type = error.error_type
                event.error_message = error.message
                yield self._sse_error(error)
                yield b"data: [DONE]\n\n"
            # 服务器取消了这个协程（例如客户端断开后 Starlette 取消响应任务，或服务正在关闭）。
            # 记录为 cancelled 后必须重新抛出 CancelledError，否则 asyncio 的取消机制会失效
            except asyncio.CancelledError:
                event.status = "cancelled"
                event.status_code = 499
                raise
            # 路由阶段的错误（别名不存在 404、没有健康路由 503 等），同样以 SSE 错误事件返回
            except GatewayError as exc:
                event.status = "error"
                event.status_code = exc.status_code
                event.error_type = exc.error_type
                event.error_message = exc.message
                yield self._sse_error(exc)
                yield b"data: [DONE]\n\n"
            finally:
                # 只有上游流正常读完才算成功；UsageEvent 的默认状态虽然是 success，
                # 但出错和取消的分支已经改写了它，这里显式设置，保证状态准确
                if completed:
                    event.status = "success"
                    event.status_code = 200
                event.latency_ms = round((time.perf_counter() - started) * 1000, 3)
                # 指标：请求级收尾（计数 + 延迟直方图；TTFT 已在首字节时刻单独计入）
                self._report_request_metrics(api, event, event.latency_ms)
                if event.upstream_model:
                    event.cost_usd = self.usage.calculate_cost(
                        event.upstream_model, event.input_tokens, event.output_tokens, event.cached_tokens,
                        provider=event.provider,
                    )
                # 最后再保存一次检查点，把状态从 streaming 更新为最终状态，并写入最后一段文本
                if self.config.stream_checkpoint.enabled:
                    await self._save_checkpoint_safely(
                        request_id,
                        api,
                        requested_model,
                        event.status,
                        checkpoint_content,
                    )
                await self._record_usage_safely(event)

        # 返回生成器对象（此时尚未开始执行）和请求 ID；请求 ID 要先放进响应头 X-Request-ID
        return generate(), request_id

    # 指数退避 + 随机抖动（jitter）。
    # 参数 attempt：当前是第几次尝试（从 0 开始）
    # 等待时间 = min(base_delay × 2^attempt, max_delay) × [0.75, 1.25] 之间的随机系数。
    # 例如 base_delay=0.25 时：第 1 次重试约等 0.25 秒，第 2 次约等 0.5 秒，第 3 次约等 1 秒……
    # 加随机抖动的原因：很多请求同时失败时，如果都在同一时刻重试，会一起冲击刚恢复的上游，
    # 这叫惊群效应（thundering herd）。随机化能把重试时间错开。
    async def _backoff(self, attempt: int) -> None:
        base = self.config.retry.base_delay_seconds * (2**attempt)
        delay = min(base, self.config.retry.max_delay_seconds)
        await asyncio.sleep(delay * random.uniform(0.75, 1.25))

    # 写入用量记录，失败时只记日志、不抛异常。
    # 用量记录是辅助功能，不能因为数据库故障（如磁盘满、文件被锁）导致业务请求失败。
    # logger.exception 会把完整的异常堆栈一起写进日志。
    async def _record_usage_safely(self, event: UsageEvent) -> None:
        try:
            await self.usage.record(event)
        except Exception:
            logger.exception("Failed to persist usage event %s", event.request_id)

    # 保存流式检查点，同样失败时只记日志，不打断正在进行的流式转发
    async def _save_checkpoint_safely(
        self,
        request_id: str,
        api: str,
        model: str,
        status: str,
        content: str,
    ) -> None:
        try:
            await self.usage.save_checkpoint(request_id, api, model, status, content)
        except Exception:
            logger.exception("Failed to persist stream checkpoint %s", request_id)

    # 构造结构化输出的修复请求：在原对话后追加两条消息。
    #   assistant：模型上一次的错误输出（让模型知道自己之前写了什么）
    #   user：     修复指令（包含具体的校验错误和要求的 Schema）
    # 参数：
    #   api          "chat" 或 "responses"
    #   body         上一轮的请求体
    #   response     上一轮的上游响应
    #   instruction  repair_instruction 生成的修复提示
    # 返回值：新的请求体（不修改传入的 body）
    # @staticmethod：不需要访问 self，声明为静态方法
    @staticmethod
    def _body_with_repair(
        api: str, body: dict[str, Any], response: dict[str, Any], instruction: str
    ) -> dict[str, Any]:
        repaired = dict(body)
        previous = content_from_response(api, response)
        if api == "chat":
            repaired["messages"] = [
                *body.get("messages", []),
                {"role": "assistant", "content": previous},
                {"role": "user", "content": instruction},
            ]
        else:
            # Responses API 的 input 可能是字符串，也可能是列表；
            # 字符串要先包装成一条 user 消息，才能和后面追加的消息组成对话列表
            original = body.get("input", "")
            items = list(original) if isinstance(original, list) else [{"role": "user", "content": original}]
            repaired["input"] = [
                *items,
                {"role": "assistant", "content": previous},
                {"role": "user", "content": instruction},
            ]
        return repaired

    # 解析 SSE 缓冲区中所有完整的事件：提取 Token 用量（写入 event）和文本增量。
    # 参数：
    #   buffer  已经累积的 SSE 文本
    #   event   用量记录对象，解析到 usage 时直接修改它
    # 返回值：(剩余还不完整的缓冲区内容, 本次解析出的文本增量)
    # SSE 格式说明：每个事件由若干行组成，事件之间用一个空行（即 "\n\n"）分隔；
    #   数据行以 "data:" 开头，OpenAI 用 "data: [DONE]" 表示流结束。
    @staticmethod
    def _collect_stream_data(buffer: str, event: UsageEvent) -> tuple[str, str]:
        # SSE 规范允许 \r\n 作为换行，统一成 \n 后再按 "\n\n" 切分
        buffer = buffer.replace("\r\n", "\n")
        text_parts: list[str] = []
        # 每次切出一个完整事件，直到缓冲区里没有完整事件为止
        while "\n\n" in buffer:
            raw_event, buffer = buffer.split("\n\n", 1)
            for line in raw_event.splitlines():
                # 跳过 event:、id:、注释行（以 ":" 开头）等非数据行
                if not line.startswith("data:"):
                    continue
                # 去掉 "data:" 这 5 个字符，以及前后空白
                data = line[5:].strip()
                if not data or data == "[DONE]":
                    continue
                try:
                    payload = json.loads(data)
                except json.JSONDecodeError:
                    # 不是 JSON 的数据行直接跳过；这里只是旁路解析，不能影响转发
                    continue
                # Responses API 的用量在 response.completed 事件的 payload.response.usage 中；
                # Chat API 的用量直接在 payload.usage 中（需要请求时设置 stream_options.include_usage）
                usage_payload = payload.get("response", payload)
                input_tokens, output_tokens, cached_tokens = usage_from_payload(usage_payload)
                # 用赋值而不是累加：流式用量通常只在最后一个事件中给出一次总数，
                # 如果多次给出，以最后一次为准
                if input_tokens or output_tokens:
                    event.input_tokens = input_tokens
                    event.output_tokens = output_tokens
                    event.cached_tokens = cached_tokens
                # Chat API 的文本增量：choices[0].delta.content
                choices = payload.get("choices") or []
                if choices:
                    content = (choices[0].get("delta") or {}).get("content")
                    if isinstance(content, str):
                        text_parts.append(content)
                # Responses API 的文本增量：type 为 response.output_text.delta 的事件中的 delta 字段
                if payload.get("type") == "response.output_text.delta":
                    delta = payload.get("delta")
                    if isinstance(delta, str):
                        text_parts.append(delta)
        # 剩余缓冲区最多保留 64KB（65536 字符）：防止上游一直不发事件分隔符时缓冲区无限增长，耗尽内存
        return buffer[-65536:], "".join(text_parts)

    # 把错误转成一个 SSE 事件，格式为：data: {"error": {...}}\n\n
    # OpenAI SDK 在流中读到带 error 字段的事件时会抛出异常，客户端能感知到错误。
    # ensure_ascii=False 让中文错误信息原样输出
    @staticmethod
    def _sse_error(error: GatewayError) -> bytes:
        return f"data: {json.dumps(error_payload(error), ensure_ascii=False)}\n\n".encode()
