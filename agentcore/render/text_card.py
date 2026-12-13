"""通用文字卡片渲染：把纯文本 / 歌词 / 长文渲染成项目风格长图（PNG 出）。

与 ``overview.py`` / ``rank.py`` / ``review.py`` 共用 ``style.py`` 的绘制语言：
纸色底、1px 墨线直角面板、45° 斜纹、黑白状态表达（与 ``/agent-web`` CSS 对应）。

    页眉：项目标记 + 名称 / 右侧时间
    标题（可选）
    正文面板：CJK 贪心换行，左侧 3px 墨条
    页脚：来源说明 / 字数或「已截断」

**门禁**（防止一段三万字把 Pillow 拖死——同步渲染无法被超时取消）：

- 输入超过 ``MAX_TEXT_CHARS_SOFT``：按行截断，``truncated=True`` / ``reason="too_long"``
- 画布超过 ``MAX_IMAGE_HEIGHT``：按行截断，``truncated=True`` / ``reason="too_large"``
- 无中文字体 / 空内容 / 绘制异常：``png=None`` + 明确 ``reason``，调用方降级文本

**表格增强**：自动识别 Markdown 表格与「两列以上空格分隔」的纯文本表格，
按固定列宽绘制；其余 Markdown/HTML 仍按纯文本处理。不执行任何内容、不联网。
缺字形的 emoji 由字体渲染成方框（与其它渲染图一致），调用方不要据此判断内容丢失。

纯绘制模块：不 import nonebot、不碰网络。
"""

from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass, replace

from PIL import Image, ImageDraw, ImageFont

from agentcore import tz
from agentcore.render import markdown as md
from agentcore.render.branding import draw_brand_label
from agentcore.render.fonts import _covers as _font_covers
from agentcore.render.fonts import ensure_font_probed, font_for
from agentcore.render.fonts import font as _font
from agentcore.render.style import (
    INK,
    INK_SOFT,
    MUTED,
    PAPER,
    PAPER_2,
    font_scale,
    hatch,
    scale_px,
)
from agentcore.render.table import (
    _SEP_LINE,
    _TABLE_LINE,
    compact_key_value_table,
    render_table_png,
    split_pipe_cells,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------- 门禁
MAX_TEXT_CHARS_SOFT = 6000  # 单张图完整渲染的软上限（约 60–80 行）
MAX_TEXT_CHARS_HARD = 12000  # skill 入口硬上限：超过直接拒绝，提示摘要/分段
MAX_IMAGE_HEIGHT = 4000  # 画布高度上限（手机长图可读范围）
MAX_PIXELS = 8_000_000  # 兜底：900×4000 远低于此，防未来改宽后失控

# ---------------------------------------------------------------- 画布与排版
# 字号倍率来自 AGENT_RENDER_FONT_SCALE（1.0 / 1.25 / 1.5）。在 import 期算成
# 常量：渲染线程直接读固定值，不存在运行中改常量与并发渲染竞争的问题。画布宽
# 度 W 与 MAX_* 门禁不缩放——放大字号只让图更高，不产生超宽图。
_SCALE = font_scale()

W = 900
PAD = scale_px(32, _SCALE)
GAP = scale_px(14, _SCALE)
HEADER_H = scale_px(26, _SCALE)
TITLE_SIZE = scale_px(30, _SCALE)
TITLE_LINE_H = scale_px(44, _SCALE)
HEADING_SIZE = scale_px(24, _SCALE)
HEADING_LINE_H = scale_px(38, _SCALE)
BODY_SIZE = scale_px(19, _SCALE)
BODY_LINE_H = scale_px(32, _SCALE)
BODY_PAD_X = scale_px(24, _SCALE)
BODY_PAD_Y = scale_px(22, _SCALE)
FOOT_SIZE = scale_px(13, _SCALE)
FOOT_LINE_H = scale_px(18, _SCALE)
TABLE_GAP = scale_px(10, _SCALE)
LIST_INDENT = scale_px(18, _SCALE)
CODE_SIZE = scale_px(16, _SCALE)
CODE_LINE_H = scale_px(26, _SCALE)
QUOTE_PAD = scale_px(10, _SCALE)
CALLOUT_TITLE_H = BODY_LINE_H
CALLOUT_PAD = scale_px(8, _SCALE)
_MAX_PLAIN_COLS = 8

_CONTROL_RE = re.compile(r"[\x00-\x08\x0e-\x1f\x7f]")
_PLAIN_COLUMNS = re.compile(r" {2,}")
_TABLE_SEPARATOR_CELL = re.compile(r"^:?-{2,}:?$")
_HEADING_RE = re.compile(r"^#{1,6}\s+(.*)$")

# 斜体必须选真正的 italic 字面；Pillow 不会把常规字体自动变成斜体。
# 与 fonts.py 的常规/粗体链分离，避免改变既有正文回落行为。
_ITALIC_CANDIDATES = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Italic.ttc",
    "/usr/share/fonts/opentype/noto/NotoSerifCJK-Italic.ttc",
    "/usr/share/fonts/truetype/noto/NotoSans-Italic.ttf",
    "/usr/share/fonts/opentype/urw-base35/NimbusMonoPS-Italic.otf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Oblique.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansOblique.ttf",
)
_italic_font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}
_italic_unsupported_warned = False


