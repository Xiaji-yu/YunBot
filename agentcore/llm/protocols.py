"""LLM 协议适配：请求构造 + 响应归一化 + 模型列表（OpenAI / Anthropic / Gemini / Ollama）。

引擎只认识 **OpenAI Chat** 形状（``choices[0].message.content`` +
``tool_calls[].function.{name,arguments}``，``role=tool`` 回填）。所以协议层
只做三件事：

1. ``build()``：把 OpenAI 形状的对话转成目标协议的 HTTP 请求；
2. ``parse()``：把目标协议的响应归一化回 OpenAI 形状；
3. ``models_request()`` / ``parse_models()``：模型列表的 GET 请求与 ID 提取
   （web「添加模型」自动获取模型 ID 用，响应体过滤在 ``agentcore.llm.model_list``）。

这样上层（工具循环、usage、预算、降级链）完全不需要知道底下是哪家。
Anthropic 的工具调用语义差异最大：tool_use / tool_result 是 content block，
且连续 tool_result 必须合并进同一条 user 消息——这两条在 ``_anthropic_messages``
里集中处理，单测覆盖。

协议名 → 展示名的有序注册表在文件末尾的 ``PROTOCOLS``：provider 校验与 web
协议下拉共用这一份，新增协议只改「实现类 + 注册表」两处。
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from typing import Any
from urllib.parse import urlsplit

from agentcore import build_info
from agentcore.boolenv import env_bool

logger = logging.getLogger(__name__)

ANTHROPIC_VERSION = "2023-06-01"
# Anthropic Messages API 的 ``max_tokens`` 是必填字段。调用方/ provider / env
# 都没给时用这个保底值——绝不能退回旧版 1024：推理模型仅思维链就会把它耗尽，
# 导致空正文（issue #137）。
ANTHROPIC_DEFAULT_MAX_TOKENS = 8192

# prompt cache：静态前缀命中后按折扣计价（Anthropic 读 0.1×，OpenAI 自动按前缀）。
# 默认关——这是**计费语义**开关而非纯优化：部分自建/网关端点会拒绝未知字段
# （prompt_cache_key / cache_control），打开前需按实际线路验证过再开。
PROMPT_CACHE_KEY = "agent-system"
CACHE_CONTROL_TYPE = "ephemeral"

# OpenCode Go 的路由要求请求头 ``x-opencode-session``，缺失时推理接口返回
# 400 MissingSessionID（模型列表 GET 不需要该头）。User-Agent 要能标识客户端，
# 不能用通用 HTTP 库默认名。
OPENCODE_HOST = "opencode.ai"


def _is_opencode_host(base_url: str) -> bool:
    try:
        host = (urlsplit(str(base_url or "")).hostname or "").lower()
    except ValueError:
        return False
    return host == OPENCODE_HOST or host.endswith(f".{OPENCODE_HOST}")


def opencode_headers(base_url: str, session_id: str | None = None) -> dict[str, str]:
    """OpenCode Go 端点需要的额外请求头；其它 host 返回空 dict。

    ``session_id`` 是 YunBot 的会话标识（可能含 QQ/群号），先哈希再发给上游，
    避免把内部标识直接带出去；同一会话得到稳定值，未提供时生成临时值
    （探测请求用）。
    """
    if not _is_opencode_host(base_url):
        return {}
    if session_id:
        digest = hashlib.sha256(str(session_id).encode("utf-8")).hexdigest()[:32]
        session = f"yunbot-{digest}"
    else:
        session = f"yunbot-{uuid.uuid4().hex}"
    version = build_info.version() or "unknown"
    return {
        "x-opencode-session": session,
        "User-Agent": f"YunBot/{version}",
    }


def prompt_cache_enabled() -> bool:
    """``LLM_PROMPT_CACHE`` 是否打开（默认关；认不出的值告警一次后按关处理）。"""
    return env_bool("LLM_PROMPT_CACHE", False)


def apply_prompt_cache(body: dict) -> None:
    """给 OpenAI 风格请求体加 ``prompt_cache_key``（开关打开才加）。

    OpenAI 系自动按最长公共前缀缓存，该键只影响「路由到同一台缓存机」，
    不改变命中判定；用固定值是因为前缀稳定性由 ``_build_system_prompt``
    的「静态在前、动态在后」保证，与具体会话无关。
    """
    if prompt_cache_enabled():
        body.setdefault("prompt_cache_key", PROMPT_CACHE_KEY)


def resolve_max_tokens(
    provider,
    max_tokens: int | None,
    default_max_tokens: int | None,
    *,
    protocol_default: int | None = None,
) -> tuple[int | None, str]:
    """按优先级解析本次请求的 ``max_tokens``：返回 ``(值, 来源)``。

    优先级：单次调用显式值 > provider.max_tokens > env 全局值 >
    协议默认值 > 省略（由上游模型自行决定）。显式值传 0/None 视为未指定。
    """
    if max_tokens:
        return int(max_tokens), "call"
    if provider.max_tokens:
        return int(provider.max_tokens), "provider"
    if default_max_tokens:
        return int(default_max_tokens), "env"
    if protocol_default:
        return int(protocol_default), "protocol_default"
    return None, "model_default"


class Protocol:
    name = ""
    # 协议自身是否要求必填 max_tokens 的保底值（None = 可不传）
    protocol_default_max_tokens: int | None = None

    def build(
        self,
        provider,
        messages: list[dict],
        tools: list[dict] | None,
        max_tokens: int | None,
        *,
        default_temperature: float,
        default_max_tokens: int | None,
        session_id: str | None = None,
    ) -> tuple[str, dict, dict]:
        raise NotImplementedError

    def parse(self, data: dict) -> dict:
        raise NotImplementedError

    def validate_response(self, data: object) -> dict:
        """校验 HTTP 200 的响应体确实是成功响应（OCR/网关会用 200 返回 error）。"""
        if not isinstance(data, dict):
            raise ValueError("LLM 响应不是 JSON 对象")
        err = data.get("error")
        if err:
            if isinstance(err, dict):
                detail = err.get("message") or err.get("type") or str(err)
            else:
                detail = str(err)
            raise ValueError(f"LLM 返回错误: {str(detail)[:200]}")
        return data

    def models_request(self, provider) -> tuple[str, dict[str, str]]:
        """模型列表的 GET 请求：返回 ``(url, headers)``。

        默认按 OpenAI 兼容的 ``GET {base}/models``；各协议按自己的列表端点与
        鉴权头覆盖。只读 GET、不带 body——web「添加模型」用它自动获取模型 ID。
        """
        base = provider.base_url.rstrip("/")
        return f"{base}/models", {"Authorization": f"Bearer {provider.api_key}"}

    def parse_models(self, data: dict) -> list[str]:
        """上游模型列表响应 → 模型 ID 列表（保持上游顺序，**未过滤**）。

        过滤（字符集白名单 / 去重 / 限数量）统一在 ``agentcore.llm.model_list``
        里做，协议层只负责「从各家形状里取出 ID」。形状不对抛 ValueError。
        """
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise ValueError("models: missing data[]")
        return [str(it["id"]) for it in items if isinstance(it, dict) and it.get("id")]

    def probe_body(
        self, provider, *, default_max_tokens: int | None
    ) -> tuple[str, dict, dict]:
        return self.build(
            provider,
            [{"role": "user", "content": "ping"}],
            None,
            16,
            default_temperature=0.0,
            default_max_tokens=default_max_tokens,
        )


def _has_private_call(message) -> bool:
    """这条消息的 tool_calls 里有没有协议私有键（``_`` 前缀）。"""
    if not isinstance(message, dict):
        return False
    for tc in message.get("tool_calls") or []:
        if not isinstance(tc, dict):
            continue
        if any(str(k).startswith("_") for k in tc):
            return True
        fn = tc.get("function")
        if isinstance(fn, dict) and any(str(k).startswith("_") for k in fn):
            return True
    return False


def _strip_private_call(tc):
    if not isinstance(tc, dict):
        return tc
    out = {k: v for k, v in tc.items() if not str(k).startswith("_")}
    fn = tc.get("function")
    if isinstance(fn, dict):
        out["function"] = {k: v for k, v in fn.items() if not str(k).startswith("_")}
    return out


def _strip_private_messages(messages):
    """剥掉 tool_calls 上的协议私有键（``_`` 前缀），没有就原样返回。

    归一化后的 tool_call 会带着别家协议挂的私有键（如 Gemini 的
    ``_thought_signature``——引擎历史重放时原样保留），而 OpenAI 兼容网关对
    未知字段可能整请求 400，所以发出去前必须剥干净。
    """
    if not any(_has_private_call(m) for m in messages or []):
        return messages
    out = []
    for m in messages or []:
        if _has_private_call(m):
            m = {**m, "tool_calls": [_strip_private_call(tc) for tc in m["tool_calls"]]}
        out.append(m)
    return out


class OpenAIProtocol(Protocol):
    name = "openai"

    def build(
        self,
        provider,
        messages,
        tools,
        max_tokens,
        *,
        default_temperature,
        default_max_tokens,
        session_id=None,
    ):
        body: dict[str, Any] = {
            "model": provider.model,
            "messages": _strip_private_messages(messages),
            "temperature": (
                provider.temperature
                if provider.temperature is not None
                else default_temperature
            ),
        }
        # OpenAI 兼容协议允许省略 max_tokens：未显式配置时不发送，避免把
        # 推理模型的思维链预算卡死在旧默认 1024（issue #137）。
        effective, _ = resolve_max_tokens(provider, max_tokens, default_max_tokens)
        if effective is not None:
            body["max_tokens"] = effective
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        apply_prompt_cache(body)
        url = f"{provider.base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {provider.api_key}",
            "Content-Type": "application/json",
            **opencode_headers(provider.base_url, session_id),
        }
        return url, headers, body

    def parse(self, data):
        # OpenAI 响应本来就是引擎要的形状；只保证 usage 键存在
        return data

    def validate_response(self, data):
        validated = super().validate_response(data)
        choices = validated.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ValueError("LLM 响应缺少 choices")
        return validated


def _data_image(url: str) -> tuple[str, str] | None:
    """``data:image/...;base64,xxx`` → ``(media_type, base64 数据)``；其他形式 None。"""
    url = str(url or "")
    if not url.startswith("data:image/"):
        return None
    header, sep, data = url.partition(",")
    if not sep or ";base64" not in header or not data:
        return None
    media_type = header[len("data:") :].split(";", 1)[0]
    if not media_type.startswith("image/"):
        return None
    return media_type, data


def _image_block(url: str) -> dict | None:
    """OpenAI image_url → Anthropic image block；不支持的形式返回 None。"""
    parsed = _data_image(url)
    if parsed is not None:
        media_type, data = parsed
        return {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": media_type,
                "data": data,
            },
        }
    url = str(url or "")
    if url.startswith(("http://", "https://")):
        return {"type": "image", "source": {"type": "url", "url": url}}
    return None


def _content_blocks(content) -> list[dict]:
    """把 OpenAI 的 content（字符串或 block 数组）转成 Anthropic content blocks。

    数组里的 ``image_url`` 必须映射成 image block——旧实现 ``str(content)``
    会把 base64 整段当文本发出去：模型看不到图，且每步按文本计费（H1）。
    """
    if not isinstance(content, list):
        text = str(content or "")
        return [{"type": "text", "text": text}] if text else []
    blocks: list[dict] = []
    for part in content:
        if not isinstance(part, dict):
            continue
        kind = part.get("type")
        if kind == "text":
            text = str(part.get("text") or "")
            if text:
                blocks.append({"type": "text", "text": text})
        elif kind == "image_url":
            raw = part.get("image_url")
            url = raw.get("url") if isinstance(raw, dict) else raw
            block = _image_block(str(url or ""))
            if block is not None:
                blocks.append(block)
            else:
                logger.warning("Anthropic: 丢弃不支持的 image_url（scheme/格式）")
    return blocks


def _anthropic_messages(messages: list[dict]) -> tuple[str, list[dict]]:
    """OpenAI messages → (system, anthropic messages)。

    - system 抽到顶层；
    - assistant 的 tool_calls → tool_use block；
    - role=tool → tool_result block，**连续多条合并进同一条 user**；
    - 连续同 role 的普通文本消息合并（Anthropic 要求 user/assistant 交替）。
    """
    system_parts: list[str] = []
    out: list[dict] = []

    def _append(role: str, blocks: list[dict]):
        if not blocks:
            return
        if out and out[-1]["role"] == role:
            prev = out[-1]["content"]
            if isinstance(prev, str):
                prev = [{"type": "text", "text": prev}] if prev else []
            out[-1]["content"] = prev + blocks
        else:
            out.append({"role": role, "content": blocks})

    for m in messages or []:
        role = str(m.get("role") or "")
        content = m.get("content")
        if role == "system":
            if content:
                system_parts.append(str(content))
            continue
        if role == "tool":
            _append(
                "user",
                [
                    {
                        "type": "tool_result",
                        "tool_use_id": str(m.get("tool_call_id") or ""),
                        "content": (
                            _content_blocks(content)
                            if isinstance(content, list)
                            else str(content or "")
                        ),
                    }
                ],
            )
            continue
        if role == "assistant":
            blocks: list[dict] = []
            if isinstance(content, list):
                blocks.extend(
                    b for b in _content_blocks(content) if b.get("type") == "text"
                )
            elif content:
                blocks.append({"type": "text", "text": str(content)})
            for tc in m.get("tool_calls") or []:
                fn = tc.get("function") or {}
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except (TypeError, ValueError):
                    args = {}
                if not isinstance(args, dict):
                    args = {}
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": str(tc.get("id") or ""),
                        "name": str(fn.get("name") or ""),
                        "input": args,
                    }
                )
            _append("assistant", blocks)
            continue
        _append("user", _content_blocks(content))

    # 空正文的 user/assistant 消息会让 Anthropic 400：给文本块兜底
    for item in out:
        if not item["content"]:
            item["content"] = [{"type": "text", "text": ""}]
    return "\n\n".join(system_parts), out


def _anthropic_tools(tools: list[dict] | None) -> list[dict] | None:
    if not tools:
        return None
    out = []
    for t in tools:
        fn = t.get("function") or {}
        out.append(
            {
                "name": str(fn.get("name") or ""),
                "description": str(fn.get("description") or ""),
                "input_schema": fn.get("parameters") or {"type": "object"},
            }
        )
    return out


class AnthropicProtocol(Protocol):
    name = "anthropic"
    protocol_default_max_tokens = ANTHROPIC_DEFAULT_MAX_TOKENS

    def models_request(self, provider):
        base = provider.base_url.rstrip("/")
        url = f"{base}/models" if base.endswith("/v1") else f"{base}/v1/models"
        return url, {
            "x-api-key": provider.api_key,
            "anthropic-version": ANTHROPIC_VERSION,
        }

    def build(
        self,
        provider,
        messages,
        tools,
        max_tokens,
        *,
        default_temperature,
        default_max_tokens,
        session_id=None,
    ):
        base = provider.base_url.rstrip("/")
        url = f"{base}/messages" if base.endswith("/v1") else f"{base}/v1/messages"
        system, msgs = _anthropic_messages(messages)
        effective, _ = resolve_max_tokens(
            provider,
            max_tokens,
            default_max_tokens,
            protocol_default=ANTHROPIC_DEFAULT_MAX_TOKENS,
        )
        body: dict[str, Any] = {
            "model": provider.model,
            # Messages API 必填；resolve_max_tokens 已用协议默认值兜底
            "max_tokens": effective,
            "messages": msgs,
            "temperature": (
                provider.temperature
                if provider.temperature is not None
                else default_temperature
            ),
        }
        if system:
            body["system"] = (
                [
                    {
                        "type": "text",
                        "text": system,
                        "cache_control": {"type": CACHE_CONTROL_TYPE},
                    }
                ]
                if prompt_cache_enabled()
                else system
            )
        tools_out = _anthropic_tools(tools)
        if tools_out:
            body["tools"] = tools_out
        headers = {
            "x-api-key": provider.api_key,
            "anthropic-version": ANTHROPIC_VERSION,
            "Content-Type": "application/json",
            **opencode_headers(provider.base_url, session_id),
        }
        return url, headers, body

    def validate_response(self, data):
        validated = super().validate_response(data)
        if not isinstance(validated.get("content"), list):
            raise ValueError("LLM 响应缺少 content")
        return validated

    def parse(self, data):
        blocks = data.get("content") or []
        text = "".join(
            str(b.get("text") or "")
            for b in blocks
            if isinstance(b, dict) and b.get("type") == "text"
        )
        tool_calls = []
        for b in blocks:
            if not isinstance(b, dict) or b.get("type") != "tool_use":
                continue
            tool_calls.append(
                {
                    "id": str(b.get("id") or ""),
                    "type": "function",
                    "function": {
                        "name": str(b.get("name") or ""),
                        "arguments": json.dumps(
                            b.get("input") or {}, ensure_ascii=False
                        ),
                    },
                }
            )
        stop = str(data.get("stop_reason") or "")
        finish = {
            "tool_use": "tool_calls",
            "max_tokens": "length",
            "end_turn": "stop",
            "stop_sequence": "stop",
        }.get(stop, "stop")
        usage = data.get("usage") or {}
        prompt = int(usage.get("input_tokens") or 0)
        completion = int(usage.get("output_tokens") or 0)
        message: dict[str, Any] = {"role": "assistant", "content": text}
        if tool_calls:
            message["tool_calls"] = tool_calls
        normalized_usage = {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
        }
        # 缓存字段必须穿过归一化层，否则 budget 只能看到无缓存的旧口径。
        for key in ("cache_read_input_tokens", "cache_creation_input_tokens"):
            if key in usage:
                normalized_usage[key] = usage[key]
        return {
            "choices": [{"message": message, "finish_reason": finish}],
            "usage": normalized_usage,
        }


# ---------------- Google Gemini（generateContent） ----------------

# Gemini Schema 只认这一组字段：JSON Schema 里常见的 additionalProperties /
# $schema / oneOf 等会直接 400（Unknown name），所以工具入参要按白名单重写。
_GEMINI_SCHEMA_KEYS = frozenset(
    {
        "type",
        "format",
        "title",
        "description",
        "nullable",
        "enum",
        "maxItems",
        "minItems",
        "properties",
        "required",
        "minProperties",
        "maxProperties",
        "minLength",
        "maxLength",
        "pattern",
        "example",
        "anyOf",
        "propertyOrdering",
        "default",
        "items",
        "minimum",
        "maximum",
    }
)
_GEMINI_LIST_KEYS = frozenset({"required", "enum", "propertyOrdering"})
_GEMINI_TEXT_KEYS = frozenset({"description", "title", "format", "pattern"})


def _gemini_schema(schema, depth: int = 0) -> dict:
    """OpenAI 工具入参（JSON Schema）→ Gemini Schema（按白名单重写）。"""
    if not isinstance(schema, dict) or depth > 12:
        return {}
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key not in _GEMINI_SCHEMA_KEYS:
            continue
        if key == "type":
            if isinstance(value, list):  # 联合类型 ["string","null"] → nullable
                types = [t for t in value if isinstance(t, str) and t != "null"]
                if types:
                    out["type"] = types[0]
                if "null" in value:
                    out["nullable"] = True
            elif isinstance(value, str):
                out["type"] = value
        elif key == "properties" and isinstance(value, dict):
            out["properties"] = {
                str(k): _gemini_schema(v, depth + 1) for k, v in value.items()
            }
        elif key == "items":
            out["items"] = _gemini_schema(value, depth + 1)
        elif key == "anyOf" and isinstance(value, list):
            out["anyOf"] = [
                _gemini_schema(v, depth + 1) for v in value if isinstance(v, dict)
            ]
        elif key in _GEMINI_LIST_KEYS and isinstance(value, list):
            out[key] = [
                v for v in value if v is None or isinstance(v, (str, int, float, bool))
            ]
        elif key in _GEMINI_TEXT_KEYS:
            out[key] = str(value)
        else:
            out[key] = value
    if "properties" in out or out.get("type") == "object":
        out.setdefault("type", "object")
        out.setdefault("properties", {})
    return out


def _gemini_tools(tools: list[dict] | None) -> list[dict] | None:
    if not tools:
        return None
    decls = []
    for t in tools:
        if not isinstance(t, dict):
            continue
        fn = t.get("function") or {}
        name = str(fn.get("name") or "")
        if not name:
            continue
        decls.append(
            {
                "name": name,
                "description": str(fn.get("description") or ""),
                "parameters": _gemini_schema(fn.get("parameters"))
                or {"type": "object", "properties": {}},
            }
        )
    return [{"functionDeclarations": decls}] if decls else None


def _gemini_image_part(url: str) -> dict | None:
    parsed = _data_image(url)
    if parsed is None:
        return None
    media_type, data = parsed
    return {"inlineData": {"mimeType": media_type, "data": data}}


def _gemini_parts(content) -> list[dict]:
    """OpenAI content（字符串或 block 数组）→ Gemini parts。"""
    if not isinstance(content, list):
        text = str(content or "")
        return [{"text": text}] if text else []
    parts: list[dict] = []
    for part in content:
        if not isinstance(part, dict):
            continue
        kind = part.get("type")
        if kind == "text":
            text = str(part.get("text") or "")
            if text:
                parts.append({"text": text})
        elif kind == "image_url":
            raw = part.get("image_url")
            url = raw.get("url") if isinstance(raw, dict) else raw
            block = _gemini_image_part(str(url or ""))
            if block is not None:
                parts.append(block)
            else:
                # fileData 只接受 Files API 上传后的 URI，裸 http(s) 链接会被拒
                logger.warning("Gemini: 丢弃不支持的 image_url（只接受 data: base64）")
    return parts


def _gemini_function_response(content) -> dict:
    """tool 结果 → Gemini functionResponse.response（必须是对象）。"""
    if isinstance(content, list):
        text = "".join(
            str(p.get("text") or "")
            for p in content
            if isinstance(p, dict) and p.get("type") == "text"
        )
    else:
        text = str(content or "")
    stripped = text.strip()
    if stripped[:1] in ("{", "["):
        try:
            parsed = json.loads(stripped)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            return parsed
        if parsed is not None:
            return {"result": parsed}
    return {"result": text}


def _gemini_contents(messages: list[dict]) -> tuple[str, list[dict]]:
    """OpenAI messages → (system 文本, Gemini contents)。

    - system 抽到 systemInstruction；
    - assistant tool_calls → functionCall part；
    - role=tool → functionResponse part：引擎的 tool 消息只有 ``tool_call_id``
      没有函数名，按 id 回查，查不到时用同一块内的顺序兜底；
    - 连续同 role 合并（Gemini 要求 user/model 交替）。
    """
    system_parts: list[str] = []
    out: list[dict] = []
    names: dict[str, str] = {}
    block_names: list[str] = []
    block_pos = 0

    def _append(role: str, parts: list[dict]):
        if not parts:
            return
        if out and out[-1]["role"] == role:
            out[-1]["parts"] = out[-1]["parts"] + parts
        else:
            out.append({"role": role, "parts": parts})

    for m in messages or []:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "")
        content = m.get("content")
        if role == "system":
            if content:
                system_parts.append(str(content))
            continue
        if role == "assistant":
            parts = _gemini_parts(content)
            calls = []
            for tc in m.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") or {}
                name = str(fn.get("name") or "")
                if not name:
                    continue
                cid = str(tc.get("id") or "")
                if cid:
                    names[cid] = name
                calls.append((cid, name, fn, tc))
            if calls:
                block_names = [name for _cid, name, _fn, _tc in calls]
                block_pos = 0
            for _cid, name, fn, tc in calls:
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except (TypeError, ValueError):
                    args = {}
                if not isinstance(args, dict):
                    args = {}
                part: dict[str, Any] = {"functionCall": {"name": name, "args": args}}
                sig = tc.get("_thought_signature")
                if sig:
                    part["thoughtSignature"] = str(sig)
                parts.append(part)
            _append("model", parts)
            continue
        if role == "tool":
            cid = str(m.get("tool_call_id") or "")
            name = names.get(cid) or ""
            if not name and block_pos < len(block_names):
                name = block_names[block_pos]
            block_pos += 1
            if not name:
                name = cid  # Gemini 必填 name：实在查不到就用 id 兜底
            _append(
                "user",
                [
                    {
                        "functionResponse": {
                            "name": name,
                            "response": _gemini_function_response(content),
                        }
                    }
                ],
            )
            continue
        _append("user", _gemini_parts(content))

    return "\n\n".join(system_parts), out


def _gemini_base(base_url: str) -> str:
    """端点补齐版本段：``https://host`` → ``https://host/v1beta``（已带版本段原样）。"""
    base = str(base_url or "").rstrip("/")
    tail = base.rsplit("/", 1)[-1].lower()
    if tail in {"v1", "v1alpha", "v1beta"}:
        return base
    return f"{base}/v1beta"


