"""agentcore/llm/model_list：上游模型列表拉取与白名单过滤。

安全口径：端点由 web 面可配，所以上游响应体**只回白名单过滤后的模型 ID**；错误
只回状态码 / 异常类型，不回上游响应体（与 ``model_switch.provider_probe_detail``
同一口径）。3xx 不跟随——避免把 key 带到别的主机。
"""

import json

import httpx
import pytest

from agentcore.llm.model_list import (
    ModelListError,
    fetch_model_ids,
    sanitize_model_ids,
)
from agentcore.llm.providers import Provider


def _p(protocol="openai", base="http://api", model="m", key="sk-x"):
    return Provider("p", "P", protocol, base, model, key)


class TestSanitize:
    def test_whitelist_drops_unsafe_ids(self):
        raw = [
            "gpt-4o-mini",
            " llama3.1:8b ",  # 首尾空白剥掉后合规
            "anthropic/claude-3.5-sonnet",
            "ft:gpt-4o-mini:org::abc123",
            "<script>alert(1)</script>",
            "a b",
            "../../etc/passwd",
            "",
            "模型",
            "-leading-dash",
        ]
        assert sanitize_model_ids(raw) == [
            "gpt-4o-mini",
            "llama3.1:8b",
            "anthropic/claude-3.5-sonnet",
            "ft:gpt-4o-mini:org::abc123",
        ]

    def test_dedupe_and_cap(self):
        raw = ["a", "a", "b"] + [f"m{i}" for i in range(600)]
        out = sanitize_model_ids(raw)
        assert out[:3] == ["a", "b", "m0"]
        assert len(out) == 500
        assert len(set(out)) == 500

    def test_length_limit(self):
        assert sanitize_model_ids(["x" * 128]) == ["x" * 128]
        assert sanitize_model_ids(["x" * 129]) == []

    def test_empty_input(self):
        assert sanitize_model_ids([]) == []
        assert sanitize_model_ids(None) == []


class TestFetch:
    @pytest.mark.asyncio
    async def test_openai_success_filters_and_sends_auth(self):
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["method"] = request.method
            seen["url"] = str(request.url)
            seen["auth"] = request.headers.get("authorization")
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "gpt-4o-mini"},
                        {"id": "<b>x</b>"},
                        {"id": "gpt-4o-mini"},
                        {"id": "gpt-4o"},
                    ]
                },
            )

        models = await fetch_model_ids(_p(), transport=httpx.MockTransport(handler))
        # 非法 ID 丢弃、重复去重；上游的其它字段一律不回
        assert models == ["gpt-4o-mini", "gpt-4o"]
        assert seen == {
            "method": "GET",
            "url": "http://api/models",
            "auth": "Bearer sk-x",
        }

    @pytest.mark.asyncio
    async def test_non_200_not_followed_and_body_not_echoed(self):
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            return httpx.Response(
                302,
                headers={"location": "http://evil.example/models"},
                text="SECRET-BODY",
            )

        with pytest.raises(ModelListError) as ei:
            await fetch_model_ids(_p(), transport=httpx.MockTransport(handler))
        assert "HTTP 302" in str(ei.value)
        assert "SECRET-BODY" not in str(ei.value)
        assert calls == ["http://api/models"]

    @pytest.mark.asyncio
    async def test_oversized_response(self):
        body = json.dumps({"data": [{"id": "a", "pad": "x" * (2 * 1024 * 1024)}]})

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=body.encode())

        with pytest.raises(ModelListError, match="响应过大"):
            await fetch_model_ids(_p(), transport=httpx.MockTransport(handler))

    @pytest.mark.asyncio
    async def test_not_json(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text="<html>oops</html>")

        with pytest.raises(ModelListError, match="响应不是 JSON"):
            await fetch_model_ids(_p(), transport=httpx.MockTransport(handler))

    @pytest.mark.asyncio
    async def test_shape_mismatch(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"models": []})

        with pytest.raises(ModelListError, match="响应格式不符合 openai 协议"):
            await fetch_model_ids(_p(), transport=httpx.MockTransport(handler))

    @pytest.mark.asyncio
    async def test_unsupported_protocol(self):
        def handler(request: httpx.Request) -> httpx.Response:  # 不应被调用
            raise AssertionError("unsupported protocol must not hit network")

        with pytest.raises(ModelListError, match="不支持的协议"):
            await fetch_model_ids(
                _p(protocol="grpc"), transport=httpx.MockTransport(handler)
            )

    @pytest.mark.asyncio
    async def test_transport_error_hides_detail(self):
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("boom-detail", request=request)

        with pytest.raises(ModelListError) as ei:
            await fetch_model_ids(_p(), transport=httpx.MockTransport(handler))
        assert "ConnectError" in str(ei.value)
        assert "boom-detail" not in str(ei.value)

    @pytest.mark.asyncio
    async def test_gemini_endpoint(self):
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            seen["key"] = request.headers.get("x-goog-api-key")
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": "models/gemini-2.0-flash"},
                        {
                            "name": "models/text-embedding-004",
                            "supportedGenerationMethods": ["embedContent"],
                        },
                    ]
                },
            )

        models = await fetch_model_ids(
            _p("gemini", base="https://host", model="m"),
            transport=httpx.MockTransport(handler),
        )
        assert models == ["gemini-2.0-flash"]
        assert seen == {
            "url": "https://host/v1beta/models?pageSize=200",
            "key": "sk-x",
        }

    @pytest.mark.asyncio
    async def test_ollama_endpoint_without_key(self):
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            seen["auth"] = request.headers.get("authorization")
            return httpx.Response(200, json={"models": [{"name": "qwen2.5:7b"}]})

        models = await fetch_model_ids(
            _p("ollama", base="http://127.0.0.1:11434", model="m", key=""),
            transport=httpx.MockTransport(handler),
        )
        assert models == ["qwen2.5:7b"]
        assert seen == {"url": "http://127.0.0.1:11434/api/tags", "auth": None}