def _font_for_span(text: str, size: int, *, bold: bool, italic: bool):
    """按 span 的字重/字斜选字体；无斜体字面时明确告警并回落常规字体。"""
    global _italic_unsupported_warned
    regular = font_for(text, size, bold=bold)
    if not italic:
        return regular
    for path in _ITALIC_CANDIDATES:
        key = (path, size)
        loaded = _italic_font_cache.get(key)
        if loaded is None:
            try:
                loaded = ImageFont.truetype(path, size)
            except OSError:
                continue
            _italic_font_cache[key] = loaded
        if _font_covers(path, text):
            return loaded
    if not _italic_unsupported_warned:
        logger.warning("text card: 当前字体链无斜体字面，斜体文本按常规字体渲染")
        _italic_unsupported_warned = True
    return regular


@dataclass(frozen=True)
class HeadingBlock:
    text: str


@dataclass(frozen=True)
class StyledLine:
    """一行带样式的文字；prefix 只画在第一行（列表/任务项）。"""

    spans: tuple[md.Span, ...]
    indent: int = 0
    prefix: str = ""
    kind: str = "text"
    size: int = BODY_SIZE
    line_h: int = BODY_LINE_H


@dataclass(frozen=True)
class StyledBlock:
    """段落、列表、引用、代码块或 callout。"""

    kind: str
    lines: tuple[StyledLine, ...]
    title: str = ""

    @property
    def height(self) -> int:
        if self.kind == "code":
            return len(self.lines) * CODE_LINE_H + 16
        if self.kind == "quote":
            return len(self.lines) * BODY_LINE_H + QUOTE_PAD
        if self.kind == "callout":
            title_h = CALLOUT_TITLE_H if self.title else 0
            return title_h + len(self.lines) * BODY_LINE_H + CALLOUT_PAD * 2
        return len(self.lines) * BODY_LINE_H


@dataclass(frozen=True)
class RuleBlock:
    @property
    def height(self) -> int:
        return 16


@dataclass(frozen=True)
class TextCardResult:
    """渲染结果：png 为 None 时 reason 说明降级原因。"""

    png: bytes | None
    truncated: bool = False
    reason: str = ""
    chars: int = 0