class GeminiProtocol(Protocol):
    name = "gemini"

    def build(
        self,
        provider,
        messages,
        tools,
        max_tokens,
        *,
        default_temperature,
        default_max_tokens,
        session_id=None,
    ):
        base = _gemini_base(provider.base_url)
        model = str(provider.model or "").strip()
        if model.startswith("models/"):
            model = model[len("models/") :]
        url = f"{base}/models/{model}:generateContent"
        system, contents = _gemini_contents(messages)
        effective, _ = resolve_max_tokens(provider, max_tokens, default_max_tokens)
        generation: dict[str, Any] = {
            "temperature": (
                provider.temperature
                if provider.temperature is not None
                else default_temperature
            )
        }
        if effective is not None:
            generation["maxOutputTokens"] = effective
        body: dict[str, Any] = {"contents": contents, "generationConfig": generation}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        tools_out = _gemini_tools(tools)
        if tools_out:
            body["tools"] = tools_out
            body["toolConfig"] = {"functionCallingConfig": {"mode": "AUTO"}}
        headers = {
            "x-goog-api-key": provider.api_key,
            "Content-Type": "application/json",
            **opencode_headers(provider.base_url, session_id),
        }
        return url, headers, body

    def validate_response(self, data):
        validated = super().validate_response(data)
        if not isinstance(validated.get("candidates"), list) and not isinstance(
            validated.get("promptFeedback"), dict
        ):
            raise ValueError("LLM 响应缺少 candidates")
        return validated

    def parse(self, data):
        candidates = data.get("candidates") or []
        cand = (
            candidates[0]
            if isinstance(candidates, list)
            and candidates
            and isinstance(candidates[0], dict)
            else {}
        )
        content = cand.get("content")
        parts = content.get("parts") if isinstance(content, dict) else None
        texts: list[str] = []
        tool_calls = []
        for idx, part in enumerate(parts or []):
            if not isinstance(part, dict):
                continue
            if part.get("thought"):  # 思维链分段不进正文
                continue
            fc = part.get("functionCall")
            if isinstance(fc, dict):
                name = str(fc.get("name") or "")
                if not name:
                    continue
                call: dict[str, Any] = {
                    "id": str(fc.get("id") or f"call_{idx}"),
                    "type": "function",
                    "function": {
                        "name": name,
                        "arguments": json.dumps(
                            fc.get("args") or {}, ensure_ascii=False
                        ),
                    },
                }
                sig = part.get("thoughtSignature")
                if sig:
                    # 私有键：引擎历史重放会原样保留，Gemini 侧要求原样回传；
                    # OpenAI 协议发出去前会剥掉（见 _strip_private_messages）。
                    call["_thought_signature"] = str(sig)
                tool_calls.append(call)
                continue
            text = part.get("text")
            if text:
                texts.append(str(text))
        reason = str(cand.get("finishReason") or "").upper()
        if not cand:
            feedback = data.get("promptFeedback")
            if isinstance(feedback, dict):
                reason = str(feedback.get("blockReason") or "").upper()
        if tool_calls:
            finish = "tool_calls"
        elif reason == "MAX_TOKENS":
            finish = "length"
        elif reason in {
            "SAFETY",
            "RECITATION",
            "BLOCKLIST",
            "PROHIBITED_CONTENT",
            "SPII",
            "IMAGE_SAFETY",
        }:
            finish = "content_filter"
        else:
            finish = "stop"
        usage = data.get("usageMetadata") or {}
        prompt = int(usage.get("promptTokenCount") or 0)
        completion = int(usage.get("candidatesTokenCount") or 0)
        message: dict[str, Any] = {"role": "assistant", "content": "".join(texts)}
        if tool_calls:
            message["tool_calls"] = tool_calls
        normalized_usage = {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": int(usage.get("totalTokenCount") or (prompt + completion)),
        }
        if "cachedContentTokenCount" in usage:
            normalized_usage["cache_read_input_tokens"] = int(
                usage.get("cachedContentTokenCount") or 0
            )
        return {
            "choices": [{"message": message, "finish_reason": finish}],
            "usage": normalized_usage,
        }

    def models_request(self, provider):
        base = _gemini_base(provider.base_url)
        return f"{base}/models?pageSize=200", {"x-goog-api-key": provider.api_key}

    def parse_models(self, data):
        items = data.get("models") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise ValueError("models: missing models[]")
        out = []
        for it in items:
            if not isinstance(it, dict):
                continue
            methods = it.get("supportedGenerationMethods")
            if isinstance(methods, list) and "generateContent" not in methods:
                continue  # 只列能对话的模型（embedContent 之类用不上）
            name = str(it.get("name") or "")
            if name.startswith("models/"):
                name = name[len("models/") :]
            if name:
                out.append(name)
        return out


