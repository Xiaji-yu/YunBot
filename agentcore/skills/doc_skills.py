"""文档读取 skill：doc_list / doc_read。

模型看到适配层注入的「本会话最近文件」提示后，按需调用本工具；不自动把
正文塞进每轮上下文。正文一律过 safety 围栏——PDF 里的文字可能是任意用户
上传的不可信内容。
"""

from __future__ import annotations

import re

from agentcore.docs import config, digest, quota, store
from agentcore.safety import fence_untrusted
from agentcore.skills.registry import SkillRegistry
from agentcore.tz import fmt_ts
from agentcore.workspace.utils import is_superuser

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")


def _clean_name(name: str, limit: int = 60) -> str:
    text = _CONTROL_RE.sub(" ", name or "").strip()
    return text[:limit] if text else "未命名"


def _who(entry: store.DocEntry) -> str:
    return _clean_name(entry.uploader_name or entry.uploader or "未知", 20)


def _line(index: int, entry: store.DocEntry) -> str:
    pages = f"{entry.pages} 页" if entry.pages else "1 份"
    state = "" if entry.state == "ok" else f"（{entry.reason or entry.state}）"
    return (
        f"{index}) {_clean_name(entry.name)}｜{pages}｜上传者：{_who(entry)}"
        f"｜{fmt_ts(entry.created_at)}{state}"
    )


def _deny_private(user_id: str | None, group_id: str | None, skill: str) -> str | None:
    """私聊只给 superuser；群聊按方案对所有人开放（受每群配额限制）。"""
    if group_id:
        return None
    if is_superuser(user_id or ""):
        return None
    return f"Error: unknown skill {skill}"


def register_doc_skills(registry: SkillRegistry) -> None:
    if not config.enabled():
        return

    @registry.register(
        "doc_list",
        "列出本会话最近上传的 PDF / 文本文件（7 天内），含序号、文件名、"
        "上传者、页数与时间。不确定用户说的是哪份文件时先调用它。",
        {"type": "object", "properties": {}, "required": []},
        permission="public",
    )
    async def doc_list_skill(
        user_id: str | None = None, group_id: str | None = None
    ) -> str:
        denied = _deny_private(user_id, group_id, "doc_list")
        if denied:
            return denied
        scope = config.scope_key(user_id or "", group_id)
        rows = store.recent(scope, config.recent_limit())
        if not rows:
            return "本会话最近 7 天没有上传过可读文档。"
        return "本会话最近上传的文档（1 = 最新）：\n" + "\n".join(
            _line(i, e) for i, e in enumerate(rows, 1)
        )

    @registry.register(
        "doc_read",
        "读取本会话最近上传的 PDF / 纯文本文件内容，用于总结、分析或回答"
        "其中细节。默认读最新一份；长文档会自动压缩，可用页码读指定范围。",
        {
            "type": "object",
            "properties": {
                "file": {
                    "type": "string",
                    "description": "文件名、序号（1 = 最新）或 id 前缀；默认 1",
                },
                "start_page": {
                    "type": "integer",
                    "description": "起始页（从 1 开始），可省略",
                },
                "end_page": {
                    "type": "integer",
                    "description": "结束页（包含），可省略；只给起始页时读 20 页",
                },
            },
            "required": [],
        },
        permission="public",
    )
    async def doc_read_skill(
        file: str = "1",
        start_page: int | None = None,
        end_page: int | None = None,
        user_id: str | None = None,
        group_id: str | None = None,
    ) -> str:
        denied = _deny_private(user_id, group_id, "doc_read")
        if denied:
            return denied
        scope = config.scope_key(user_id or "", group_id)

        if group_id:
            allowed, used = quota.check(group_id, config.group_daily())
            if not allowed:
                return (
                    f"本群今天的文档解析次数已用完（{used}/{config.group_daily()} 次），"
                    "明天再试或让管理员调整上限。"
                )

        entry = store.find(scope, file)
        if entry is None:
            rows = store.recent(scope, config.recent_limit())
            if not rows:
                return "本会话最近 7 天没有上传过文档；请先发一份 PDF 或文本文件。"
            return "没找到这份文件，本会话最近的有：\n" + "\n".join(
                _line(i, e) for i, e in enumerate(rows, 1)
            )
        if entry.state != "ok":
            return (
                f"「{_clean_name(entry.name)}」暂不可读：{entry.reason or entry.state}"
            )

        pages = store.read_pages(entry)
        if not pages:
            return f"「{_clean_name(entry.name)}」的正文缓存缺失，请重新发送该文件。"

        total = len(pages)
        start = max(1, int(start_page or 1))
        if end_page is None:
            end = min(total, start + 19) if start_page is not None else total
        else:
            end = min(total, int(end_page))
        if start > total or start > end:
            return f"页码范围无效：该文件共 {total} 页。"
        selected = pages[start - 1 : end]

        body, truncated = digest.compress(selected, config.max_chars())
        if not body.strip():
            return f"「{_clean_name(entry.name)}」第 {start}-{end} 页没有可读文本。"

        if group_id:
            quota.consume(group_id)

        meta = (
            f"【文件：{_clean_name(entry.name)}｜第 {start}-{end} 页，共 {total} 页"
            f"｜上传者：{_who(entry)}】"
        )
        if truncated:
            meta += "（长文档已压缩，可用 start_page/end_page 读原文）"
        return f"{meta}\n{fence_untrusted('文档内容', body, '用户上传的文件')}"
