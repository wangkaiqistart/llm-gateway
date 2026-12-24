# ============================================================================
# 网关端到端测试：每个用例都通过真实的 HTTP 接口调用网关，上游用 MockTransport 模拟。
# 覆盖的功能点：
#   1. 重试 + 故障转移 + 用量与成本记录
#   2. 结构化输出本地校验 + 自动修复
#   3. Prompt 模板版本、渲染与注入
#   4. SSE 流式转发 + 流式用量提取 + 流式检查点
#   5. Responses API 转发 + 鉴权失败的错误格式
#   6. 入口限流 + OpenAI 风格的 429 错误
#
# 测试参数说明：
#   tmp_path      pytest 内置 fixture，每个测试一个独立的临时目录，用来存放 SQLite 文件
#   auth_headers  conftest.py 中定义的 fixture，带合法 API Key 的请求头
#   @pytest.mark.asyncio  由 pytest-asyncio 插件提供，让 async 测试函数在事件循环中运行
# ============================================================================

from __future__ import annotations

import json

import httpx
import pytest

from tests.conftest import gateway_client, make_config

ADMIN_HEADERS = {"x-api-key": "test-admin"}


# 功能点：同一路由的重试、切换到备用路由（fallback），以及用量 / 成本记录是否正确。
# 模拟的上游行为：primary 总是返回 429（限流，属于可重试状态码），fallback 正常返回。
# 预期调用顺序：primary 第 1 次 → 429 → 退避重试 primary 第 2 次 → 429 → 重试次数用完 → 切换到 fallback 成功
@pytest.mark.asyncio
async def test_chat_retries_then_falls_back_and_records_usage(tmp_path, auth_headers):
    # 按顺序记录网关实际打到了哪个上游、用的哪个模型名
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append((request.url.host, body["model"]))
        if request.url.host == "primary.test":
            return httpx.Response(429, json={"error": {"message": "busy"}})
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl_1",
                "object": "chat.completion",
                "model": body["model"],
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "hello"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        )

    config = make_config(tmp_path / "gateway.db")
    async with gateway_client(config, handler) as client:
        response = await client.post(
            "/v1/chat/completions",
            headers=auth_headers,
            json={"model": "smart", "messages": [{"role": "user", "content": "hi"}]},
        )
        # 客户端感知不到中间的失败，拿到的是 fallback 的正常结果
        assert response.status_code == 200
        assert response.json()["choices"][0]["message"]["content"] == "hello"
        # 响应头带有网关生成的请求 ID
        assert response.headers["x-request-id"].startswith("req_")
        # 调用顺序：primary 共尝试 2 次（max_attempts_per_route=2），然后切换到 fallback；
        # 同时验证发给上游的 model 已从别名 smart 替换成了各自的真实模型名
        assert calls == [
            ("primary.test", "primary-model"),
            ("primary.test", "primary-model"),
            ("fallback.test", "fallback-model"),
        ]

        # 查询用量记录（按时间倒序，[0] 就是刚才那次请求）
        usage = (await client.get("/admin/usage", headers=ADMIN_HEADERS)).json()["data"][0]
        attempts = json.loads(usage["metadata_json"])["attempts"]
        assert [item["http_status"] for item in attempts] == [429, 429, None]
        assert attempts[-1]["result"] == "success"
        # 最终由 fallback 处理
        assert usage["provider"] == "fallback"
        assert usage["input_tokens"] == 10
        assert usage["output_tokens"] == 5
        # 重试 1 次：primary 第 2 次尝试算一次重试；切换路由不算重试
        assert usage["retries"] == 1
        # 成功路由在候选列表中的下标是 1，表示发生了一次故障转移
        assert usage["fallbacks"] == 1
        # 成本按 fallback-model 的价格计算：10 × 3 / 1e6 + 5 × 4 / 1e6 = 0.00005
        # pytest.approx 做近似比较，避免浮点误差导致断言失败
        assert usage["cost_usd"] == pytest.approx(0.00005)


# 功能点：结构化输出的本地 JSON Schema 校验，以及校验失败后的自动修复。
# 模拟的上游行为：第 1 次返回 {"name": 123}（name 应该是字符串，不符合 Schema），
#                 第 2 次返回 {"name": "Ada"}（符合 Schema）。
@pytest.mark.asyncio
async def test_structured_output_is_locally_validated_and_repaired(tmp_path, auth_headers):
    # 统计上游被调用的次数
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        # nonlocal：在内部函数里修改外层函数的变量 call_count
        nonlocal call_count
        call_count += 1
        body = json.loads(request.content)
        content = '{"name": 123}' if call_count == 1 else '{"name": "Ada"}'
        # 验证第 2 次（修复）请求的最后一条消息就是网关追加的修复指令
        if call_count == 2:
            assert "failed JSON Schema validation" in body["messages"][-1]["content"]
        return httpx.Response(
            200,
            json={
                "id": f"chatcmpl_{call_count}",
                "choices": [{"message": {"role": "assistant", "content": content}}],
                "usage": {"prompt_tokens": 4, "completion_tokens": 2},
            },
        )

    # 只保留一条路由，排除故障转移的干扰，专注测试结构化输出逻辑
    config = make_config(
        tmp_path / "gateway.db",
        models={"smart": {"routes": [{"provider": "primary", "model": "primary-model", "api": "chat"}]}},
    )
    # 要求输出一个只含字符串字段 name 的对象：name 必填，且不允许出现其他字段
    schema = {
        "type": "object",
        "properties": {"name": {"type": "string"}},
        "required": ["name"],
        "additionalProperties": False,
    }
    async with gateway_client(config, handler) as client:
        response = await client.post(
            "/v1/chat/completions",
            headers=auth_headers,
            json={
                "model": "smart",
                "messages": [{"role": "user", "content": "Name"}],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "person", "strict": True, "schema": schema},
                },
            },
        )
        # 客户端拿到的是修复后合格的结果
        assert response.status_code == 200
        assert json.loads(response.json()["choices"][0]["message"]["content"]) == {"name": "Ada"}
        # 上游共被调用 2 次：原始请求 1 次 + 修复 1 次（structured_output_retries=1）
        assert call_count == 2


