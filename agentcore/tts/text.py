"""TTS 正文归一与校验；错误文案绝不回显用户正文。"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

_WHITESPACE = re.compile(r"\s+")


class TextValidationError(ValueError):
    """正文不满足 TTS 输入约束。"""


@dataclass(frozen=True)
class PreparedText:
    text: str
    chars: int
    sha256: str


def prepare_text(raw: object, max_chars: int) -> PreparedText:
    if not isinstance(raw, str):
        raise TextValidationError("正文必须是文本")
    text = _WHITESPACE.sub(" ", raw.strip())
    if not text:
        raise TextValidationError("正文不能为空")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise TextValidationError("正文含控制字符")
    if len(text) > max_chars:
        raise TextValidationError(f"正文过长（最多 {max_chars} 字）")
    # StepFun 会把 ASCII 括号内内容当指令而不朗读；全角括号可保留为普通正文。
    text = text.replace("(", "（").replace(")", "）")
    return PreparedText(
        text=text,
        chars=len(text),
        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )
