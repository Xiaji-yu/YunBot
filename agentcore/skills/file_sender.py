"""文件发送能力：协议端 HTTP API 上传，或降级为 OneBot base64://。"""

from __future__ import annotations

import base64
import logging
import os

import httpx

from agentcore.outbound_errors import is_uncertain_send_error
from agentcore.outbound_files import note_sent_file
from agentcore.skills.delivery_receipts import delivery_allowed, record_delivery
from agentcore.skills.registry import SkillRegistry
from agentcore.workspace.utils import is_superuser

logger = logging.getLogger(__name__)

try:
    from nonebot import get_driver
    from nonebot.adapters.onebot.v11 import MessageSegment
except Exception:  # pragma: no cover - NoneBot 未初始化时的降级
    get_driver = None
    MessageSegment = None

NAPCAT_HTTP_URL = (os.getenv("NAPCAT_HTTP_URL") or "").strip().rstrip("/")
NAPCAT_HTTP_TOKEN = (os.getenv("NAPCAT_HTTP_TOKEN") or "").strip()

# 文件发送成功的统一前缀，供上层（matcher 兜底等）判断
FILE_SEND_OK_PREFIX = "FILE_OK:"
# 结果**未知**（超时/断连）的统一前缀：请求可能已经送达，上层绝不能据此重发或降级
# 重发全文，否则同一内容会到用户手里两遍（评审 M6）。
FILE_SEND_UNCERTAIN_PREFIX = "FILE_UNCERTAIN:"
FILE_SEND_PARTIAL_PREFIX = "FILE_PARTIAL:"
FILE_SEND_FAILED_PREFIX = "FILE_FAILED:"


def _safe_filename(name: str) -> str:
    if not isinstance(name, str):
        raise ValueError("invalid filename")
    text = name
    if not text or not text.strip():
        raise ValueError("filename must not be empty")
    if text in {".", ".."}:
        raise ValueError("invalid filename")
    if text != text.strip():
        raise ValueError("filename must not have leading or trailing whitespace")
    if any(ch.isspace() and ch != " " for ch in text):
        raise ValueError("filename only allows ordinary spaces internally")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError("filename must not contain control characters")
    if "/" in text or "\\" in text:
        raise ValueError("filename must not contain path separators")
    return text


def _safe_user_id(user_id: str) -> int:
    # 必须 ASCII 数字：全角数字（"１２"）的 isdigit() 为真、int() 也能转成 12，
    # 会把文件发给错误的 QQ 号
    text = str(user_id or "")
    if not text or not text.isascii() or not text.isdigit():
        raise ValueError(f"invalid user_id: {user_id}")
    return int(user_id)


def _safe_group_id(group_id: str) -> int:
    # 与 _safe_user_id 同规格：全角数字会把文件上传到错误的群
    text = str(group_id or "")
    if not text or not text.isascii() or not text.isdigit():
        raise ValueError(f"invalid group_id: {group_id}")
    return int(text)


def split_delivery_target(target: str) -> tuple[str, str]:
    """把 ``private:<QQ>`` / ``group:<群号>`` 拆成 ``(kind, id)`` 并校验 ASCII 数字。"""
    kind, sep, ident = str(target or "").partition(":")
    if not sep or kind not in {"private", "group"}:
        raise ValueError(f"invalid delivery target: {target}")
    if kind == "private":
        _safe_user_id(ident)
    else:
        _safe_group_id(ident)
    return kind, ident


def _file_result_state(result: str) -> str:
    if result.startswith(FILE_SEND_OK_PREFIX):
        return "sent"
    if result.startswith(FILE_SEND_UNCERTAIN_PREFIX):
        return "uncertain"
    return "failed"


def _brief_file_result(result: str) -> str:
    state = _file_result_state(result)
    if state != "failed":
        return state
    first = str(result or "").splitlines()[0] if result else "unknown error"
    return f"failed: {first[:160]}"


def _summarize_file_results(results: list[tuple[str, str]]) -> str:
    states = [_file_result_state(result) for _target, result in results]
    sent = states.count("sent")
    uncertain = states.count("uncertain")
    details = "；".join(
        f"{target}={_brief_file_result(result)}" for target, result in results
    )
    if sent == len(results):
        return f"{FILE_SEND_OK_PREFIX} 已发送到 {sent} 个目标（{details}）"
    if sent:
        return (
            f"{FILE_SEND_PARTIAL_PREFIX} {sent}/{len(results)} 个目标确认成功"
            f"（{details}）"
        )
    if uncertain:
        return (
            f"{FILE_SEND_UNCERTAIN_PREFIX} 0/{len(results)} 个目标确认成功，"
            f"结果不确定不重发（{details}）"
        )
    return f"{FILE_SEND_FAILED_PREFIX} 0/{len(results)} 个目标发送成功（{details}）"


