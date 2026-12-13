"""轻量 Markdown / Obsidian 解析（只做文字卡片需要的子集，不依赖 Pillow）。

这里不追求完整 CommonMark：目标是把聊天里常见的 Markdown 与 Obsidian
笔记语法拆成可绘制的块和行内样式。解析失败或语法不完整时一律退回普通
文本，绝不让渲染器因为一行怪字符整体失败。

支持：
- 块：标题、段落、无序/有序列表、任务列表、引用、代码围栏、分隔线、
  Obsidian callout、表格（表格仍交给 ``table.py`` 渲染）。
- 行内：粗体、斜体、粗斜体、删除线、高亮、行内代码、链接、wiki 链接、
  标签、转义。
- Obsidian：YAML frontmatter 与 ``%% 注释 %%`` 隐藏；``![[图片]]`` 显示
  为占位文本（不读本地文件）；``[[笔记|别名]]`` 显示别名；``#标签`` 着色。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = [
    "Span",
    "preprocess",
    "parse_inline",
    "plain_text",
    "has_style",
    "strip_markdown",
    "parse_list_item",
    "parse_callout_header",
    "is_rule",
    "is_fence",
]


@dataclass(frozen=True)
class Span:
    """一段同一样式的行内文本。"""

    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False
    strike: bool = False
    highlight: bool = False
    link: bool = False
    tag: bool = False


_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\n.*?\n---[ \t]*(?:\n|$)", re.S)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_OBSIDIAN_COMMENT_RE = re.compile(r"%%.*?%%", re.S)
_IMAGE_EMBED_RE = re.compile(r"!\[\[([^\]|]+)(?:\|[^\]]*)?\]\]")
_NOTE_EMBED_RE = re.compile(r"!\[\[([^\]]+)\]\]")
_IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".avif")

_IMAGE_LINK_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_WIKI_RE = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")
# 未闭合 `[[` 会让正则从每个 `[` 起重扫剩余全文（O(n²)）。只在实际可能成为
# wiki 链接的位置尝试，并把单次查找限制在固定窗口；超长链接按普通文本保留。
_MAX_WIKI_LINK_CHARS = 4096
_TAG_RE = re.compile(r"(?<![\w#])#([\w\u4e00-\u9fff/-]+)")
_FENCE_RE = re.compile(r"^[ \t]*(```+|~~~+)[ \t]*([\w.+-]*)[ \t]*$")
_LIST_RE = re.compile(r"^([ \t]*)([-*+]|\d+[.)])[ \t]+(.*)$")
_TASK_RE = re.compile(r"^\[([ xX])\][ \t]+(.*)$")
_HR_RE = re.compile(r"^[ \t]{0,3}((?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$")
_CALLOUT_RE = re.compile(r"^\[!([A-Za-z][\w-]*)\][+-]?[ \t]*(.*)$")


def preprocess(text: str) -> str:
    """隐藏 Obsidian 元数据，并把嵌入语法降级成可读占位。"""
    t = text or ""
    if t.startswith("---"):
        t = _FRONTMATTER_RE.sub("", t, count=1)
    t = _HTML_COMMENT_RE.sub("", t)
    t = _OBSIDIAN_COMMENT_RE.sub("", t)
    t = _IMAGE_EMBED_RE.sub(_replace_embed, t)
    t = _NOTE_EMBED_RE.sub(lambda m: f"[[{m.group(1)}]]", t)
    return t


def _replace_embed(matched: re.Match[str]) -> str:
    target = matched.group(1).strip()
    if target.lower().endswith(_IMAGE_EXT):
        return f"🖼 {target}"
    return f"[[{target}]]"


def parse_inline(text: str) -> tuple[Span, ...]:
    """把一行文本拆成带样式的 span；不完整的标记按普通字符保留。"""
    spans: list[Span] = []
    bold = italic = strike = highlight = False
    buf: list[str] = []

    def flush() -> None:
        if not buf:
            return
        value = "".join(buf)
        buf.clear()
        if spans and _same_style(spans[-1], bold, italic, strike, highlight):
            spans[-1] = Span(
                spans[-1].text + value,
                bold=bold,
                italic=italic,
                strike=strike,
                highlight=highlight,
            )
        else:
            spans.append(
                Span(
                    value,
                    bold=bold,
                    italic=italic,
                    strike=strike,
                    highlight=highlight,
                )
            )

    i = 0
    n = len(text)
    # 收尾符位置一次扫描缓存；未闭合 `[[` 不再从每个 `[` 起重扫全文。
    wiki_closes = (
        [m.start() for m in re.finditer(r"\]\]", text)] if "[[" in text else []
    )
    close_index = 0
    while i < n:
        ch = text[i]

        if ch == "\\" and i + 1 < n:
            buf.append(text[i + 1])
            i += 2
            continue

        if ch == "`":
            end = text.find("`", i + 1)
            if end > i + 1:
                flush()
                spans.append(Span(text[i + 1 : end], code=True))
                i = end + 1
                continue
            buf.append(ch)
            i += 1
            continue

        matched = _IMAGE_LINK_RE.match(text, i)
        if matched:
            flush()
            label = (matched.group(1) or "").strip() or "图片"
            spans.append(Span(f"🖼 {label}", link=True))
            i = matched.end()
            continue

        # `_LINK_RE` 的 `[^\]]+` 也会在 `[[` 连串上每字符重扫；wiki 已单独处理。
        matched = None if text.startswith("[[", i) else _LINK_RE.match(text, i)
        if matched:
            flush()
            spans.append(Span(matched.group(1), link=True))
            i = matched.end()
            continue

        matched = None
        if text.startswith("[[", i):
            while close_index < len(wiki_closes) and wiki_closes[close_index] <= i + 1:
                close_index += 1
            if close_index < len(wiki_closes):
                close = wiki_closes[close_index]
                if close < i + 2 + _MAX_WIKI_LINK_CHARS:
                    matched = _WIKI_RE.match(text, i, close + 2)
        if matched:
            flush()
            label = (matched.group(2) or matched.group(1)).strip()
            spans.append(Span(label, link=True))
            i = matched.end()
            continue

        matched = _TAG_RE.match(text, i)
        if matched:
            flush()
            spans.append(Span("#" + matched.group(1), tag=True))
            i = matched.end()
            continue

        if text.startswith("***", i) or text.startswith("___", i):
            token = text[i : i + 3]
            if _emphasis_ok(text, i, token) and (
                _has_closing(text, i, token) or bold or italic
            ):
                flush()
                bold = not bold
                italic = not italic
                i += 3
                continue
            buf.append(token)
            i += 3
            continue
        if text.startswith("**", i) or text.startswith("__", i):
            token = text[i : i + 2]
            if _emphasis_ok(text, i, token) and (_has_closing(text, i, token) or bold):
                flush()
                bold = not bold
                i += 2
                continue
            buf.append(token)
            i += 2
            continue
        if ch in "*_":
            if _emphasis_ok(text, i, ch) and (_has_closing(text, i, ch) or italic):
                flush()
                italic = not italic
                i += 1
                continue
            buf.append(ch)
            i += 1
            continue

        if text.startswith("~~", i):
            if _has_closing(text, i, "~~") or strike:
                flush()
                strike = not strike
                i += 2
                continue
            buf.append("~~")
            i += 2
            continue
        if text.startswith("==", i):
            if _has_closing(text, i, "==") or highlight:
                flush()
                highlight = not highlight
                i += 2
                continue
            buf.append("==")
            i += 2
            continue

        buf.append(ch)
        i += 1

    flush()
    return tuple(spans)


def _same_style(
    span: Span, bold: bool, italic: bool, strike: bool, highlight: bool
) -> bool:
    return (
        span.bold == bold
        and span.italic == italic
        and span.strike == strike
        and span.highlight == highlight
        and not span.code
        and not span.link
        and not span.tag
    )


def _emphasis_ok(text: str, i: int, token: str) -> bool:
    """``_`` 在 snake_case 中不当作强调；``*`` 不受此限制。

    收尾标记（``**bold**`` 末尾的 ``**``）后面通常是行尾，不能因此拒绝；
    只挡两侧都是字母数字的 ``snake_case`` 形态。
    """
    if token[0] != "_":
        return True
    prev = text[i - 1] if i > 0 else ""
    after = text[i + len(token)] if i + len(token) < len(text) else ""
    return not (prev.isalnum() and after.isalnum())


def _has_closing(text: str, i: int, token: str) -> bool:
    """在当前位置之后找未被反斜杠转义的收尾标记。"""
    pos = text.find(token, i + len(token))
    while pos != -1:
        backslashes = 0
        j = pos - 1
        while j >= 0 and text[j] == "\\":
            backslashes += 1
            j -= 1
        if backslashes % 2 == 0:
            return True
        pos = text.find(token, pos + 1)
    return False


def plain_text(spans: tuple[Span, ...] | list[Span]) -> str:
    return "".join(span.text for span in spans)


def has_style(spans: tuple[Span, ...] | list[Span]) -> bool:
    return any(
        span.bold
        or span.italic
        or span.code
        or span.strike
        or span.highlight
        or span.link
        or span.tag
        for span in spans
    )


def strip_markdown(text: str) -> str:
    return plain_text(parse_inline(text))


def parse_list_item(line: str) -> tuple[int, str, bool | None, str] | None:
    """返回 ``(缩进层级, 标记, 是否勾选, 内容)``；不是列表行返回 None。"""
    matched = _LIST_RE.match(line)
    if not matched:
        return None
    indent = len(matched.group(1).replace("\t", "    ")) // 2
    marker = matched.group(2)
    content = matched.group(3)
    checked: bool | None = None
    task = _TASK_RE.match(content)
    if task:
        checked = task.group(1).lower() == "x"
        content = task.group(2)
    return indent, marker, checked, content


def parse_callout_header(text: str) -> tuple[str, str] | None:
    matched = _CALLOUT_RE.match(text.strip())
    if not matched:
        return None
    return matched.group(1).lower(), matched.group(2).strip()


def is_rule(line: str) -> bool:
    return bool(_HR_RE.fullmatch(line.strip()))


def is_fence(line: str) -> tuple[str, str] | None:
    matched = _FENCE_RE.match(line)
    if not matched:
        return None
    return matched.group(1), matched.group(2).lower()
