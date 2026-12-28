"""协议适配：OpenAI Chat 原样；Anthropic Messages 的工具调用双向映射。"""

import json

import pytest

from agentcore.llm import protocols as proto
from agentcore.llm.providers import Provider


def _p(protocol="openai", base="http://api", model="m", max_tokens=None):
    return Provider(
        "p",
        "P",
        protocol,
        base,
        model,
        "sk-x",
        temperature=0.2,
        max_tokens=max_tokens,
    )


class TestResolveMaxTokens:
    def test_priority_and_source(self):
        p = _p(max_tokens=300)
        assert proto.resolve_max_tokens(p, 128, 2048) == (128, "call")
        assert proto.resolve_max_tokens(p, None, 2048) == (300, "provider")
        assert proto.resolve_max_tokens(_p(), None, 2048) == (2048, "env")
        assert proto.resolve_max_tokens(_p(), None, None, protocol_default=8192) == (
            8192,
            "protocol_default",
        )
        assert proto.resolve_max_tokens(_p(), None, None) == (None, "model_default")


class TestOpenAI:
    def test_build(self):
        url, headers, body = proto.get_protocol("openai").build(
            _p(),
            [{"role": "user", "content": "hi"}],
            [{"type": "function", "function": {"name": "f"}}],
            128,
            default_temperature=0.7,
            default_max_tokens=1024,
        )
        assert url == "http://api/chat/completions"
        assert headers["Authorization"] == "Bearer sk-x"
        assert body["max_tokens"] == 128 and body["temperature"] == 0.2
        assert body["tools"] and body["tool_choice"] == "auto"

    def test_build_omits_max_tokens_when_unset(self):
        _u, _h, body = proto.get_protocol("openai").build(
            _p(),
            [{"role": "user", "content": "hi"}],
            None,
            None,
            default_temperature=0.7,
            default_max_tokens=None,
        )
        assert "max_tokens" not in body

    def test_build_provider_max_tokens_beats_env_default(self):
        _u, _h, body = proto.get_protocol("openai").build(
            _p(max_tokens=300),
            [{"role": "user", "content": "hi"}],
            None,
            None,
            default_temperature=0.7,
            default_max_tokens=2048,
        )
        assert body["max_tokens"] == 300

    def test_parse_is_identity(self):
        data = {"choices": [{"message": {"content": "ok"}}]}
        assert proto.get_protocol("openai").parse(data) is data


class TestOpenCodeGoHeaders:
    """OpenCode Go 路由要求 ``x-opencode-session`` 与可识别的 User-Agent。

    上游缺 session 时推理请求会返回 400 MissingSessionID（模型列表 GET 不需要
    该头，所以「能获取模型 ID 但测试连接 400」）。只在 opencode.ai 主机上附加，
    不能影响其它 provider。
    """

    BASE = "https://opencode.ai/inference/go/openai/v1"

    def _build(self, base=BASE, *, session_id=None):
        return proto.get_protocol("openai").build(
            _p(base=base),
            [{"role": "user", "content": "hi"}],
            None,
            16,
            default_temperature=0,
            default_max_tokens=16,
            session_id=session_id,
        )

    def test_adds_session_and_identifying_user_agent(self):
        from agentcore import build_info

        _u, headers, _b = self._build(session_id="qq:group:123")
        assert headers["Authorization"] == "Bearer sk-x"
        assert headers["x-opencode-session"].startswith("yunbot-")
        assert "qq:group:123" not in headers["x-opencode-session"]
        assert headers["User-Agent"] == f"YunBot/{build_info.version()}"

    def test_session_stable_per_conversation_and_distinct_across(self):
        _u, h1, _b = self._build(session_id="s1")
        _u, h2, _b = self._build(session_id="s1")
        _u, h3, _b = self._build(session_id="s2")
        assert h1["x-opencode-session"] == h2["x-opencode-session"]
        assert h1["x-opencode-session"] != h3["x-opencode-session"]

    def test_subdomain_is_also_opencode(self):
        _u, headers, _b = self._build(
            base="https://go.opencode.ai/inference/go/openai/v1", session_id="s1"
        )
        assert "x-opencode-session" in headers

    @pytest.mark.parametrize(
        "base",
        [
            "http://api",
            "https://opencode.ai.evil.example/v1",
            "https://notopencode.ai/v1",
        ],
    )
    def test_other_hosts_untouched(self, base):
        _u, headers, _b = self._build(base=base, session_id="s1")
        assert set(headers) == {"Authorization", "Content-Type"}

    def test_probe_body_uses_temporary_session(self):
        p = _p(base=self.BASE)
        _u, h1, _b = proto.get_protocol("openai").probe_body(p, default_max_tokens=16)
        _u, h2, _b = proto.get_protocol("openai").probe_body(p, default_max_tokens=16)
        assert h1["x-opencode-session"].startswith("yunbot-")
        assert h2["x-opencode-session"].startswith("yunbot-")
        assert h1["x-opencode-session"] != h2["x-opencode-session"]
        assert "User-Agent" in h1

    def test_models_request_unchanged(self):
        p = _p(base=self.BASE)
        _url, headers = proto.get_protocol("openai").models_request(p)
        assert "x-opencode-session" not in headers
        assert "User-Agent" not in headers