def render_text_card_png(
    body: str,
    title: str = "",
    footer: str = "",
    *,
    now: float | None = None,
) -> TextCardResult:
    """把 ``body`` 渲染成 PNG 长图；任何失败都返回空 png + reason，不抛异常。"""
    text = _clean(body)
    if not text:
        return TextCardResult(None, reason="empty")

    if not ensure_font_probed():
        return TextCardResult(None, reason="no_font")

    total_chars = len(text)
    truncated = False
    reason = ""
    if total_chars > MAX_TEXT_CHARS_SOFT:
        text = _truncate_chars(text, MAX_TEXT_CHARS_SOFT)
        truncated = True
        reason = "too_long"

    try:
        png, cut_by_height = _render(
            text,
            title.strip(),
            footer.strip(),
            now or tz.now().timestamp(),
            truncated=truncated,
        )
    except Exception:
        logger.warning("text card render failed", exc_info=True)
        return TextCardResult(None, reason="render_error", chars=total_chars)

    if cut_by_height:
        truncated = True
        reason = reason or "too_large"
    return TextCardResult(png, truncated=truncated, reason=reason, chars=total_chars)


def _clean(text: str) -> str:
    """控制字符清洗 + 统一换行；与 engine/fs 的清洗口径一致（保留 \\n）。"""
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    t = _CONTROL_RE.sub("", t).replace("\t", "    ")
    return t.strip()


def _truncate_chars(text: str, limit: int) -> str:
    """按字符截断，尽量落在最近的换行处，避免切半个词。"""
    cut = text[:limit]
    nl = cut.rfind("\n")
    if nl > limit * 0.8:
        cut = cut[:nl]
    return cut.rstrip()


def _wrap(draw: ImageDraw.ImageDraw, text: str, f, max_w: int) -> list[str]:
    """CJK 贪心换行：显式换行保留；无空格长串（URL/英文）按字符切。"""
    lines: list[str] = []
    for raw in text.split("\n"):
        if not raw:
            lines.append("")
            continue
        cur = ""
        for ch in raw:
            if cur and draw.textlength(cur + ch, font=f) > max_w:
                lines.append(cur)
                cur = ch
            else:
                cur += ch
        lines.append(cur)
    return lines or [""]


def _plain_row(line: str) -> list[str] | None:
    """把一行空格分隔表格拆成单元格；普通正文返回 None。"""
    stripped = line.strip()
    if not stripped or stripped.startswith(("·", "•", "- ", "* ")):
        return None
    cells = [c.strip() for c in _PLAIN_COLUMNS.split(stripped)]
    if not 2 <= len(cells) <= _MAX_PLAIN_COLS or any(not c for c in cells):
        return None
    return cells


def _plain_table_at(lines: list[str], start: int) -> tuple[list[list[str]], int] | None:
    """识别连续、列数一致的纯文本表格，返回 ``(行, 结束位置)``。

    模型经常用连续空格画表格，但文字卡片若按正文逐字换行，列会被折行彻底打散。
    这里只认至少两行且列数一致的块；纯散文即使出现双空格也不会误判。
    """
    first = _plain_row(lines[start])
    if first is None:
        return None
    rows = [first]
    end = start + 1
    while end < len(lines) and lines[end].strip():
        cells = _plain_row(lines[end])
        if cells is None:
            break
        if len(cells) != len(first):
            # 常见表头省略了最左侧的行名列：「7级  专三  差值」下面是
            # 「攻击力加成  +70%  +100%  +30个百分点」。补一个空表头单元格，
            # 否则表头会被当成正文孤零零留在表格上方。
            if end == start + 1 and len(cells) == len(first) + 1:
                first.insert(0, "")
            else:
                break
        rows.append(cells)
        end += 1
    if len(rows) < 2:
        return None
    rows = [
        row
        for row in rows
        if not all(_TABLE_SEPARATOR_CELL.fullmatch(cell) for cell in row)
    ]
    if len(rows) < 2 or any("|" in cell for row in rows for cell in row):
        return None
    has_number = any(any(ch.isdigit() for ch in cell) for row in rows for cell in row)
    # 两行散文常含“版本 2  已发布”这类数字；只有无数字表头 + 数值行
    # 才允许两行纯文本表格，三行以上仍按原规则识别。
    if len(rows) < 3 and (
        not has_number or any(ch.isdigit() for ch in "".join(rows[0]))
    ):
        return None
    return rows, end


def _pipe_cells(line: str) -> list[str]:
    return split_pipe_cells(line)


