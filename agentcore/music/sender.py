"""OneBot HTTP 发送语音消息段。

走 HTTP 而不是 ``MessageSegment``：这样 ``agentcore/music/`` 全程不碰 nonebot，
点歌路由因此可以被**条件导入**——没配 API / HTTP / 依赖时整个模块不加载，对核心零影响。
若改用 ``MessageSegment`` 就得落在 ``plugins/`` 里并常驻注册。

已知限制（记为取舍，不修）：HTTP 发送时用哪个账号由 ``NAPCAT_HTTP_URL`` 指向的
协议端决定，**无法指定"触发本次请求的那个 bot"**。单账号部署无影响。
"""

from __future__ import annotations

import base64
import logging
import os

import httpx

from agentcore.outbound_errors import is_uncertain_send_error

logger = logging.getLogger(__name__)

_TIMEOUT = 30.0


# 防御性上限：正常 300 秒歌约 530 KB silk / 710 KB base64；超限直接拒发
_MAX_SILK_BASE64_BYTES = 8 * 1024 * 1024  # 8 MB
# 三态与 outbound._try_forward 同一套纪律：只有 FAILED 才允许调用方降级重发，
# UNCERTAIN 一律不重发——请求可能已经抵达实现并发送成功，只是响应丢了
SEND_OK = "ok"
SEND_FAILED = "failed"
SEND_UNCERTAIN = "uncertain"


def onebot_http_url() -> str:
    return (os.getenv("NAPCAT_HTTP_URL") or "").strip().rstrip("/")


def onebot_http_token() -> str:
    return (os.getenv("NAPCAT_HTTP_TOKEN") or "").strip()


def http_configured() -> bool:
    return bool(onebot_http_url())


def _strict_target_id(value: object) -> int | None:
    """OneBot 会话号只接受 ASCII 数字；全角数字等形态直接拒发。"""
    text = str(value or "")
    if not text or not text.isascii() or not text.isdigit():
        return None
    try:
        return int(text)
    except ValueError:
        # Python 对超长十进制字符串有位数上限，也不能让异常逃出发送入口。
        return None


async def _send_voice(
    target_id: int | str,
    silk: bytes,
    *,
    private: bool,
    label: str,
    throttle,
) -> str:
    chat_kind = "私聊" if private else "群聊"
    id_field = "user_id" if private else "group_id"
    throttle_scope = "private" if private else "group"
    parsed_id = _strict_target_id(target_id)
    if parsed_id is None:
        logger.warning("%s语音发送失败：%s 必须是 ASCII 数字", chat_kind, id_field)
        return SEND_FAILED

    # 没配地址就明确失败：music_route 的注册闸门正常时走不到这里，
    # 但防御住"env 被运行中清空"这类边缘态，别把请求打到无意义的地方
    base_url = onebot_http_url()
    if not base_url:
        logger.warning("%s语音发送失败：NAPCAT_HTTP_URL 未配置", chat_kind)
        return SEND_FAILED
    action = "send_private_msg" if private else "send_group_msg"
    url = f"{base_url}/{action}"
    encoded = base64.b64encode(silk).decode("ascii")
    if len(encoded) > _MAX_SILK_BASE64_BYTES:
        logger.error(
            "%s语音发送失败：silk 过大（base64=%d 字节，上限 %d）",
            chat_kind,
            len(encoded),
            _MAX_SILK_BASE64_BYTES,
        )
        return SEND_FAILED
    payload = {
        id_field: parsed_id,
        "message": [
            {
                "type": "record",
                "data": {"file": f"base64://{encoded}"},
            }
        ],
    }
    headers = {"Content-Type": "application/json"}
    token = onebot_http_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    if throttle is not None:
        await throttle.acquire(f"{throttle_scope}:{target_id}")

    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            try:
                data = resp.json()
            except Exception as e:
                logger.error(
                    "%s语音发送响应不可解析：%s=%s err_type=%s —— 可能已送达，不再重发",
                    chat_kind,
                    id_field,
                    parsed_id,
                    type(e).__name__,
                )
                return SEND_UNCERTAIN
    except Exception as e:
        if is_uncertain_send_error(e):
            # 超时/断连：请求可能已经送达，绝不重发，否则同一条语音到用户手里两遍
            logger.error(
                "%s语音发送结果未确认：%s=%s err_type=%s —— 可能已送达，不再重发",
                chat_kind,
                id_field,
                parsed_id,
                type(e).__name__,
            )
            return SEND_UNCERTAIN
        logger.warning(
            "%s语音发送失败：%s=%s err_type=%s",
            chat_kind,
            id_field,
            parsed_id,
            type(e).__name__,
        )
        return SEND_FAILED

    if not isinstance(data, dict):
        logger.warning(
            "%s语音发送返回非预期结构：%s=%s", chat_kind, id_field, parsed_id
        )
        return SEND_FAILED
    message_id = data.get("message_id")
    if str(data.get("status")) == "ok" or message_id:
        # 记 message_id 与实际载荷大小：上游已知语音上传失败会误报成功
        # （SnowLuma issue #422），这两项是事后排查"用户说没收到"的唯一线索。
        # 不记录语音、响应正文或 label，避免内容类信息落日志。
        logger.info(
            "%s语音已发送：%s=%s msg_id=%s silk=%d 字节",
            chat_kind,
            id_field,
            parsed_id,
            message_id,
            len(silk),
        )
        return SEND_OK
    logger.warning("%s语音发送返回业务失败：%s=%s", chat_kind, id_field, parsed_id)
    return SEND_FAILED


async def send_group_voice(
    group_id: int, silk: bytes, *, label: str = "", throttle=None
) -> str:
    """把 silk 字节作为群语音发送，返回 ``SEND_OK`` / ``SEND_FAILED`` / ``SEND_UNCERTAIN``。

    ``file`` 必须是 ``base64://`` 前缀，**不能用** ``data:audio/...;base64,``：
    后者会被实现侧当成本地文件路径去 stat，报 ``ENAMETOOLONG``（SnowLuma issue #236）。
    """
    return await _send_voice(
        group_id, silk, private=False, label=label, throttle=throttle
    )


async def send_private_voice(
    user_id: int | str, silk: bytes, *, label: str = "", throttle=None
) -> str:
    """把 silk 字节作为私聊语音发送，返回同样的三态结果。"""
    return await _send_voice(
        user_id, silk, private=True, label=label, throttle=throttle
    )
