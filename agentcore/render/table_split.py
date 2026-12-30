"""Markdown 表格切分（纯文本解析，不依赖 Pillow）。

从 ``table.py`` 抽出，供出站层在渲染前只做切分判断：没有表格时不加载 Pillow。
"""

from __future__ import annotations

import re

_TABLE_LINE = re.compile(r"^\s*\|.*\|\s*$")
_SEP_LINE = re.compile(r"^\s*\|?(\s*:?-{2,}:?\s*\|)+(\s*:?-{2,}:?\s*)?\|?\s*$")


def split_tables(text: str) -> tuple[list[str], str]:
    """把文本里的 MD 表格块摘出来。

    返回 ``(表格块列表, 去掉表格后的文本)``。没有表格时第二个元素等于原文。
    摘除后压缩多余空行，避免原文出现大段空白。
    """
    if not text:
        return [], text or ""
    lines = text.split("\n")
    tables: list[str] = []
    kept: list[str] = []
    in_fence = False
    i = 0
    while i < len(lines):
        if lines[i].strip().startswith("```"):
            kept.append(lines[i])
            in_fence = not in_fence
            i += 1
            continue
        if in_fence:
            kept.append(lines[i])
            i += 1
            continue
        if _TABLE_LINE.match(lines[i]):
            j = i
            while j < len(lines) and _TABLE_LINE.match(lines[j]):
                j += 1
            block = lines[i:j]
            # 至少两行且第二行是分隔行才算表格（单行 | 不认，防误伤普通文本）
            if len(block) >= 2 and _SEP_LINE.match(block[1]):
                tables.append("\n".join(block))
                i = j
                continue
        kept.append(lines[i])
        i += 1
    rest = "\n".join(kept)
    rest = re.sub(r"\n{3,}", "\n\n", rest).strip()
    return tables, rest
