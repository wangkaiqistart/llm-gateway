# ============================================================================
# 上游客户端模块：负责向上游供应商发送 HTTP 请求，并把各种失败统一转换成 UpstreamError。
#
# 在整体架构中的位置：
#   GatewayService 选好路由后调用本模块：
#     - request_json：非流式请求，等上游返回完整 JSON
#     - open_stream： 流式请求，只建立连接并拿到响应头，响应体由调用方逐块读取
#   本模块只负责“发一次请求”，不负责重试与 fallback，那些逻辑在 GatewayService 中。
#
# 错误分类（决定 GatewayService 是否重试同一路由）：
#   - 超时 / 网络错误                    → retryable=True（临时故障，重试可能成功）
#   - 状态码在 retry.retry_statuses 中   → retryable=True（如 429、503）
#   - 其他 HTTP 错误、上游返回非法 JSON  → retryable=False
# ============================================================================

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import GatewayConfig, ProviderConfig
from app.core.errors import UpstreamError
from app.services.providers import destination


# 已建立的上游流式连接。
# response 的响应头已经收到，但响应体还没读；调用方用 response.aiter_bytes() 逐块读取，
# 读完或出错后必须调用 response.aclose() 释放连接（GatewayService.stream 在 finally 里做了这件事）。
@dataclass
class OpenStream:
    response: httpx.Response
    provider_name: str