async def send_markdown_file_to_targets(
    user_id: str,
    content: str | bytes,
    filename: str,
    targets: list[str],
    *,
    bot=None,
) -> str:
    """同一份文件逐目标发送；任何目标失败都不重读文件、不重跑任务。"""
    if not isinstance(targets, list) or not targets:
        return "Error: targets 必须是非空数组"
    parsed: list[tuple[str, str, str]] = []
    for target in targets:
        try:
            kind, ident = split_delivery_target(target)
        except ValueError as e:
            return f"Error: {e}"
        parsed.append((target, kind, ident))
    results: list[tuple[str, str]] = []
    for target, kind, ident in parsed:
        # H8/M2：逐目标真实回执；运行中撤目标时零投递，不让 sink 把媒体摘要
        # 当成普通正文再发一遍。
        if not delivery_allowed(target):
            record_delivery(target, "blocked", "target_revoked")
            results.append((target, f"{FILE_SEND_FAILED_PREFIX} 目标已撤销"))
            continue
        if kind == "group":
            result = await send_markdown_file(
                user_id, content, filename, group_id=ident, bot=bot
            )
        else:
            result = await send_markdown_file(
                ident, content, filename, group_id=None, bot=bot
            )
        results.append((target, result))
        state = _file_result_state(result)
        record_delivery(
            target,
            state,
            ""
            if state == "sent"
            else "delivery_uncertain"
            if state == "uncertain"
            else "delivery_failed",
        )
    return _summarize_file_results(results)


def _content_bytes(content: str | bytes) -> bytes:
    return content if isinstance(content, bytes) else content.encode("utf-8")


def _content_preview(content: str | bytes) -> str:
    if isinstance(content, bytes):
        return f"（二进制文件，{len(content)} 字节，未返回文本内容）"
    suffix = "\n... (内容过长，已截断)" if len(content) > 2000 else ""
    return content[:2000] + suffix


# 按路径发文件的原始字节上限：超限明确拒绝，绝不静默截断。
_SEND_MAX_BYTES = 20 * 1024 * 1024


async def read_workspace_file(
    path: str, *, reject_prefix: str = "拒绝"
) -> tuple[str | bytes, str, str | None]:
    """读取工作区原始字节，返回 ``(内容, 文件名, 错误原因)``；成功时错误为 None。

    两个技能（``send_workspace_file`` / ``send_markdown_file`` 的 path 分支）
    共用这一份实现，避免"穿越判定只在一个入口生效"这类分叉。文本保留为 str，
    二进制保留为 bytes，后续 base64 不做 UTF-8 重编码。
    """
    from agentcore.workspace.fs import WorkspaceFS, _looks_binary
    from agentcore.workspace.utils import workspace_root

    fs = WorkspaceFS(workspace_root())
    try:
        target = fs.resolve(path)
        if not target.is_file():
            return "", "", f"文件不存在：{path}"
        data = await fs.read_bytes(path, max_bytes=_SEND_MAX_BYTES)
    except ValueError as e:
        return "", "", f"{reject_prefix}：{e}"
    except FileNotFoundError:
        return "", "", f"文件不存在：{path}"
    except Exception:
        logger.exception("workspace file read failed: %s", path)
        return "", "", "读取失败，请稍后再试"
    if _looks_binary(data):
        return data, (target.name or "file.bin"), None
    try:
        return data.decode("utf-8"), (target.name or "file.txt"), None
    except UnicodeDecodeError:
        return data, (target.name or "file.bin"), None


async def _napcat_upload_private_file(
    user_id: str, content: str | bytes, filename: str
) -> str:
    """通过协议端 HTTP API 上传私聊文件。"""
    if not NAPCAT_HTTP_URL:
        raise RuntimeError("NAPCAT_HTTP_URL not configured")

    raw = _content_bytes(content)
    encoded = base64.b64encode(raw).decode("ascii")
    payload = {
        "user_id": _safe_user_id(user_id),
        "file": f"base64://{encoded}",
        "name": _safe_filename(filename),
    }
    headers = {"Content-Type": "application/json"}
    if NAPCAT_HTTP_TOKEN:
        headers["Authorization"] = f"Bearer {NAPCAT_HTTP_TOKEN}"

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            f"{NAPCAT_HTTP_URL}/upload_private_file",
            json=payload,
            headers=headers,
        )
        resp.raise_for_status()
        try:
            data = resp.json()
        except Exception:
            return (
                f"{FILE_SEND_UNCERTAIN_PREFIX} 协议端上传结果未确认："
                "HTTP 成功但响应不是有效 JSON，不重发"
            )
        if not isinstance(data, dict):
            return (
                f"{FILE_SEND_UNCERTAIN_PREFIX} 协议端上传结果未确认："
                "HTTP 成功但响应结构异常，不重发"
            )
        if str(data.get("status")) == "ok" or data.get("message_id"):
            # 协议端会把这条文件消息作为「收到」事件回传（见 outbound_files），
            # 登记 file_id（精确）/ 文件名+大小（兜底）让适配层认得它的回声
            inner = data.get("data")
            if not isinstance(inner, dict):
                inner = {}
            note_sent_file(
                user_id,
                file_id=str(inner.get("file_id") or data.get("file_id") or ""),
                name=_safe_filename(filename),
                size=len(raw),
            )
            return f"{FILE_SEND_OK_PREFIX} 文件 {_safe_filename(filename)} 已通过协议端 HTTP 发送"
        return f"协议端 返回异常：{data}"