class TestAnthropicBuild:
    def test_url_and_headers(self):
        url, headers, body = proto.get_protocol("anthropic").build(
            _p("anthropic", "https://api.anthropic.com"),
            [{"role": "user", "content": "hi"}],
            None,
            64,
            default_temperature=0.7,
            default_max_tokens=1024,
        )
        assert url == "https://api.anthropic.com/v1/messages"
        assert headers["x-api-key"] == "sk-x"
        assert headers["anthropic-version"] == proto.ANTHROPIC_VERSION
        assert "Authorization" not in headers
        assert body["max_tokens"] == 64

    def test_default_max_tokens_when_unset_is_not_1024(self):
        _u, _h, body = proto.get_protocol("anthropic").build(
            _p("anthropic"),
            [{"role": "user", "content": "hi"}],
            None,
            None,
            default_temperature=0.7,
            default_max_tokens=None,
        )
        assert proto.ANTHROPIC_DEFAULT_MAX_TOKENS == 8192
        assert body["max_tokens"] == 8192

    def test_v1_base_does_not_double(self):
        url, _h, _b = proto.get_protocol("anthropic").build(
            _p("anthropic", "https://h/v1"),
            [{"role": "user", "content": "x"}],
            None,
            16,
            default_temperature=0,
            default_max_tokens=16,
        )
        assert url == "https://h/v1/messages"

    def test_system_hoisted(self):
        _u, _h, body = proto.get_protocol("anthropic").build(
            _p("anthropic"),
            [
                {"role": "system", "content": "你是助手"},
                {"role": "user", "content": "hi"},
            ],
            None,
            64,
            default_temperature=0,
            default_max_tokens=64,
        )
        assert body["system"] == "你是助手"
        assert all(m["role"] != "system" for m in body["messages"])

    def test_tool_roundtrip_blocks(self):
        """assistant tool_calls → tool_use；role=tool → tool_result 合并进一条 user。"""
        messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "查天气"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "weather",
                            "arguments": json.dumps({"city": "北京"}),
                        },
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "晴 25℃"},
            {"role": "tool", "tool_call_id": "call_2", "content": "多云"},
        ]
        _u, _h, body = proto.get_protocol("anthropic").build(
            _p("anthropic"),
            messages,
            None,
            64,
            default_temperature=0,
            default_max_tokens=64,
        )
        msgs = body["messages"]
        assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
        use = msgs[1]["content"][0]
        assert use["type"] == "tool_use" and use["id"] == "call_1"
        assert use["input"] == {"city": "北京"}
        # 两条连续 tool 结果合并进同一条 user
        results = msgs[2]["content"]
        assert [r["type"] for r in results] == ["tool_result", "tool_result"]
        assert results[0]["tool_use_id"] == "call_1"

    def test_tools_schema_mapping(self):
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "f",
                    "description": "d",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ]
        _u, _h, body = proto.get_protocol("anthropic").build(
            _p("anthropic"),
            [{"role": "user", "content": "x"}],
            tools,
            64,
            default_temperature=0,
            default_max_tokens=64,
        )
        assert body["tools"][0] == {
            "name": "f",
            "description": "d",
            "input_schema": {"type": "object", "properties": {}},
        }