# 功能点：Prompt 模板的创建（版本号）、渲染预览，以及在 Chat 请求中通过 gateway_prompt 自动注入。
@pytest.mark.asyncio
async def test_prompt_version_render_and_injection(tmp_path, auth_headers):
    # 保存网关发给上游的每个请求体，用来检查模板是否被正确注入
    upstream_bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        upstream_bodies.append(body)
        return httpx.Response(
            200,
            json={
                # usage 为空字典：验证上游不返回用量时，网关也能正常处理（Token 记为 0）
                "id": "chatcmpl_prompt",
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {},
            },
        )

    config = make_config(tmp_path / "gateway.db")
    async with gateway_client(config, handler) as client:
        created = await client.post(
            "/v1/prompts",
            headers=ADMIN_HEADERS,
            json={
                "id": "reviewer",
                "name": "Reviewer",
                "content": "You review {{ language }} code.",
                "role": "system",
            },
        )
        # 创建成功返回 201；这是该 id 的第一个版本，版本号为 1
        assert created.status_code == 201
        assert created.json()["version"] == 1

        # 渲染预览：{{ language }} 被替换成变量值 Python
        rendered = await client.post(
            "/v1/prompts/reviewer/render",
            headers=ADMIN_HEADERS,
            json={"variables": {"language": "Python"}},
        )
        assert rendered.json()["content"] == "You review Python code."

        response = await client.post(
            "/v1/chat/completions",
            headers=auth_headers,
            json={
                "model": "smart",
                "messages": [{"role": "user", "content": "Review this"}],
                "gateway_prompt": {"id": "reviewer", "variables": {"language": "Python"}},
            },
        )
        assert response.status_code == 200
        # 注入位置：默认 position=prepend，渲染结果作为第一条消息，角色是模板配置的 system
        assert upstream_bodies[-1]["messages"][0] == {
            "role": "system",
            "content": "You review Python code.",
        }