# ---------------- Ollama 原生（/api/chat） ----------------


def _ollama_messages(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "user")
        content = m.get("content")
        item: dict[str, Any] = {"role": role}
        if isinstance(content, list):
            texts: list[str] = []
            images: list[str] = []
            for part in content:
                if not isinstance(part, dict):
                    continue
                kind = part.get("type")
                if kind == "text":
                    texts.append(str(part.get("text") or ""))
                elif kind == "image_url":
                    raw = part.get("image_url")
                    url = raw.get("url") if isinstance(raw, dict) else raw
                    parsed = _data_image(str(url or ""))
                    if parsed is not None:
                        images.append(parsed[1])
                    else:
                        # Ollama 只吃 base64 图片，服务端不代为抓 http(s) 链接
                        logger.warning(
                            "Ollama: 丢弃不支持的 image_url（只接受 data: base64）"
                        )
            item["content"] = "".join(texts)
            if images:
                item["images"] = images
        else:
            item["content"] = str(content or "")
        if role == "assistant":
            calls = []
            for tc in m.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") or {}
                name = str(fn.get("name") or "")
                if not name:
                    continue
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except (TypeError, ValueError):
                    args = {}
                if not isinstance(args, dict):
                    args = {}
                # Ollama 的 arguments 是对象（不是 JSON 字符串）
                calls.append({"function": {"name": name, "arguments": args}})
            if calls:
                item["tool_calls"] = calls
        out.append(item)
    return out