def _markdown_table_at(lines: list[str], start: int) -> tuple[list[str], int] | None:
    """识别 MD 表格块；模型漏写分隔行时自动补齐，避免伪表格退回正文。"""
    if not _TABLE_LINE.match(lines[start]):
        return None
    end = start
    while end < len(lines) and _TABLE_LINE.match(lines[end]):
        end += 1
    block = lines[start:end]
    if len(block) < 2:
        return None
    if _SEP_LINE.match(block[1]):
        return block, end

    # 只接受列数一致的多行管道表格；单行或列数漂移的正文仍按普通文本处理。
    width = len(_pipe_cells(block[0]))
    if width < 2 or any(len(_pipe_cells(line)) != width for line in block):
        return None
    separator = "| " + " | ".join("---" for _ in range(width)) + " |"
    return [block[0], separator, *block[1:]], end


def _table_image(markdown: str, max_w: int, max_h: int) -> Image.Image | None:
    """直接按正文面板宽度排版，避免整图二次缩放把字号压到不可读。"""
    png = render_table_png(
        compact_key_value_table(markdown, max_w),
        show_brand=False,
        embedded=True,
        max_width=max_w,
    )
    if png is None:
        return None
    with Image.open(io.BytesIO(png)) as source:
        img = source.convert("RGB")
    if img.height > max_h:
        return None
    return img


def _merge_spans(items: list[md.Span]) -> list[md.Span]:
    out: list[md.Span] = []
    for item in items:
        if not item.text:
            continue
        if out and (
            out[-1].bold == item.bold
            and out[-1].italic == item.italic
            and out[-1].code == item.code
            and out[-1].strike == item.strike
            and out[-1].highlight == item.highlight
            and out[-1].link == item.link
            and out[-1].tag == item.tag
        ):
            prev = out[-1]
            out[-1] = md.Span(
                prev.text + item.text,
                bold=prev.bold,
                italic=prev.italic,
                code=prev.code,
                strike=prev.strike,
                highlight=prev.highlight,
                link=prev.link,
                tag=prev.tag,
            )
        else:
            out.append(item)
    return out or [md.Span("")]


def _layout_spans(
    draw: ImageDraw.ImageDraw,
    spans: tuple[md.Span, ...],
    max_w: int,
    *,
    indent: int = 0,
    prefix: str = "",
    kind: str = "text",
    size: int = BODY_SIZE,
    line_h: int = BODY_LINE_H,
    cont_indent: int = 0,
) -> list[StyledLine]:
    """把带样式的行按字符宽度折行；prefix 只出现在第一行。"""
    out: list[StyledLine] = []
    current: list[md.Span] = []
    width = 0.0
    first = True
    prefix_w = draw.textlength(prefix, font=font_for(prefix, size)) if prefix else 0
    avail = max(1.0, max_w - indent - prefix_w)

    def push() -> None:
        nonlocal current, width, first, avail
        out.append(
            StyledLine(
                tuple(_merge_spans(current)),
                indent=indent if first else indent + cont_indent,
                prefix=prefix if first else "",
                kind=kind,
                size=size,
                line_h=line_h,
            )
        )
        current = []
        width = 0.0
        first = False
        avail = max(1.0, max_w - indent - cont_indent)

    for span in spans:
        if not span.text:
            continue
        font = _font_for_span(span.text, size, bold=span.bold, italic=span.italic)
        for ch in span.text:
            cw = draw.textlength(ch, font=font)
            if current and width + cw > avail:
                push()
            current.append(
                md.Span(
                    ch,
                    bold=span.bold,
                    italic=span.italic,
                    code=span.code,
                    strike=span.strike,
                    highlight=span.highlight,
                    link=span.link,
                    tag=span.tag,
                )
            )
            width += cw
    if current or not out:
        push()
    return out