class TestAnthropicParse:
    def test_text_and_usage(self):
        out = proto.get_protocol("anthropic").parse(
            {
                "content": [{"type": "text", "text": "你好"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 10, "output_tokens": 4},
            }
        )
        msg = out["choices"][0]["message"]
        assert msg["content"] == "你好"
        assert "tool_calls" not in msg
        assert out["choices"][0]["finish_reason"] == "stop"
        assert out["usage"] == {
            "prompt_tokens": 10,
            "completion_tokens": 4,
            "total_tokens": 14,
        }

    def test_tool_use_normalized_to_openai(self):
        out = proto.get_protocol("anthropic").parse(
            {
                "content": [
                    {"type": "text", "text": "我查一下"},
                    {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "weather",
                        "input": {"city": "北京"},
                    },
                ],
                "stop_reason": "tool_use",
                "usage": {"input_tokens": 1, "output_tokens": 2},
            }
        )
        msg = out["choices"][0]["message"]
        assert msg["content"] == "我查一下"
        tc = msg["tool_calls"][0]
        assert tc["id"] == "toolu_1"
        assert tc["function"]["name"] == "weather"
        assert json.loads(tc["function"]["arguments"]) == {"city": "北京"}
        assert out["choices"][0]["finish_reason"] == "tool_calls"

    def test_empty_content(self):
        out = proto.get_protocol("anthropic").parse(
            {"content": [], "stop_reason": "end_turn"}
        )
        assert out["choices"][0]["message"]["content"] == ""

    def test_unknown_protocol_raises(self):
        try:
            proto.get_protocol("grpc")
        except ValueError as e:
            assert "unsupported" in str(e)
        else:  # pragma: no cover
            raise AssertionError("应当拒绝未知协议")


class TestAnthropicMultimodal:
    """H1：数组 content 里的 image_url 必须映射成 image block，不能 str() 化。"""

    def _build(self, content):
        return proto.get_protocol("anthropic").build(
            _p("anthropic"),
            [{"role": "user", "content": content}],
            None,
            64,
            default_temperature=0,
            default_max_tokens=64,
        )[2]["messages"][0]["content"]

    def test_data_uri_and_https_images(self):
        blocks = self._build(
            [
                {"type": "text", "text": "看图"},
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/png;base64,QUJD"},
                },
                {
                    "type": "image_url",
                    "image_url": {"url": "https://gchat.qpic.cn/a.jpg"},
                },
            ]
        )
        assert [b["type"] for b in blocks] == ["text", "image", "image"]
        assert blocks[1]["source"] == {
            "type": "base64",
            "media_type": "image/png",
            "data": "QUJD",
        }
        assert blocks[2]["source"] == {
            "type": "url",
            "url": "https://gchat.qpic.cn/a.jpg",
        }
        # 关键：base64 不能出现在任何 text block 里（否则按文本计费）
        assert all("QUJD" not in b.get("text", "") for b in blocks)

    def test_unsupported_image_url_dropped(self):
        blocks = self._build(
            [
                {"type": "text", "text": "x"},
                {"type": "image_url", "image_url": {"url": "file:///etc/passwd"}},
            ]
        )
        assert [b["type"] for b in blocks] == ["text"]


