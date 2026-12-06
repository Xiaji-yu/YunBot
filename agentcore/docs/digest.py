"""长文档的本地压缩（不调 LLM）。

方案定的是「本地规则先压缩，再一次 LLM 汇总」：本模块只做抽取式压缩——
去页眉页脚、去空白、保留标题候选与每页开头，把正文压进预算；真正的摘要
由模型在当轮生成（一次调用）。用户可以再按页码读原文补细节。
"""

from __future__ import annotations

import math
import re

from .config import max_chars

_MULTI_SPACE = re.compile(r"[ \t\u3000]{3,}")
_TITLE_MAX = 40
_TITLE_MIN = 4
_MAX_TITLES = 40
_PER_PAGE_FLOOR = 300


def _strip_repeated_margins(page_texts: list[str]) -> list[str]:
    """去掉跨页重复的页眉/页脚行（期刊论文、教材常见）。

    只在页数 ≥ 3 时判断：统计每页第一条/最后一条非空行的出现次数，出现于
    60% 以上页面的短行视为页眉页脚。页数少时误删正文的风险大于收益。
    """
    if len(page_texts) < 3:
        return page_texts
    firsts: dict[str, int] = {}
    lasts: dict[str, int] = {}
    for text in page_texts:
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if not lines:
            continue
        firsts[lines[0]] = firsts.get(lines[0], 0) + 1
        lasts[lines[-1]] = lasts.get(lines[-1], 0) + 1
    threshold = max(2, math.ceil(len(page_texts) * 0.6))
    drop = {
        line
        for line, count in {**firsts, **lasts}.items()
        if count >= threshold and len(line) <= 80
    }
    if not drop:
        return page_texts
    cleaned = []
    for text in page_texts:
        lines = text.splitlines()
        while lines and lines[0].strip() in drop:
            lines.pop(0)
        while lines and lines[-1].strip() in drop:
            lines.pop()
        cleaned.append("\n".join(lines))
    return cleaned


def _normalize(text: str) -> str:
    lines = []
    blank = False
    for raw in text.splitlines():
        line = _MULTI_SPACE.sub("  ", raw.strip())
        if not line:
            if blank:
                continue
            blank = True
            lines.append("")
            continue
        blank = False
        lines.append(line)
    return "\n".join(lines).strip()


def _truncate(text: str, limit: int) -> str:
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    idx = max(cut.rfind("\n"), cut.rfind("。"), cut.rfind("！"), cut.rfind("？"))
    if idx > int(limit * 0.6):
        cut = cut[: idx + 1]
    return cut.rstrip() + "\n（…后文已截断）"


def _title_candidates(page_texts: list[str]) -> list[str]:
    """每页里像标题的短行（无句读、长度适中），去重保序。"""
    out: list[str] = []
    seen: set[str] = set()
    for text in page_texts:
        for line in text.splitlines():
            s = line.strip()
            if not (_TITLE_MIN <= len(s) <= _TITLE_MAX):
                continue
            if any(p in s for p in "。！？；，,"):
                continue
            if s in seen:
                continue
            seen.add(s)
            out.append(s)
            if len(out) >= _MAX_TITLES:
                return out
    return out


def compress(page_texts: list[str], budget: int | None = None) -> tuple[str, bool]:
    """返回 (压缩后正文, 是否做了截断)。

    ``page_texts`` 逐页文本；``budget`` 缺省取 AGENT_DOC_MAX_CHARS。
    """
    limit = budget or max_chars()
    pages = [_normalize(t) for t in _strip_repeated_margins(page_texts)]
    pages = [p for p in pages if p]
    if not pages:
        return "", False

    full = "\n\n".join(pages)
    if len(full) <= limit:
        return full, False

    titles = _title_candidates(pages)
    title_block = ""
    if titles:
        head = "\n".join(f"- {t}" for t in titles)
        title_block = _truncate("【目录/标题候选】\n" + head, int(limit * 0.25))
        title_block += "\n\n"

    body_budget = max(0, limit - len(title_block) - 40)
    per_page = body_budget // len(pages)
    body_parts: list[str] = []
    if per_page >= _PER_PAGE_FLOOR:
        for i, text in enumerate(pages, 1):
            body_parts.append(f"[第 {i} 页]\n{_truncate(text, per_page)}")
    else:
        # 页数太多，逐页截断会只剩碎片：改为均匀抽样整页
        step = max(1, math.ceil(_PER_PAGE_FLOOR * len(pages) / max(1, body_budget)))
        for i in range(0, len(pages), step):
            body_parts.append(
                f"[第 {i + 1} 页]\n{_truncate(pages[i], _PER_PAGE_FLOOR)}"
            )
    body = "\n\n".join(body_parts)
    note = f"\n\n（长文档已本地压缩：原 {len(full)} 字，本次提供 {len(title_block) + len(body)} 字；可指定页码读原文）"
    return (title_block + body + note)[: limit + 200], True