def _list_block(
    lines: list[str], start: int, draw: ImageDraw.ImageDraw, max_w: int
) -> tuple[StyledBlock, int]:
    out: list[StyledLine] = []
    i = start
    while i < len(lines):
        item = md.parse_list_item(lines[i])
        if item is None:
            break
        level, marker, checked, content = item
        if checked is True:
            prefix = "☑ "
        elif checked is False:
            prefix = "☐ "
        elif marker in "-*+":
            prefix = "• "
        else:
            prefix = f"{marker} "
        spans = md.parse_inline(content)
        if not spans:
            spans = (md.Span(""),)
        out.extend(
            _layout_spans(
                draw,
                spans,
                max_w,
                indent=level * LIST_INDENT,
                prefix=prefix,
                kind="list",
                cont_indent=LIST_INDENT,
            )
        )
        i += 1
    return StyledBlock("list", tuple(out)), i


def _strip_quote(line: str) -> str:
    text = line.lstrip()
    if text.startswith(">"):
        text = text[1:]
    return text[1:] if text.startswith(" ") else text


def _quote_block(
    lines: list[str], start: int, draw: ImageDraw.ImageDraw, max_w: int
) -> tuple[StyledBlock, int]:
    raw: list[str] = []
    i = start
    while i < len(lines) and lines[i].lstrip().startswith(">"):
        raw.append(_strip_quote(lines[i]))
        i += 1
    header = md.parse_callout_header(raw[0]) if raw else None
    if header:
        kind, title = header
        out: list[StyledLine] = []
        for text in raw[1:]:
            if not text.strip():
                out.append(StyledLine((), indent=14, kind="callout"))
                continue
            out.extend(
                _layout_spans(
                    draw,
                    md.parse_inline(text),
                    max_w,
                    indent=14,
                    kind="callout",
                    cont_indent=14,
                )
            )
        return (
            StyledBlock(
                "callout",
                tuple(out),
                title=md.strip_markdown(title) or kind.capitalize(),
            ),
            i,
        )
    out = []
    for text in raw:
        if not text.strip():
            out.append(StyledLine((), indent=12, kind="quote"))
            continue
        out.extend(
            _layout_spans(
                draw,
                md.parse_inline(text),
                max_w,
                indent=12,
                kind="quote",
                cont_indent=12,
            )
        )
    return StyledBlock("quote", tuple(out)), i


def _code_block(
    lines: list[str], start: int, draw: ImageDraw.ImageDraw, max_w: int
) -> tuple[StyledBlock, int]:
    marker, _lang = md.is_fence(lines[start]) or ("```", "")
    body: list[str] = []
    i = start + 1
    while i < len(lines):
        fence = md.is_fence(lines[i])
        if fence and fence[0][0] == marker[0] and len(fence[0]) >= len(marker):
            i += 1
            break
        body.append(lines[i])
        i += 1
    if not body:
        body = [""]
    out: list[StyledLine] = []
    for text in body:
        if not text:
            out.append(StyledLine((), kind="code", size=CODE_SIZE, line_h=CODE_LINE_H))
            continue
        out.extend(
            _layout_spans(
                draw,
                (md.Span(text, code=True),),
                max_w,
                indent=8,
                kind="code",
                size=CODE_SIZE,
                line_h=CODE_LINE_H,
            )
        )
    return StyledBlock("code", tuple(out)), i