class TestPromptCache:
    """LLM_PROMPT_CACHE：默认关；打开才给请求体加缓存字段。

    计费语义开关，默认关——打开后若端点不认 cache_control / prompt_cache_key
    会直接 400，所以未打开时一个字节都不能多带。
    """

    @pytest.fixture(autouse=True)
    def _reset(self):
        from agentcore import boolenv

        boolenv._warned.clear()
        yield
        boolenv._warned.clear()

    def test_default_off_openai(self, monkeypatch):
        monkeypatch.delenv("LLM_PROMPT_CACHE", raising=False)
        _u, _h, body = proto.get_protocol("openai").build(
            _p(),
            [{"role": "user", "content": "hi"}],
            None,
            16,
            default_temperature=0,
            default_max_tokens=16,
        )
        assert "prompt_cache_key" not in body

    def test_default_off_anthropic_system_is_str(self, monkeypatch):
        monkeypatch.delenv("LLM_PROMPT_CACHE", raising=False)
        _u, _h, body = proto.get_protocol("anthropic").build(
            _p("anthropic"),
            [{"role": "system", "content": "S"}, {"role": "user", "content": "hi"}],
            None,
            16,
            default_temperature=0,
            default_max_tokens=16,
        )
        assert body["system"] == "S"

    def test_enabled_openai_adds_key(self, monkeypatch):
        monkeypatch.setenv("LLM_PROMPT_CACHE", "1")
        _u, _h, body = proto.get_protocol("openai").build(
            _p(),
            [{"role": "user", "content": "hi"}],
            None,
            16,
            default_temperature=0,
            default_max_tokens=16,
        )
        assert body["prompt_cache_key"] == proto.PROMPT_CACHE_KEY

    def test_enabled_anthropic_system_is_cached_block(self, monkeypatch):
        monkeypatch.setenv("LLM_PROMPT_CACHE", "yes")
        _u, _h, body = proto.get_protocol("anthropic").build(
            _p("anthropic"),
            [{"role": "system", "content": "S"}, {"role": "user", "content": "hi"}],
            None,
            16,
            default_temperature=0,
            default_max_tokens=16,
        )
        assert body["system"] == [
            {
                "type": "text",
                "text": "S",
                "cache_control": {"type": "ephemeral"},
            }
        ]

    def test_enabled_without_system_stays_absent(self, monkeypatch):
        """没有 system 段时不能造一个空 block 出去（Anthropic 会 400）。"""
        monkeypatch.setenv("LLM_PROMPT_CACHE", "1")
        _u, _h, body = proto.get_protocol("anthropic").build(
            _p("anthropic"),
            [{"role": "user", "content": "hi"}],
            None,
            16,
            default_temperature=0,
            default_max_tokens=16,
        )
        assert "system" not in body

    def test_unknown_value_warns_and_stays_off(self, monkeypatch, caplog):
        monkeypatch.setenv("LLM_PROMPT_CACHE", "banana")
        with caplog.at_level("WARNING"):
            _u, _h, body = proto.get_protocol("openai").build(
                _p(),
                [{"role": "user", "content": "hi"}],
                None,
                16,
                default_temperature=0,
                default_max_tokens=16,
            )
        assert "prompt_cache_key" not in body
        assert "LLM_PROMPT_CACHE" in caplog.text
        assert "不是布尔值" in caplog.text

    def test_apply_prompt_cache_does_not_override(self, monkeypatch):
        monkeypatch.setenv("LLM_PROMPT_CACHE", "1")
        body = {"prompt_cache_key": "caller-chosen"}
        proto.apply_prompt_cache(body)
        assert body["prompt_cache_key"] == "caller-chosen"
        body2 = {}
        proto.apply_prompt_cache(body2)
        assert body2["prompt_cache_key"] == proto.PROMPT_CACHE_KEY


class TestOpenAIStripsPrivateKeys:
    """协议私有键（``_`` 前缀）不能发给严格网关：OpenAI 原样透传 messages。"""

    def test_private_keys_stripped_without_touching_history(self):
        messages = [
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_0",
                        "type": "function",
                        "_thought_signature": "sig",
                        "function": {"name": "f", "arguments": "{}", "_private": 1},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_0", "content": "ok"},
        ]
        _u, _h, body = proto.get_protocol("openai").build(
            _p(),
            messages,
            None,
            16,
            default_temperature=0,
            default_max_tokens=16,
        )
        call = body["messages"][1]["tool_calls"][0]
        assert "_thought_signature" not in call
        assert "_private" not in call["function"]
        assert call["function"]["name"] == "f"
        # 引擎历史要靠私有键重放：剥的只能是出站副本
        assert messages[1]["tool_calls"][0]["_thought_signature"] == "sig"
        assert messages[1]["tool_calls"][0]["function"]["_private"] == 1

    def test_messages_untouched_when_no_private_keys(self):
        messages = [{"role": "user", "content": "hi"}]
        _u, _h, body = proto.get_protocol("openai").build(
            _p(),
            messages,
            None,
            16,
            default_temperature=0,
            default_max_tokens=16,
        )
        assert body["messages"] is messages