async def _send_group_file(
    group_id: str,
    content: str | bytes,
    filename: str,
    *,
    bot=None,
) -> str:
    """群文件投递：OneBot ``upload_group_file``（base64:// 承载，免落盘）。

    三态返回（与 outbound._send_file 同一套纪律）：
    - OK：上传成功
    - UNCERTAIN（超时/断连）：文件可能已上传，**绝不重发**（M6）
    - 确定失败：**不降级私发**，返回原因由上层转告——用户明示要文件时静默改成
      私发会把文件送到错误的地方（线上复现：群里要文件 → 私聊收到 → 还自触发了对话）
    """
    try:
        gid = _safe_group_id(group_id)
    except ValueError as e:
        return f"Error: {e}"
    if get_driver is None:
        return "Error: no bot connected"
    try:
        if bot is None:
            driver = get_driver()
            if not driver.bots:
                return "Error: no bot connected"
            bot = list(driver.bots.values())[0]
        encoded = base64.b64encode(_content_bytes(content)).decode("ascii")
        await bot.upload_group_file(
            group_id=gid, file=f"base64://{encoded}", name=_safe_filename(filename)
        )
        return f"{FILE_SEND_OK_PREFIX} 文件 {_safe_filename(filename)} 已发送到群聊"
    except Exception as e:
        if is_uncertain_send_error(e):
            logger.error(
                "群文件上传结果未确认（可能已发送，不再重发）：group=%s err=%s",
                gid,
                e,
                exc_info=True,
            )
            return f"{FILE_SEND_UNCERTAIN_PREFIX} 群文件上传结果未确认：{e}"
        logger.warning(
            "群文件上传失败（不降级私发，如实告知）：group=%s err=%s",
            gid,
            e,
            exc_info=True,
        )
        return (
            f"群文件发送失败：{e}"
            "（部分群仅管理员可上传文件；内容仍在对话中，可直接查看）"
        )


async def send_markdown_file(
    user_id: str,
    content: str | bytes,
    filename: str = "report.md",
    *,
    group_id: str | None = None,
    bot=None,
) -> str:
    """将 markdown 内容作为文件发送：``group_id`` 非空 → 群文件，否则私聊文件。

    - 私聊：协议端 HTTP API 优先，降级为 OneBot ``base64://`` file 段
    - 群聊：OneBot ``upload_group_file``；确定失败时**不降级私发**（见 _send_group_file）

    ``bot`` 可选：多账号部署时由调用方指定**触发本次回复的 bot**。缺省（技能调用）
    才回落到 ``driver.bots`` 里的第一个账号——否则用户会从 A 号收到文件、B 号收到正文。
    """
    if group_id:
        return await _send_group_file(group_id, content, filename, bot=bot)

    if NAPCAT_HTTP_URL:
        try:
            return await _napcat_upload_private_file(user_id, content, filename)
        except Exception as e:
            if is_uncertain_send_error(e):
                # 请求可能已经送达：既不能改用 OneBot 再发一遍（重复），
                # 也不能让上层把返回值当成普通失败去降级重发全文
                logger.error(
                    "协议端 HTTP 上传结果未确认（可能已发送，不再重发）：%s",
                    e,
                    exc_info=True,
                )
                return f"{FILE_SEND_UNCERTAIN_PREFIX} 协议端 上传结果未确认：{e}"
            logger.warning("协议端 HTTP upload failed: %s", e, exc_info=True)

    if get_driver is None or MessageSegment is None:
        return f"[文件发送失败，返回文本内容]\n{_content_preview(content)}"

    try:
        if bot is None:
            driver = get_driver()
            if not driver.bots:
                return "Error: no bot connected"
            bot = list(driver.bots.values())[0]

        encoded = base64.b64encode(_content_bytes(content)).decode("ascii")
        file_segment = MessageSegment(
            type="file",
            data={"file": f"base64://{encoded}", "name": _safe_filename(filename)},
        )

        await bot.send_private_msg(user_id=_safe_user_id(user_id), message=file_segment)
        note_sent_file(
            user_id,
            name=_safe_filename(filename),
            size=len(_content_bytes(content)),
        )
        return f"{FILE_SEND_OK_PREFIX} 文件 {_safe_filename(filename)} 已发送"
    except Exception as e:
        if is_uncertain_send_error(e):
            # M6：私聊路径此前把「可能已送达」压成普通失败串，上层于是降级重发全文
            logger.error(
                "私聊文件发送结果未确认（可能已发送，不再重发）：%s", e, exc_info=True
            )
            return f"{FILE_SEND_UNCERTAIN_PREFIX} 私聊文件发送结果未确认：{e}"
        logger.warning("send file failed: %s", e, exc_info=True)
        return f"[文件发送失败，返回文本内容]\n{_content_preview(content)}"