class UpstreamClient:
    # 参数：
    #   config  网关配置，用来查找供应商信息和可重试状态码
    #   client  可选的外部 httpx.AsyncClient；测试时传入带 MockTransport 的客户端
    def __init__(self, config: GatewayConfig, client: httpx.AsyncClient | None = None) -> None:
        self.config = config
        # 整个应用共用一个 AsyncClient，复用连接池（keep-alive），避免每次请求都重新进行 TCP/TLS 握手
        self.client = client or httpx.AsyncClient()
        # 记录客户端是不是自己创建的：只有自己创建的才由自己关闭，外部传入的由调用方负责关闭
        self._owns_client = client is None

    # 服务关闭时释放连接池（由 app/main.py 的 lifespan 调用）
    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    # 构造发往上游的请求头。
    # 参数 request_id：网关为本次请求生成的 ID，通过 X-Request-ID 透传给上游，便于跨系统排查日志
    def _headers(self, provider: ProviderConfig, request_id: str) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-Request-ID": request_id,
            # 供应商自定义头放在最后展开，可以覆盖上面的默认值
            **provider.extra_headers,
        }
        # 网关用自己配置的供应商 Key 调用上游，客户端传给网关的 Key 不会转发出去
        api_key = provider.api_key.get_secret_value()
        # 没配置 Key 时（例如本地部署的模型不需要鉴权）不加 Authorization 头
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    # 构造超时配置：timeout 作为读取、写入、连接池等待的默认超时，connect 单独覆盖连接超时
    def _timeout(self, provider: ProviderConfig) -> httpx.Timeout:
        return httpx.Timeout(
            timeout=provider.timeout_seconds,
            connect=provider.connect_timeout_seconds,
        )

    async def available_models(self, name: str) -> set[str]:
        """只读探测已配置的供应商目录，不发起模型生成，不跟随外部跳转。"""
        provider = self.config.providers[name]
        url, extra, extensions = await destination(provider, "/v1/models")
        headers = {**self._headers(provider, "catalog"), **extra}
        try:
            response = await self.client.get(
                url, headers=headers, extensions=extensions,
                timeout=httpx.Timeout(15, connect=provider.connect_timeout_seconds), follow_redirects=False,
            )
        except httpx.TimeoutException as exc:
            raise UpstreamError(f"{name} 模型目录请求超时，请检查上游网络", status_code=504) from exc
        except httpx.HTTPError as exc:
            raise UpstreamError(f"{name} 连接失败，请检查地址和网络") from exc
        if response.status_code in (401, 403):
            raise UpstreamError(f"{name} 上游认证或授权失败（HTTP {response.status_code}）")
        if not response.is_success:
            raise UpstreamError(f"{name} 模型目录返回 HTTP {response.status_code}")
        try:
            data = response.json()["data"]
            if isinstance(data, list):
                return {item["id"] for item in data if isinstance(item["id"], str)}
        except (ValueError, KeyError, TypeError):
            pass
        raise UpstreamError(f"{name} 未返回有效的模型目录")

    # 发送非流式请求，返回上游的 JSON 响应。
    # 参数：
    #   provider_name  供应商名称（providers 的键）
    #   path           接口路径，如 "/v1/chat/completions"
    #   body           请求体，其中 model 已替换为上游真实模型名
    #   request_id     网关请求 ID
    # 返回值：上游响应体字典
    # 可能抛出：UpstreamError（网络错误、超时、HTTP 错误、非法 JSON）
    async def request_json(
        self,
        provider_name: str,
        path: str,
        body: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        provider = self.config.providers[provider_name]
        url, extra, extensions = await destination(provider, path)
        try:
            response = await self.client.post(
                url,
                headers={**self._headers(provider, request_id), **extra},
                extensions=extensions, follow_redirects=False,
                json=body,
                timeout=self._timeout(provider),
            )
        # 超时和网络错误（连接被拒、DNS 失败、连接被重置等）通常是临时性的，标记为可重试。
        # "from exc" 保留原始异常链，日志里能看到底层原因
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise UpstreamError(
                f"{provider_name}: {type(exc).__name__}", retryable=True,
                reason="timeout" if isinstance(exc, httpx.TimeoutException) else "network",
            ) from exc
        # is_error 表示状态码是 4xx 或 5xx
        if not response.is_success:
            raise self._http_error(provider_name, response)
        try:
            return response.json()
        # 上游返回 200 但响应体不是 JSON（例如被代理拦截后返回了 HTML 页面），这种情况不重试
        except json.JSONDecodeError as exc:
            raise UpstreamError(f"{provider_name}: upstream returned invalid JSON") from exc

    # 建立流式（SSE）连接。
    # 参数与 request_json 相同。
    # 返回值：OpenStream，此时只收到了响应头，响应体还没读取
    # 可能抛出：UpstreamError（建立连接阶段的网络错误、超时、上游返回错误状态码）
    # 只有在“还没向客户端发出任何数据”的阶段出错，才能安全地重试或切换路由，
    # 所以这里要先确认上游返回成功状态码，再把连接交给调用方开始转发。
    async def open_stream(
        self,
        provider_name: str,
        path: str,
        body: dict[str, Any],
        request_id: str,
    ) -> OpenStream:
        provider = self.config.providers[provider_name]
        url, extra, extensions = await destination(provider, path)
        # 先构造请求对象，再用 send(stream=True) 发送：这样拿到响应头后就返回，不会等待整个响应体
        request = self.client.build_request(
            "POST",
            url,
            # 流式请求的 Accept 改为 text/event-stream（SSE 的 MIME 类型）
            headers={**self._headers(provider, request_id), **extra, "Accept": "text/event-stream"},
            extensions=extensions,
            json=body,
            timeout=self._timeout(provider),
        )
        try:
            response = await self.client.send(request, stream=True, follow_redirects=False)
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise UpstreamError(
                f"{provider_name}: {type(exc).__name__}", retryable=True,
                reason="timeout" if isinstance(exc, httpx.TimeoutException) else "network",
            ) from exc
        if not response.is_success:
            # 流式模式下响应体不会自动读取，要先 aread() 读完，_http_error 才能解析出错误详情；
            # 解析完立即 aclose() 关闭连接，防止连接泄漏、占满连接池
            await response.aread()
            error = self._http_error(provider_name, response)
            await response.aclose()
            raise error
        return OpenStream(response=response, provider_name=provider_name)

    # 把上游的 HTTP 错误响应转换成 UpstreamError。
    # 返回值：UpstreamError（由调用方抛出），包含是否可重试、对外状态码和上游错误详情
    def _http_error(self, provider_name: str, response: httpx.Response) -> UpstreamError:
        # 状态码在配置的可重试列表中（如 429、503）才标记为可重试
        retryable = response.status_code in self.config.retry.retry_statuses
        message = f"{provider_name}: HTTP {response.status_code}"
        # 上游认证错误可能回显密钥片段，仅返回排查建议，避免写入用量日志。
        if response.status_code == 401:
            provider = self.config.providers[provider_name]
            if not provider.api_key.get_secret_value() and not provider.extra_headers:
                hint = "网关未加载供应商密钥，请检查环境变量并重启网关"
            else:
                hint = "上游认证失败，请核对供应商密钥与服务地址是否匹配"
            return UpstreamError(
                f"{message}。{hint}", status_code=401, retryable=retryable, upstream_status=401, reason="http"
            )
        details: Any = None
        try:
            details = response.json()
            # 如果上游返回 OpenAI 风格的错误体，把 error.message 拼进错误信息，便于排查
            upstream_message = details.get("error", {}).get("message") if isinstance(details, dict) else None
            if upstream_message:
                message = f"{message}: {upstream_message}"
        # 响应体不是 JSON，或者 error 字段不是字典时，退回到保存原始文本（截断到 1000 字符，防止过大）
        except (json.JSONDecodeError, AttributeError):
            details = response.text[:1000]
        # 上游错误正文可能含有认证回显，不将服务端凭据写入日志或返回给调用方。
        secret = self.config.providers[provider_name].api_key.get_secret_value()
        if secret and secret in json.dumps(details, ensure_ascii=False):
            message, details = f"{provider_name}: HTTP {response.status_code}", None
        # 对外状态码：上游 4xx 原样透传（多半是请求本身有问题，客户端需要知道具体原因）；
        # 上游 5xx 统一映射成 502 Bad Gateway，表示是网关后面的服务出了故障
        status = response.status_code if 400 <= response.status_code < 500 else 502
        return UpstreamError(
            message, status_code=status, retryable=retryable, details=details,
            upstream_status=response.status_code, reason="http",
        )