class TestGeminiBuild:
    def _build(
        self,
        messages,
        tools=None,
        provider=None,
        max_tokens=128,
        default_max_tokens=1024,
    ):
        return proto.get_protocol("gemini").build(
            provider
            or _p(
                "gemini",
                base="https://generativelanguage.googleapis.com/v1beta",
                model="gemini-2.0-flash",
            ),
            messages,
            tools,
            max_tokens,
            default_temperature=0.7,
            default_max_tokens=default_max_tokens,
        )

    def test_url_headers_and_generation_config(self):
        url, headers, body = self._build([{"role": "user", "content": "hi"}])
        assert url == (
            "https://generativelanguage.googleapis.com/v1beta"
            "/models/gemini-2.0-flash:generateContent"
        )
        assert headers["x-goog-api-key"] == "sk-x"
        assert body["contents"] == [{"role": "user", "parts": [{"text": "hi"}]}]
        assert body["generationConfig"] == {"temperature": 0.2, "maxOutputTokens": 128}
        assert "systemInstruction" not in body
        assert "tools" not in body and "toolConfig" not in body

    def test_base_without_version_gets_v1beta(self):
        url, _h, _b = self._build(
            [{"role": "user", "content": "hi"}],
            provider=_p("gemini", base="https://host", model="m"),
        )
        assert url == "https://host/v1beta/models/m:generateContent"

    def test_model_prefix_stripped(self):
        url, _h, _b = self._build(
            [{"role": "user", "content": "hi"}],
            provider=_p("gemini", base="https://host/v1beta", model="models/gemini-x"),
        )
        assert url == "https://host/v1beta/models/gemini-x:generateContent"

    def test_system_goes_to_system_instruction(self):
        _u, _h, body = self._build(
            [{"role": "system", "content": "S"}, {"role": "user", "content": "hi"}]
        )
        assert body["systemInstruction"] == {"parts": [{"text": "S"}]}
        assert body["contents"] == [{"role": "user", "parts": [{"text": "hi"}]}]

    def test_max_output_tokens_omitted_when_unset(self):
        _u, _h, body = self._build(
            [{"role": "user", "content": "hi"}],
            max_tokens=None,
            default_max_tokens=None,
        )
        assert body["generationConfig"] == {"temperature": 0.2}

    def test_tool_roundtrip_and_schema_whitelist(self):
        messages = [
            {"role": "system", "content": "S"},
            {"role": "user", "content": "查天气"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "_thought_signature": "sig",
                        "function": {
                            "name": "get_weather",
                            "arguments": '{"city": "上海"}',
                        },
                    },
                    {
                        "id": "call_2",
                        "type": "function",
                        "function": {"name": "get_time", "arguments": "{}"},
                    },
                ],
            },
            {"role": "tool", "tool_call_id": "call_2", "content": "12:00"},
            {"role": "tool", "tool_call_id": "call_1", "content": '{"temp": 20}'},
        ]
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "description": "d",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "city": {
                                "type": ["string", "null"],
                                "description": "c",
                            }
                        },
                        "required": ["city"],
                        "additionalProperties": False,
                    },
                },
            }
        ]
        _u, _h, body = self._build(messages, tools)
        assert body["contents"] == [
            {"role": "user", "parts": [{"text": "查天气"}]},
            {
                "role": "model",
                "parts": [
                    {
                        "functionCall": {
                            "name": "get_weather",
                            "args": {"city": "上海"},
                        },
                        "thoughtSignature": "sig",
                    },
                    {"functionCall": {"name": "get_time", "args": {}}},
                ],
            },
            {
                "role": "user",
                "parts": [
                    {
                        "functionResponse": {
                            "name": "get_time",
                            "response": {"result": "12:00"},
                        }
                    },
                    {
                        "functionResponse": {
                            "name": "get_weather",
                            "response": {"temp": 20},
                        }
                    },
                ],
            },
        ]
        # 工具入参按 Gemini Schema 白名单重写：additionalProperties 会被 400
        assert body["tools"] == [
            {
                "functionDeclarations": [
                    {
                        "name": "get_weather",
                        "description": "d",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "city": {
                                    "type": "string",
                                    "nullable": True,
                                    "description": "c",
                                }
                            },
                            "required": ["city"],
                        },
                    }
                ]
            }
        ]
        assert body["toolConfig"] == {"functionCallingConfig": {"mode": "AUTO"}}

    def test_unknown_tool_call_id_falls_back_to_block_order(self):
        messages = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_x",
                        "type": "function",
                        "function": {"name": "f", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "other", "content": "ok"},
        ]
        _u, _h, body = self._build(messages)
        assert body["contents"][-1]["parts"][0]["functionResponse"]["name"] == "f"

    def test_function_response_wraps_plain_text_and_array(self):
        for content, expected in (
            ("ok", {"result": "ok"}),
            ("[1, 2]", {"result": [1, 2]}),
            ('{"a": 1}', {"a": 1}),
        ):
            messages = [
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call_0",
                            "type": "function",
                            "function": {"name": "f", "arguments": "{}"},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "call_0", "content": content},
            ]
            _u, _h, body = self._build(messages)
            assert (
                body["contents"][-1]["parts"][0]["functionResponse"]["response"]
                == expected
            )

    def test_consecutive_same_role_merged(self):
        _u, _h, body = self._build(
            [
                {"role": "user", "content": "a"},
                {"role": "user", "content": "b"},
            ]
        )
        assert body["contents"] == [
            {"role": "user", "parts": [{"text": "a"}, {"text": "b"}]}
        ]

    def test_image_data_url_becomes_inline_data_http_dropped(self):
        _u, _h, body = self._build(
            [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "看图"},
                        {
                            "type": "image_url",
                            "image_url": {"url": "data:image/png;base64,QUJD"},
                        },
                        {
                            "type": "image_url",
                            "image_url": {"url": "https://x/y.png"},
                        },
                    ],
                }
            ]
        )
        assert body["contents"][0]["parts"] == [
            {"text": "看图"},
            {"inlineData": {"mimeType": "image/png", "data": "QUJD"}},
        ]


