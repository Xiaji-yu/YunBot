"""文字卡片渲染的轻量门禁常量（不依赖 Pillow）。"""

from __future__ import annotations

MAX_TEXT_CHARS_SOFT = 6000  # 单张图完整渲染的软上限（约 60–80 行）
MAX_TEXT_CHARS_HARD = 12000  # skill 入口硬上限：超过直接拒绝，提示摘要/分段
MAX_IMAGE_HEIGHT = 4000  # 画布高度上限（手机长图可读范围）
MAX_PIXELS = 8_000_000  # 兜底：900×4000 远低于此，防未来改宽后失控