def _draw_styled_line(
    draw: ImageDraw.ImageDraw,
    line: StyledLine,
    x0: int,
    y: int,
    max_w: int,
) -> None:
    x = x0 + line.indent
    if line.prefix:
        f_prefix = font_for(line.prefix, line.size)
        draw.text((x, y), line.prefix, font=f_prefix, fill=INK, anchor="la")
        x += draw.textlength(line.prefix, font=f_prefix)
    for span in line.spans:
        if not span.text:
            continue
        font = _font_for_span(span.text, line.size, bold=span.bold, italic=span.italic)
        width = draw.textlength(span.text, font=font)
        if span.highlight:
            draw.rectangle(
                (x, y + 2, min(x + width, x0 + max_w), y + line.line_h - 4),
                fill=PAPER_2,
            )
        if span.code:
            draw.rectangle(
                (x - 2, y + 2, min(x + width + 2, x0 + max_w), y + line.line_h - 4),
                fill=PAPER_2,
            )
        if line.kind == "quote":
            fill = MUTED
        elif span.link or span.tag or span.code:
            fill = INK
        else:
            fill = INK_SOFT
        draw.text((x, y), span.text, font=font, fill=fill, anchor="la")
        if span.link:
            draw.line(
                (x, y + line.size + 4, x + width, y + line.size + 4),
                fill=INK_SOFT,
                width=1,
            )
        if span.strike:
            draw.line(
                (x, y + line.size // 2 + 3, x + width, y + line.size // 2 + 3),
                fill=MUTED,
                width=1,
            )
        x += width


def _body_blocks(
    text: str, f_body, max_w: int, max_table_h: int
) -> list[list[str] | Image.Image | HeadingBlock | StyledBlock | RuleBlock]:
    """正文分块：标题、段落、列表、引用、代码、表格与分隔线。"""
    lines = md.preprocess(text).split("\n")
    blocks: list[list[str] | Image.Image | HeadingBlock | StyledBlock | RuleBlock] = []
    prose: list[str] = []
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))

    def flush_prose() -> None:
        if not prose:
            return
        if (
            blocks
            and not isinstance(blocks[-1], list)
            and all(not line.strip() for line in prose)
        ):
            prose.clear()
            return
        parsed = [md.parse_inline(line) for line in prose]
        if any(md.has_style(spans) for spans in parsed):
            rich: list[StyledLine] = []
            for spans in parsed:
                if not spans:
                    rich.append(StyledLine((), kind="paragraph"))
                else:
                    rich.extend(_layout_spans(probe, spans, max_w, kind="paragraph"))
            blocks.append(StyledBlock("paragraph", tuple(rich)))
        else:
            blocks.append(_wrap(probe, "\n".join(prose), f_body, max_w))
        prose.clear()

    i = 0
    while i < len(lines):
        heading = _HEADING_RE.match(lines[i].strip())
        if heading:
            while prose and not prose[-1].strip():
                prose.pop()
            flush_prose()
            blocks.append(HeadingBlock(md.strip_markdown(heading.group(1).strip())))
            i += 1
            while i < len(lines) and not lines[i].strip():
                i += 1
            continue

        if md.is_fence(lines[i]):
            flush_prose()
            block, i = _code_block(lines, i, probe, max_w)
            blocks.append(block)
            continue

        if lines[i].lstrip().startswith(">"):
            flush_prose()
            block, i = _quote_block(lines, i, probe, max_w)
            blocks.append(block)
            continue

        if md.parse_list_item(lines[i]) is not None:
            flush_prose()
            block, i = _list_block(lines, i, probe, max_w)
            blocks.append(block)
            continue

        if md.is_rule(lines[i].strip()):
            flush_prose()
            blocks.append(RuleBlock())
            i += 1
            continue

        markdown = _markdown_table_at(lines, i)
        plain = _plain_table_at(lines, i) if markdown is None else None
        if markdown is None and plain is None:
            prose.append(lines[i])
            i += 1
            continue
        flush_prose()
        if markdown is not None:
            rows, end = markdown
            table_md = "\n".join(rows)
        else:
            assert plain is not None
            rows, end = plain
            table_md = (
                "\n".join("| " + " | ".join(row) + " |" for row in rows)
                + "\n| "
                + " | ".join("---" for _ in rows[0])
                + " |"
            )
        img = _table_image(table_md, max_w, max_table_h)
        if img is None:
            prose.extend(lines[i:end])
        else:
            blocks.append(img)
            if end < len(lines) and lines[end].strip():
                prose.append("")
        i = end
    flush_prose()
    return blocks


def _fit(draw: ImageDraw.ImageDraw, text: str, f, max_w: int) -> str:
    if draw.textlength(text, font=f) <= max_w:
        return text
    cur = text
    while cur and draw.textlength(cur + "…", font=f) > max_w:
        cur = cur[:-1]
    return (cur + "…") if cur else ""


