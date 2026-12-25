"""上游模型列表拉取（web「添加模型」自动获取模型 ID 用）。

安全边界：端点由 web 面可配，所以上游响应体**只回白名单过滤后的模型 ID**——
把上游原文回显给前端等于给鉴权后的 web 面一个半盲 SSRF 读原语。错误也只回
状态码 / 异常类型，不回上游响应体（与 ``model_switch.provider_probe_detail``
同一口径）。

过滤规则（``sanitize_model_ids``）：字符集白名单 + 去重 + 限数量；不合规的
条目直接丢弃，不做任何转义回显。
"""

from __future__ import annotations

import json
import logging
import re

import httpx

from agentcore.llm.protocols import get_protocol

logger = logging.getLogger(__name__)

# 模型 ID 常见形态：gpt-4o-mini / claude-3-5-sonnet-20241022 / llama3.1:8b /
# anthropic/claude-3.5-sonnet / ft:gpt-4o-mini:org::abc123
_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}$")
_MAX_MODELS = 500
_MAX_BYTES = 2 * 1024 * 1024
_TIMEOUT = httpx.Timeout(15.0, connect=10.0)


class ModelListError(RuntimeError):
    """拉取 / 解析模型列表失败；``str(e)`` 是可直接展示给管理员的文案。"""


def sanitize_model_ids(raw) -> list[str]:
    """白名单过滤 + 去重 + 限数量（保持上游顺序）。"""
    out: list[str] = []
    seen: set[str] = set()
    for item in raw or []:
        mid = str(item).strip()
        if not _MODEL_ID_RE.match(mid) or mid in seen:
            continue
        seen.add(mid)
        out.append(mid)
        if len(out) >= _MAX_MODELS:
            break
    return out


async def fetch_model_ids(
    provider,
    *,
    timeout: httpx.Timeout | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[str]:
    """按 provider 的协议拉上游模型列表，返回过滤后的模型 ID。

    失败一律抛 ``ModelListError``（文案不含上游响应体）。``transport`` 是给
    单测注入 ``httpx.MockTransport`` 用的接缝，运行期不传。
    """
    try:
        proto = get_protocol(provider.protocol)
    except ValueError as e:
        raise ModelListError("获取模型列表失败：不支持的协议") from e
    url, headers = proto.models_request(provider)
    buf = bytearray()
    try:
        async with httpx.AsyncClient(
            timeout=timeout or _TIMEOUT,
            transport=transport,
            follow_redirects=False,
        ) as client:
            async with client.stream("GET", url, headers=headers) as resp:
                if resp.status_code != 200:
                    # 3xx 也算失败：不跟随重定向，避免把 key 带到别的主机
                    raise ModelListError(f"获取模型列表失败：HTTP {resp.status_code}")
                async for chunk in resp.aiter_bytes():
                    buf += chunk
                    if len(buf) > _MAX_BYTES:
                        raise ModelListError("获取模型列表失败：响应过大")
    except ModelListError:
        raise
    except httpx.HTTPError as e:
        raise ModelListError(
            f"获取模型列表失败：{type(e).__name__}（连接/超时，请检查端点与网络）"
        ) from e
    try:
        data = json.loads(buf.decode("utf-8", "replace"))
    except ValueError as e:
        raise ModelListError("获取模型列表失败：响应不是 JSON") from e
    try:
        raw = proto.parse_models(data)
    except ValueError as e:
        raise ModelListError(
            f"获取模型列表失败：响应格式不符合 {proto.name} 协议"
        ) from e
    models = sanitize_model_ids(raw)
    logger.info(
        "模型列表：%s 上游 %d 个，过滤后 %d 个", proto.name, len(raw), len(models)
    )
    return models
