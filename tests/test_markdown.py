"""Markdown / Obsidian 轻量解析与文字卡片富文本渲染回归。"""

from __future__ import annotations

import io
import time

import pytest

from agentcore.render import markdown as md

pytest.importorskip("PIL")

from PIL import Image  # noqa: E402


def _styles(spans):
    return [
        (s.text, s.bold, s.italic, s.code, s.strike, s.highlight, s.link, s.tag)
        for s in spans
    ]


def test_inline_styles():
    spans = md.parse_inline(
        "**粗体** *斜体* ***两者*** __下划线粗__ `code` ~~删除~~ ==高亮=="
    )
    text = md.plain_text(spans)
    assert "**" not in text and "*" not in text and "`" not in text
    assert "~~" not in text and "==" not in text
    assert any(s.bold and s.text == "粗体" for s in spans)
    assert any(s.italic and s.text == "斜体" for s in spans)
    assert any(s.bold and s.italic and s.text == "两者" for s in spans)
    assert any(s.bold and s.text == "下划线粗" for s in spans)
    assert any(s.code and s.text == "code" for s in spans)
    assert any(s.strike and s.text == "删除" for s in spans)
    assert any(s.highlight and s.text == "高亮" for s in spans)


def test_snake_case_is_not_italic():
    spans = md.parse_inline("foo_bar_baz and _italic_")
    assert md.plain_text(spans) == "foo_bar_baz and italic"
    assert any(s.italic and s.text == "italic" for s in spans)
    assert not any(s.italic and "foo_bar_baz" in s.text for s in spans)


def test_links_wiki_tags_and_escape():
    spans = md.parse_inline(
        r"[官网](https://example.com) [[Note|别名]] #标签 \*不是斜体\*"
    )
    assert md.plain_text(spans) == "官网 别名 #标签 *不是斜体*"
    assert any(s.link and s.text == "官网" for s in spans)
    assert any(s.link and s.text == "别名" for s in spans)
    assert any(s.tag and s.text == "#标签" for s in spans)
    assert not any(s.italic for s in spans)


def test_unclosed_markers_stay_literal():
    spans = md.parse_inline("**没有收尾 and `没有收尾")
    text = md.plain_text(spans)
    assert "**没有收尾" in text
    assert "`没有收尾" in text


@pytest.mark.perf
def test_unclosed_wiki_openers_are_bounded_and_literal():
    text = "[[" * 6000
    started = time.perf_counter()
    spans = md.parse_inline(text)
    elapsed = time.perf_counter() - started
    assert md.plain_text(spans) == text
    assert elapsed < 0.5, f"未闭合 wiki 标记解析耗时 {elapsed:.3f}s"


def test_wiki_link_window_preserves_normal_rendering():
    spans = md.parse_inline("[[Note|别名]] and [[unclosed")
    assert md.plain_text(spans) == "别名 and [[unclosed"
    assert any(s.link and s.text == "别名" for s in spans)
    # 超长目标不再尝试正则重扫，按普通文本保留。
    long_link = "[[" + "x" * (md._MAX_WIKI_LINK_CHARS + 1) + "]]"
    assert md.plain_text(md.parse_inline(long_link)) == long_link


def test_preprocess_obsidian():
    text = """---
title: 测试
tags: [a]
---
正文
%%这是注释%%
![[photo.png]]
![[另一篇笔记]]
<!-- html 注释 -->
"""
    out = md.preprocess(text)
    assert "title:" not in out
    assert "这是注释" not in out
    assert "html 注释" not in out
    assert "🖼 photo.png" in out
    assert "[[另一篇笔记]]" in out
    assert "正文" in out


def test_list_callout_rule_helpers():
    assert md.parse_list_item("- 项目") == (0, "-", None, "项目")
    assert md.parse_list_item("  - [x] 完成") == (1, "-", True, "完成")
    assert md.parse_list_item("1. 第一") == (0, "1.", None, "第一")
    assert md.parse_list_item("普通文本") is None
    assert md.parse_callout_header("[!warning] 注意") == ("warning", "注意")
    assert md.parse_callout_header("普通") is None
    assert md.is_rule("---")
    assert md.is_rule("***")
    assert not md.is_rule("| --- |")
    assert md.is_fence("```python") == ("```", "python")
    assert md.is_fence("普通") is None


def test_body_blocks_rich():
    from agentcore.render.fonts import font as _font
    from agentcore.render.text_card import (
        HeadingBlock,
        RuleBlock,
        StyledBlock,
        _body_blocks,
    )

    text = """# 标题

**粗体** 与 *斜体*

- 第一项
- [x] 完成

> 引用

> [!note] 提示
> callout 内容

```python
print("hi")
```

---

| A | B |
|---|---|
| 1 | 2 |
"""
    blocks = _body_blocks(text, _font(19), 600, 3000)
    kinds = [getattr(b, "kind", type(b).__name__) for b in blocks]
    assert kinds == [
        "HeadingBlock",
        "paragraph",
        "list",
        "quote",
        "callout",
        "code",
        "RuleBlock",
        "Image",
    ]
    heading = blocks[0]
    assert isinstance(heading, HeadingBlock) and heading.text == "标题"
    paragraph = blocks[1]
    assert isinstance(paragraph, StyledBlock)
    assert any(s.bold for line in paragraph.lines for s in line.spans)
    list_block = blocks[2]
    assert isinstance(list_block, StyledBlock)
    assert any("☑" in line.prefix for line in list_block.lines)
    callout = blocks[4]
    assert isinstance(callout, StyledBlock) and callout.title == "提示"
    assert isinstance(blocks[6], RuleBlock)


def test_rich_render_has_ink_and_size():
    from agentcore.render.text_card import render_text_card_png

    body = """# Obsidian 笔记

**重点**：支持 *斜体*、`代码`、~~删除~~、==高亮==、[链接](https://example.com)、#标签。

- 项目一
- [ ] 待办
  - 嵌套

> 引用内容

> [!tip] 小提示
> 这里是 callout。

```python
print("hello")
```

---
"""
    result = render_text_card_png(body)
    assert result.reason == ""
    assert result.truncated is False
    assert result.png
    img = Image.open(io.BytesIO(result.png))
    assert img.width == 900
    assert img.height <= 4000
    assert img.convert("L").getextrema()[0] < 0x40


def test_frontmatter_and_comments_do_not_render_metadata():
    from agentcore.render.text_card import render_text_card_png

    body = """---
title: 不应出现
---
正文
%%也不应出现%%
"""
    result = render_text_card_png(body)
    assert result.reason == ""
    assert result.png