def _ollama_tools(tools: list[dict] | None) -> list[dict] | None:
    if not tools:
        return None
    out = []
    for t in tools:
        if not isinstance(t, dict):
            continue
        fn = t.get("function") or {}
        name = str(fn.get("name") or "")
        if not name:
            continue
        out.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": str(fn.get("description") or ""),
                    "parameters": fn.get("parameters")
                    or {"type": "object", "properties": {}},
                },
            }
        )
    return out or None


class OllamaProtocol(Protocol):
    name = "ollama"

    def build(
        self,
        provider,
        messages,
        tools,
        max_tokens,
        *,
        default_temperature,
        default_max_tokens,
        session_id=None,
    ):
        base = provider.base_url.rstrip("/")
        url = f"{base}/api/chat"
        effective, _ = resolve_max_tokens(provider, max_tokens, default_max_tokens)
        options: dict[str, Any] = {
            "temperature": (
                provider.temperature
                if provider.temperature is not None
                else default_temperature
            )
        }
        if effective is not None:
            options["num_predict"] = effective
        body: dict[str, Any] = {
            "model": provider.model,
            "messages": _ollama_messages(messages),
            "stream": False,
            "options": options,
        }
        tools_out = _ollama_tools(tools)
        if tools_out:
            body["tools"] = tools_out
        headers = {"Content-Type": "application/json"}
        if provider.api_key:  # 本地 Ollama 不需要 key；反代/网关要鉴权时可选带
            headers["Authorization"] = f"Bearer {provider.api_key}"
        headers.update(opencode_headers(provider.base_url, session_id))
        return url, headers, body

    def validate_response(self, data):
        validated = super().validate_response(data)
        if not isinstance(validated.get("message"), dict):
            raise ValueError("LLM 响应缺少 message")
        return validated

    def parse(self, data):
        msg = data.get("message") or {}
        if not isinstance(msg, dict):
            msg = {}
        text = str(msg.get("content") or "")
        tool_calls = []
        for idx, tc in enumerate(msg.get("tool_calls") or []):
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") or {}
            name = str(fn.get("name") or "")
            if not name:
                continue
            args = fn.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args or "{}")
                except ValueError:
                    args = {}
            if not isinstance(args, dict):
                args = {}
            tool_calls.append(
                {
                    "id": str(tc.get("id") or f"call_{idx}"),
                    "type": "function",
                    "function": {
                        "name": name,
                        "arguments": json.dumps(args, ensure_ascii=False),
                    },
                }
            )
        reason = str(data.get("done_reason") or "").lower()
        if tool_calls:
            finish = "tool_calls"
        elif reason == "length":
            finish = "length"
        else:
            finish = "stop"
        prompt = int(data.get("prompt_eval_count") or 0)
        completion = int(data.get("eval_count") or 0)
        message: dict[str, Any] = {"role": "assistant", "content": text}
        if tool_calls:
            message["tool_calls"] = tool_calls
        return {
            "choices": [{"message": message, "finish_reason": finish}],
            "usage": {
                "prompt_tokens": prompt,
                "completion_tokens": completion,
                "total_tokens": prompt + completion,
            },
        }

    def models_request(self, provider):
        base = provider.base_url.rstrip("/")
        headers = (
            {"Authorization": f"Bearer {provider.api_key}"} if provider.api_key else {}
        )
        return f"{base}/api/tags", headers

    def parse_models(self, data):
        items = data.get("models") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise ValueError("models: missing models[]")
        return [
            str(it["name"]) for it in items if isinstance(it, dict) and it.get("name")
        ]


# 协议名 → 展示名（有序）。providers 校验与 web 协议下拉共用这一份：
# 新增协议 = 加实现类 + 在这里登记，web 面自动出现该选项。
PROTOCOLS: dict[str, str] = {
    "openai": "OpenAI 兼容（/chat/completions）",
    "anthropic": "Anthropic Messages（/v1/messages）",
    "gemini": "Google Gemini（generateContent）",
    "ollama": "Ollama 原生（/api/chat）",
}

_IMPLS = {
    "openai": OpenAIProtocol(),
    "anthropic": AnthropicProtocol(),
    "gemini": GeminiProtocol(),
    "ollama": OllamaProtocol(),
}


def get_protocol(name: str) -> Protocol:
    p = _IMPLS.get((name or "openai").strip().lower())
    if p is None:
        raise ValueError(f"unsupported protocol: {name}")
    return p