def _clock(ts: float) -> str:
    return tz.fmt_ts(ts, "%Y-%m-%d %H:%M")


def _footer_note(truncated: bool, cut_by_height: bool, chars: int) -> str:
    """页脚右侧标注：任一维度截断都显示「已截断」（M17）。

    旧条件只看 cut_by_height——软上限截断（半角输入下不触发高度门禁，
    7000 半角字截到 6000 后仅 82 行 < 119 行上限）时页脚显示截断后的
    「6000 字」、图内无任何提示，与「超出截断并在图内标注」的声称不符。
    """
    return "已截断" if (truncated or cut_by_height) else f"{chars} 字"


def _render(
    text: str, title: str, footer: str, now: float, *, truncated: bool = False
) -> tuple[bytes, bool]:
    f_body = _font(BODY_SIZE)
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    body_w = W - 2 * PAD - 2 * BODY_PAD_X

    has_title = bool(title)
    title_h = (TITLE_LINE_H + GAP + scale_px(6, _SCALE)) if has_title else 0
    fixed = PAD + HEADER_H + GAP + title_h + BODY_PAD_Y * 2 + GAP + FOOT_LINE_H + PAD
    body_budget = MAX_IMAGE_HEIGHT - fixed
    blocks = _body_blocks(text, f_body, body_w, body_budget - 2 * TABLE_GAP)

    kept: list[list[str] | Image.Image | HeadingBlock | StyledBlock | RuleBlock] = []
    content_h = 0
    cut_by_height = False
    for block in blocks:
        if isinstance(block, HeadingBlock):
            if content_h + HEADING_LINE_H <= body_budget:
                kept.append(block)
                content_h += HEADING_LINE_H
                continue
            cut_by_height = True
            break
        if isinstance(block, list):
            block_h = len(block) * BODY_LINE_H
            if content_h + block_h <= body_budget:
                kept.append(block)
                content_h += block_h
                continue
            available = max(0, (body_budget - content_h) // BODY_LINE_H)
            if available:
                kept.append(block[:available])
                content_h += available * BODY_LINE_H
            cut_by_height = True
            break
        if isinstance(block, (StyledBlock, RuleBlock)):
            block_h = block.height
            if content_h + block_h <= body_budget:
                kept.append(block)
                content_h += block_h
                continue
            if isinstance(block, StyledBlock) and block.kind in (
                "paragraph",
                "list",
                "quote",
                "code",
            ):
                line_h = CODE_LINE_H if block.kind == "code" else BODY_LINE_H
                pad = (
                    QUOTE_PAD
                    if block.kind == "quote"
                    else (16 if block.kind == "code" else 0)
                )
                available = max(0, (body_budget - content_h - pad) // line_h)
                if available:
                    partial = replace(block, lines=block.lines[:available])
                    kept.append(partial)
                    content_h += partial.height
            cut_by_height = True
            break
        block_h = block.height + 2 * TABLE_GAP
        if content_h + block_h <= body_budget:
            kept.append(block)
            content_h += block_h
            continue
        # 表格不裁切：放不下就整块省略并标注，避免半张表误导读者。
        cut_by_height = True
        break

    body_h = BODY_PAD_Y * 2 + content_h
    # 高度由截断后的内容决定；budget 已保证不越界，这里再抛是防截断逻辑被改坏
    height = fixed + content_h
    if height > MAX_IMAGE_HEIGHT:
        raise ValueError("text card height exceeds MAX_IMAGE_HEIGHT")
    if W * height > MAX_PIXELS:  # pragma: no cover - 当前常量下不可达
        raise ValueError("text card exceeds MAX_PIXELS")

    img = Image.new("RGB", (W, height), PAPER)
    draw = ImageDraw.Draw(img)

    # 页眉：与其它机器人图片共用固定身份品牌行（不跟随人格）
    draw_brand_label(
        draw,
        PAD,
        PAD,
        max_width=W - 2 * PAD - 120,
        size=scale_px(14, _SCALE),
    )
    draw.text(
        (W - PAD, PAD + 1),
        _clock(now),
        font=_font(scale_px(12, _SCALE)),
        fill=MUTED,
        anchor="ra",
    )
    hatch_y = PAD + HEADER_H + (GAP - scale_px(6, _SCALE)) // 2
    hatch(img, (PAD, hatch_y, W - PAD, hatch_y + scale_px(6, _SCALE)), step=5)

    y = PAD + HEADER_H + GAP
    if has_title:
        y += scale_px(6, _SCALE)  # 标题与页眉斜纹条留出呼吸间距
        f_title = font_for(title, TITLE_SIZE, bold=True)
        draw.text(
            (PAD, y),
            _fit(probe, title, f_title, W - 2 * PAD),
            font=f_title,
            fill=INK,
            anchor="la",
        )
        y += TITLE_LINE_H + GAP

    draw.rectangle((PAD, y, W - PAD, y + body_h), fill=PAPER, outline=INK, width=1)
    draw.rectangle((PAD, y, PAD + 3, y + body_h), fill=INK)
    cy = y + BODY_PAD_Y - 2
    for block in kept:
        if isinstance(block, HeadingBlock):
            f_heading = font_for(block.text, HEADING_SIZE, bold=True)
            draw.text(
                (PAD + BODY_PAD_X, cy),
                _fit(probe, block.text, f_heading, body_w),
                font=f_heading,
                fill=INK,
                anchor="la",
            )
            cy += HEADING_LINE_H
        elif isinstance(block, list):
            for line in block:
                draw.text(
                    (PAD + BODY_PAD_X, cy),
                    line,
                    font=font_for(line, BODY_SIZE),  # 正文是 LLM/用户文本，按行回落
                    fill=INK_SOFT,
                    anchor="la",
                )
                cy += BODY_LINE_H
        elif isinstance(block, StyledBlock):
            x0 = PAD + BODY_PAD_X
            if block.kind == "quote":
                draw.rectangle((x0, cy, x0 + 3, cy + block.height - 4), fill=INK_SOFT)
            elif block.kind == "callout":
                draw.rectangle(
                    (x0 - 6, cy - 2, x0 + body_w + 6, cy + block.height - 2),
                    outline=INK_SOFT,
                    width=1,
                )
                if block.title:
                    f_title = font_for(block.title, BODY_SIZE, bold=True)
                    draw.text(
                        (x0 + 2, cy + CALLOUT_PAD - 2),
                        _fit(probe, block.title, f_title, body_w - 4),
                        font=f_title,
                        fill=INK,
                        anchor="la",
                    )
                    cy += CALLOUT_TITLE_H
            elif block.kind == "code":
                draw.rectangle(
                    (x0 - 4, cy - 2, x0 + body_w + 4, cy + block.height - 2),
                    fill=PAPER_2,
                )
            for line in block.lines:
                _draw_styled_line(draw, line, x0, cy, body_w)
                cy += line.line_h
        elif isinstance(block, RuleBlock):
            draw.line(
                (PAD + BODY_PAD_X, cy + 8, PAD + BODY_PAD_X + body_w, cy + 8),
                fill=INK_SOFT,
                width=1,
            )
            cy += block.height
        else:
            img.paste(block, (PAD + BODY_PAD_X, cy + TABLE_GAP))
            cy += block.height + 2 * TABLE_GAP
    y += body_h + GAP

    f_foot = _font(FOOT_SIZE)
    left = footer or "YunBot · text card"
    f_left = font_for(left, FOOT_SIZE)
    draw.text(
        (PAD, y),
        _fit(probe, left, f_left, W - 2 * PAD - 120),
        font=f_left,
        fill=MUTED,
        anchor="la",
    )
    right = _footer_note(truncated, cut_by_height, len(text))
    draw.text((W - PAD, y), right, font=f_foot, fill=MUTED, anchor="ra")

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), cut_by_height
