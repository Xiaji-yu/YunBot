"""文档文本抽取：PDF（pypdf）与纯文本类（编码回退）。

只在调用方给的线程池里跑（pypdf 是同步 CPU 工作），本模块自身不碰事件循环。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from .config import TEXT_EXTS

logger = logging.getLogger(__name__)

# 一页抽不出多少文字就判定为「图片型/扫描件」。50 字符是经验阈值：
# 正常排版的一页文字远多于此，而扫描件通常是 0。
SCANNED_THRESHOLD = 50


@dataclass
class ExtractResult:
    text: str = ""
    pages: int = 0
    page_texts: list[str] = field(default_factory=list)
    scanned: bool = False
    encrypted: bool = False
    error: str = ""  # 空串 = 成功；其余为给用户看的短原因


def extract_pdf(path: Path, max_pages: int) -> ExtractResult:
    """抽取 PDF 文本。页数超限直接返回 error，不读半份让模型误判。"""
    try:
        from pypdf import PdfReader
    except Exception:  # pragma: no cover - 依赖缺失时给部署提示而非崩
        return ExtractResult(error="服务端缺少 pypdf 依赖")

    try:
        reader = PdfReader(str(path), strict=False)
    except Exception as e:  # noqa: BLE001
        logger.warning("pdf open failed: %s", type(e).__name__)
        return ExtractResult(error="PDF 无法打开（文件损坏或格式不受支持）")

    if getattr(reader, "is_encrypted", False):
        try:
            # 空密码尝试一次：很多 PDF 只设了权限密码、没有打开密码
            if reader.decrypt("") == 0:
                return ExtractResult(encrypted=True, error="PDF 已加密，需要密码")
        except Exception:  # noqa: BLE001
            return ExtractResult(encrypted=True, error="PDF 已加密，需要密码")

    try:
        total = len(reader.pages)
    except Exception:  # noqa: BLE001
        return ExtractResult(error="PDF 页数读取失败")

    if total > max_pages:
        return ExtractResult(
            pages=total,
            error=f"PDF 共 {total} 页，超过 {max_pages} 页上限，请分段发送",
        )

    page_texts: list[str] = []
    for page in reader.pages:
        try:
            page_texts.append(page.extract_text() or "")
        except Exception:  # noqa: BLE001 - 单页失败不拖垮整份文档
            page_texts.append("")

    text = "\n\n".join(page_texts)
    scanned = len(text.strip()) < SCANNED_THRESHOLD
    return ExtractResult(
        text=text,
        pages=total,
        page_texts=page_texts,
        scanned=scanned,
        error="这是图片型 PDF（没有文本层），一期不支持 OCR" if scanned else "",
    )


def extract_plain_text(path: Path) -> ExtractResult:
    """纯文本类：UTF-8(BOM) → UTF-8 → GB18030 回退，最后用替换字符兜底。"""
    try:
        data = path.read_bytes()
    except OSError:
        return ExtractResult(error="文件读取失败")
    text = ""
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = data.decode("utf-8", errors="replace")
    return ExtractResult(text=text, pages=1, page_texts=[text])


def extract(path: Path, max_pages: int) -> ExtractResult:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return extract_pdf(path, max_pages)
    if suffix in TEXT_EXTS:
        return extract_plain_text(path)
    return ExtractResult(error=f"暂不支持 {suffix or '该'} 格式")