def register_file_skills(registry: SkillRegistry) -> None:
    """注册文件相关 skill。"""

    @registry.register(
        "send_markdown_file",
        "发送文件。两种用法二选一：给 `path` = 把**服务器工作区里的那个文件**原样发出去"
        "（服务端直读原始字节、不经过你；文本/二进制均可，单文件上限 20MiB，超限拒绝；"
        "用户说「把 xxx 发我」就用这个）；"
        "给 `content` = 把你写好的文本存成文件发出去（用户说「整理成 md 发我」用这个）。"
        "群聊中自动上传群文件（无上传权限时会失败并如实告知，不会改成私发）。",
        {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "工作区内的文件路径（给了它就发这个文件，忽略 content）",
                },
                "content": {
                    "type": "string",
                    "description": "要发送的完整 markdown 内容（与 path 二选一）",
                },
                "filename": {
                    "type": "string",
                    "description": "文件名；给 path 时可省略（默认取原文件名）",
                },
            },
        },
        permission="public",
        platforms=frozenset({"qq"}),
    )
    async def send_markdown_file_skill(
        content: str | bytes = "",
        path: str = "",
        filename: str = "",
        user_id: str = "",
        group_id: str = "",
        delivery_user_id: str = "",
        delivery_group_id: str = "",
        delivery_targets: list[str] | None = None,
    ) -> str:
        if not user_id:
            return "Error: missing user_id"
        if path:
            # B1（REVIEW 2026-11-02）：path 分支读的是**服务器工作区文件**（含 0600 的
            # 日志/备份清单/.env 派生物），而本技能注册为 permission="public"——任意
            # 用户都能让 bot 原样回传。鉴权必须用轮次身份，不能用投递目标覆盖：
            # 否则非 trusted cron 只要把私聊目标设成超管 QQ 就能绕过 path 权限。
            if not is_superuser(user_id):
                return "无权限：仅管理员可发送服务器工作区里的文件。"
            # 服务端直读原始字节：不走 fs_read 的文本清洗/截断，空文件也可发送。
            content, name, err = await read_workspace_file(path)
            if err is not None:
                return f"Error: {err}"
            filename = filename or name
        elif not content:
            return (
                "Error: 既没有 content 也没有 path。发服务器上的文件请给 path，"
                "发文本请给 content。"
            )
        if not filename:
            filename = "report.md"
        if delivery_targets is not None:
            return await send_markdown_file_to_targets(
                user_id, content, filename, delivery_targets
            )
        # 无人值守轮次（agent_turn）：轮次身份是伪用户 cron:<job_id>，不能当
        # 投递目标——产物投到 job.to 解析出的目标会话（agentcore/scheduler/
        # agent_turn.py 写入 context，registry 按参数名注入）。
        if delivery_user_id or delivery_group_id:
            target = (
                f"group:{delivery_group_id}"
                if delivery_group_id
                else f"private:{delivery_user_id}"
            )
            try:
                split_delivery_target(target)
            except ValueError as e:
                return f"Error: {e}"
            if not delivery_allowed(target):
                record_delivery(target, "blocked", "target_revoked")
                return f"{FILE_SEND_FAILED_PREFIX} 目标已撤销"
            user_id, group_id = delivery_user_id, delivery_group_id
            result = await send_markdown_file(
                user_id, content, filename, group_id=group_id or None
            )
            state = _file_result_state(result)
            record_delivery(
                target,
                state,
                ""
                if state == "sent"
                else "delivery_uncertain"
                if state == "uncertain"
                else "delivery_failed",
            )
            return result
        return await send_markdown_file(
            user_id, content, filename, group_id=group_id or None
        )