class TestGeminiParse:
    def _parse(self, data):
        return proto.get_protocol("gemini").parse(data)

    def test_text_and_usage(self):
        out = self._parse(
            {
                "candidates": [
                    {
                        "content": {"parts": [{"text": "你"}, {"text": "好"}]},
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 3,
                    "candidatesTokenCount": 5,
                    "totalTokenCount": 8,
                    "cachedContentTokenCount": 2,
                },
            }
        )
        assert out["choices"][0]["message"] == {"role": "assistant", "content": "你好"}
        assert out["choices"][0]["finish_reason"] == "stop"
        assert out["usage"] == {
            "prompt_tokens": 3,
            "completion_tokens": 5,
            "total_tokens": 8,
            "cache_read_input_tokens": 2,
        }

    def test_function_call_skips_thought_parts(self):
        out = self._parse(
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"thought": True, "text": "内心戏"},
                                {
                                    "functionCall": {"name": "f", "args": {"a": 1}},
                                    "thoughtSignature": "sig",
                                },
                            ]
                        },
                        "finishReason": "STOP",
                    }
                ]
            }
        )
        message = out["choices"][0]["message"]
        assert message["content"] == ""
        assert message["tool_calls"] == [
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "f", "arguments": '{"a": 1}'},
                "_thought_signature": "sig",
            }
        ]
        assert out["choices"][0]["finish_reason"] == "tool_calls"

    @pytest.mark.parametrize(
        "reason,expected",
        [
            ("MAX_TOKENS", "length"),
            ("SAFETY", "content_filter"),
            ("RECITATION", "content_filter"),
            ("STOP", "stop"),
            ("", "stop"),
        ],
    )
    def test_finish_reason_mapping(self, reason, expected):
        out = self._parse(
            {
                "candidates": [
                    {"content": {"parts": [{"text": "x"}]}, "finishReason": reason}
                ]
            }
        )
        assert out["choices"][0]["finish_reason"] == expected

    def test_prompt_feedback_block_reason(self):
        out = self._parse({"promptFeedback": {"blockReason": "SAFETY"}})
        assert out["choices"][0]["finish_reason"] == "content_filter"
        assert out["choices"][0]["message"]["content"] == ""

    def test_thought_signature_survives_roundtrip(self):
        parsed = self._parse(
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "functionCall": {"name": "f", "args": {}},
                                    "thoughtSignature": "sig",
                                }
                            ]
                        }
                    }
                ]
            }
        )
        call = parsed["choices"][0]["message"]["tool_calls"][0]
        messages = [
            {"role": "assistant", "content": "", "tool_calls": [call]},
            {"role": "tool", "tool_call_id": call["id"], "content": "ok"},
        ]
        _u, _h, body = proto.get_protocol("gemini").build(
            _p("gemini", base="https://host/v1beta", model="m"),
            messages,
            None,
            16,
            default_temperature=0,
            default_max_tokens=16,
        )
        assert body["contents"][0]["parts"][0]["thoughtSignature"] == "sig"