# 功能点：SSE 流式透明转发、从流中提取 Token 用量、记录 TTFT、流式检查点。
# 模拟的上游行为：一次性返回包含 3 个 SSE 事件的流：
#   事件 1：文本增量 "Hi"
#   事件 2：choices 为空，只带 usage（OpenAI 在开启 include_usage 时，会在最后一个事件中给出用量）
#   事件 3：结束标记 [DONE]
@pytest.mark.asyncio
async def test_streaming_sse_is_forwarded_and_usage_is_captured(tmp_path, auth_headers):
    def handler(_: httpx.Request) -> httpx.Response:
        sse = (
            'data: {"id":"chatcmpl_s","choices":[{"delta":{"content":"Hi"}}]}\n\n'
            'data: {"id":"chatcmpl_s","choices":[],"usage":{"prompt_tokens":3,"completion_tokens":1}}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, content=sse, headers={"content-type": "text/event-stream"})

    # 开启流式检查点。flush_interval_seconds=1 秒，测试流程远不到 1 秒，
    # 所以流式过程中不会触发中途落盘，只会在流结束时由 finally 写入最终检查点
    config = make_config(
        tmp_path / "gateway.db",
        stream_checkpoint={"enabled": True, "flush_interval_seconds": 1, "max_chars": 10_000},
    )
    async with gateway_client(config, handler) as client:
        # client.stream 以流的方式发请求，aread() 读完整个响应体
        async with client.stream(
            "POST",
            "/v1/chat/completions",
            headers=auth_headers,
            json={"model": "smart", "messages": [{"role": "user", "content": "hi"}], "stream": True},
        ) as response:
            body = (await response.aread()).decode()
        # 上游的 SSE 内容被原样转发给客户端，包括结束标记
        assert response.status_code == 200
        assert '"content":"Hi"' in body
        assert "data: [DONE]" in body

        # 网关边转发边解析，从最后一个事件中提取到了 Token 用量
        usage = (await client.get("/admin/usage", headers=ADMIN_HEADERS)).json()["data"][0]
        assert usage["input_tokens"] == 3
        assert usage["output_tokens"] == 1
        # 流式请求记录了首 Token 延迟（TTFT）
        assert usage["first_token_ms"] is not None
        # 用响应头里的请求 ID 查询检查点：状态为 success，内容是累计的文本增量
        checkpoint = (
            await client.get(
                f"/v1/streams/{response.headers['x-request-id']}/checkpoint", headers=ADMIN_HEADERS
            )
        ).json()
        assert checkpoint["status"] == "success"
        assert checkpoint["content"] == "Hi"


# 功能点：Responses API 的转发路径和模型名替换；不带 API Key 时返回 OpenAI 风格的 401 错误。
@pytest.mark.asyncio
async def test_responses_api_and_auth_error(tmp_path, auth_headers):
    # 在模拟上游中直接断言：请求路径必须是 /v1/responses，且 model 已替换为真实模型名
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/responses"
        body = json.loads(request.content)
        assert body["model"] == "primary-model"
        return httpx.Response(
            200,
            json={
                "id": "resp_1",
                "object": "response",
                "output_text": "done",
                "output": [],
                "usage": {"input_tokens": 2, "output_tokens": 1},
            },
        )

    config = make_config(tmp_path / "gateway.db")
    async with gateway_client(config, handler) as client:
        # 不带请求头：鉴权失败，返回 401，错误类型为 authentication_error
        unauthorized = await client.get("/v1/models")
        assert unauthorized.status_code == 401
        assert unauthorized.json()["error"]["type"] == "authentication_error"

        # input 为字符串形式的 Responses API 请求，上游的响应原样返回给客户端
        response = await client.post(
            "/v1/responses",
            headers=auth_headers,
            json={"model": "smart", "input": "hello"},
        )
        assert response.status_code == 200
        assert response.json()["output_text"] == "done"


# 功能点：入口限流（令牌桶）生效，并且 429 错误体符合 OpenAI 格式。
@pytest.mark.asyncio
async def test_gateway_rate_limit_uses_openai_error_shape(tmp_path, auth_headers):
    # /v1/models 只读取本地配置，不应该访问上游；万一访问了，这里直接让测试失败
    def handler(_: httpx.Request) -> httpx.Response:
        raise AssertionError("Model listing must not call an upstream provider")

    # 桶容量 1、每分钟补 1 个令牌：第 1 个请求消耗掉唯一的令牌，紧接着的第 2 个请求必然被拒绝
    config = make_config(
        tmp_path / "gateway.db",
        rate_limit={"enabled": True, "requests_per_minute": 1, "burst": 1},
    )
    async with gateway_client(config, handler) as client:
        first = await client.get("/v1/models", headers=auth_headers)
        second = await client.get("/v1/models", headers=auth_headers)
        assert first.status_code == 200
        # 第 2 个请求被限流，错误的 type 和 code 都符合约定
        assert second.status_code == 429
        assert second.json()["error"]["type"] == "rate_limit_error"
        assert second.json()["error"]["code"] == "rate_limit_exceeded"


@pytest.mark.parametrize("configured", [False, True])
@pytest.mark.parametrize("stream", [False, True])
async def test_upstream_401_diagnoses_key_without_echoing_it(tmp_path, auth_headers, configured, stream):
    from pydantic import SecretStr

    config = make_config(tmp_path / "gateway.db")
    config.providers["primary"].api_key = SecretStr("provider-test-key" if configured else "")

    def handler(request: httpx.Request) -> httpx.Response:
        expected = "Bearer provider-test-key" if configured else None
        assert request.headers.get("Authorization") == expected
        return httpx.Response(401, json={"error": {"message": "invalid provider-test-key"}})

    async with gateway_client(config, handler) as client:
        response = await client.post(
            "/v1/chat/completions",
            headers=auth_headers,
            json={
                "model": "smart::primary::primary-model",
                "messages": [{"role": "user", "content": "test"}],
                "stream": stream,
            },
        )
        assert response.status_code == (200 if stream else 401)
        error = json.loads(response.text.splitlines()[0][6:]) if stream else response.json()
        message = error["error"]["message"]
        assert "primary: HTTP 401" in message
        assert ("核对供应商密钥" if configured else "未加载供应商密钥") in message
        assert "provider-test-key" not in response.text


async def test_stream_attempts_capture_404_then_fallback(tmp_path, auth_headers):
    config = make_config(tmp_path / "gateway.db")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "primary.test":
            return httpx.Response(404, json={"error": {"message": "private context"}})
        return httpx.Response(200, content=b"data: [DONE]\n\n")

    async with gateway_client(config, handler) as client:
        await client.post(
            "/v1/chat/completions", headers=auth_headers,
            json={"model": "smart", "messages": [{"role": "user", "content": "hello"}], "stream": True},
        )
        row = (await client.get("/admin/usage", headers=ADMIN_HEADERS)).json()["data"][0]
        attempts = json.loads(row["metadata_json"])["attempts"]
        assert [(a["provider"], a["http_status"]) for a in attempts] == [("primary", 404), ("fallback", None)]
        assert attempts[-1]["result"] == "success"
        assert "private context" not in row["metadata_json"]