class TestOllamaBuild:
    def _build(
        self,
        messages,
        tools=None,
        provider=None,
        max_tokens=128,
        default_max_tokens=1024,
    ):
        return proto.get_protocol("ollama").build(
            provider or _p("ollama", base="http://127.0.0.1:11434", model="qwen2.5"),
            messages,
            tools,
            max_tokens,
            default_temperature=0.7,
            default_max_tokens=default_max_tokens,
        )

    def test_url_options_and_headers(self):
        url, headers, body = self._build([{"role": "user", "content": "hi"}])
        assert url == "http://127.0.0.1:11434/api/chat"
        assert headers["Authorization"] == "Bearer sk-x"
        assert body["model"] == "qwen2.5"
        assert body["stream"] is False
        assert body["options"] == {"temperature": 0.2, "num_predict": 128}
        assert body["messages"] == [{"role": "user", "content": "hi"}]
        assert "tools" not in body

    def test_no_key_no_auth_header(self):
        provider = Provider("p", "P", "ollama", "http://127.0.0.1:11434", "qwen2.5", "")
        _u, headers, _b = self._build(
            [{"role": "user", "content": "hi"}], provider=provider
        )
        assert "Authorization" not in headers

    def test_num_predict_omitted_when_unset(self):
        _u, _h, body = self._build(
            [{"role": "user", "content": "hi"}],
            max_tokens=None,
            default_max_tokens=None,
        )
        assert body["options"] == {"temperature": 0.2}

    def test_tool_arguments_are_objects(self):
        messages = [
            {"role": "user", "content": "查天气"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_0",
                        "type": "function",
                        "function": {"name": "f", "arguments": '{"city": "x"}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_0", "content": "ok"},
        ]
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "f",
                    "description": "d",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ]
        _u, _h, body = self._build(messages, tools)
        assert body["messages"][1]["tool_calls"] == [
            {"function": {"name": "f", "arguments": {"city": "x"}}}
        ]
        # tool 结果按 role=tool 原样带 id（Ollama 不认 tool_call_id，多带无害）
        assert body["messages"][2]["role"] == "tool"
        assert body["tools"] == [
            {
                "type": "function",
                "function": {
                    "name": "f",
                    "description": "d",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ]

    def test_images_from_data_url_http_dropped(self):
        _u, _h, body = self._build(
            [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "看图"},
                        {
                            "type": "image_url",
                            "image_url": {"url": "data:image/png;base64,QUJD"},
                        },
                        {
                            "type": "image_url",
                            "image_url": {"url": "https://x/y.png"},
                        },
                    ],
                }
            ]
        )
        assert body["messages"][0]["content"] == "看图"
        assert body["messages"][0]["images"] == ["QUJD"]


class TestOllamaParse:
    def _parse(self, data):
        return proto.get_protocol("ollama").parse(data)

    def test_text_and_usage(self):
        out = self._parse(
            {
                "message": {"role": "assistant", "content": "hi"},
                "done_reason": "stop",
                "prompt_eval_count": 4,
                "eval_count": 6,
            }
        )
        assert out["choices"][0]["message"] == {"role": "assistant", "content": "hi"}
        assert out["choices"][0]["finish_reason"] == "stop"
        assert out["usage"] == {
            "prompt_tokens": 4,
            "completion_tokens": 6,
            "total_tokens": 10,
        }

    def test_tool_calls_arguments_become_json_string(self):
        out = self._parse(
            {
                "message": {
                    "content": "",
                    "tool_calls": [{"function": {"name": "f", "arguments": {"a": 1}}}],
                },
                "done_reason": "stop",
            }
        )
        message = out["choices"][0]["message"]
        assert message["tool_calls"] == [
            {
                "id": "call_0",
                "type": "function",
                "function": {"name": "f", "arguments": '{"a": 1}'},
            }
        ]
        assert out["choices"][0]["finish_reason"] == "tool_calls"

    def test_length_finish_reason(self):
        out = self._parse({"message": {"content": "半句"}, "done_reason": "length"})
        assert out["choices"][0]["finish_reason"] == "length"


class TestModelListRequests:
    """各协议的模型列表 GET（url + 鉴权头）与 ID 提取。"""

    def test_openai(self):
        p = _p()
        url, headers = proto.get_protocol("openai").models_request(p)
        assert url == "http://api/models"
        assert headers["Authorization"] == "Bearer sk-x"
        assert proto.get_protocol("openai").parse_models(
            {"data": [{"id": "a"}, {"id": "b"}, {}, {"id": ""}]}
        ) == ["a", "b"]
        with pytest.raises(ValueError):
            proto.get_protocol("openai").parse_models({"models": []})

    def test_anthropic(self):
        url, headers = proto.get_protocol("anthropic").models_request(_p("anthropic"))
        assert url == "http://api/v1/models"
        assert headers["x-api-key"] == "sk-x"
        assert headers["anthropic-version"] == proto.ANTHROPIC_VERSION
        url2, _h2 = proto.get_protocol("anthropic").models_request(
            _p("anthropic", base="http://api/v1")
        )
        assert url2 == "http://api/v1/models"
        assert proto.get_protocol("anthropic").parse_models(
            {"data": [{"id": "claude-x"}]}
        ) == ["claude-x"]

    def test_gemini(self):
        url, headers = proto.get_protocol("gemini").models_request(
            _p("gemini", base="https://host", model="m")
        )
        assert url == "https://host/v1beta/models?pageSize=200"
        assert headers["x-goog-api-key"] == "sk-x"
        assert proto.get_protocol("gemini").parse_models(
            {
                "models": [
                    {
                        "name": "models/gemini-2.0-flash",
                        "supportedGenerationMethods": ["generateContent"],
                    },
                    {
                        "name": "models/text-embedding-004",
                        "supportedGenerationMethods": ["embedContent"],
                    },
                    {"name": "models/legacy"},
                ]
            }
        ) == ["gemini-2.0-flash", "legacy"]
        with pytest.raises(ValueError):
            proto.get_protocol("gemini").parse_models({"data": []})

    def test_ollama(self):
        url, headers = proto.get_protocol("ollama").models_request(
            _p("ollama", base="http://127.0.0.1:11434", model="m")
        )
        assert url == "http://127.0.0.1:11434/api/tags"
        assert headers["Authorization"] == "Bearer sk-x"
        no_key = Provider("p", "P", "ollama", "http://h:11434", "m", "")
        _u2, headers2 = proto.get_protocol("ollama").models_request(no_key)
        assert headers2 == {}
        assert proto.get_protocol("ollama").parse_models(
            {"models": [{"name": "qwen2.5:7b"}, {"name": ""}]}
        ) == ["qwen2.5:7b"]
        with pytest.raises(ValueError):
            proto.get_protocol("ollama").parse_models({"data": []})


class TestRegistry:
    def test_every_registered_protocol_resolves(self):
        assert set(proto.PROTOCOLS) == {"openai", "anthropic", "gemini", "ollama"}
        for name, label in proto.PROTOCOLS.items():
            assert proto.get_protocol(name).name == name
            assert label.strip()

    def test_unknown_protocol_still_raises(self):
        with pytest.raises(ValueError, match="unsupported"):
            proto.get_protocol("grpc")
