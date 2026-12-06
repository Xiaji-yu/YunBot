#!/usr/bin/env python3
"""文档读取离线自测：真实文件 → 抽取 → 压缩 → 缓存 → doc_read。

不连 NoneBot、不连协议端、不调 LLM；只验证「下载之后」的整条读取链。
用法：

    .venv/bin/python scripts/doc_selftest.py /path/to/real.pdf

所有缓存都写进临时目录，不碰仓库的 data/。
"""

from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import sys
import tempfile
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", help="真实 PDF 或文本文件")
    parser.add_argument("--max-chars", type=int, default=12000)
    parser.add_argument("--max-pages", type=int, default=200)
    args = parser.parse_args()

    src = Path(args.path)
    if not src.is_file():
        print(f"文件不存在：{src}", file=sys.stderr)
        return 2

    tmp = Path(tempfile.mkdtemp(prefix="yunbot-doc-selftest-"))
    os.environ["AGENT_DOC_DIR"] = str(tmp / "docs")
    os.environ["AGENT_DOC_INDEX"] = str(tmp / "state" / "doc_index.json")
    os.environ["AGENT_DOC_QUOTA"] = str(tmp / "state" / "doc_quota.json")
    os.environ["AGENT_DOC_MAX_CHARS"] = str(args.max_chars)
    os.environ.setdefault("SUPERUSERS", "selftest")

    from agentcore.docs import extract, store
    from agentcore.skills import doc_skills
    from agentcore.skills.registry import SkillRegistry

    print(f"文件：{src}（{src.stat().st_size / 1024:.1f} KB）")
    result = extract.extract(src, args.max_pages)
    print(f"页数：{result.pages}｜字符：{len(result.text)}｜扫描件：{result.scanned}")
    if result.error:
        print(f"抽取提示：{result.error}")
    if result.error and not result.scanned:
        shutil.rmtree(tmp, ignore_errors=True)
        return 1

    copy = tmp / src.name
    copy.write_bytes(src.read_bytes())
    entry = store.add_entry(
        scope="p:selftest",
        name=src.name,
        uploader="selftest",
        uploader_name="自测",
        message_id="selftest",
        file_id="selftest",
        kind="pdf" if src.suffix.lower() == ".pdf" else "text",
        source_path=copy,
        page_texts=result.page_texts,
        pages=result.pages,
        size=src.stat().st_size,
        state="scanned" if result.scanned else "ok",
        reason=result.error if result.scanned else "",
    )
    print(f"缓存：{entry.state}｜{entry.rel_dir}")

    reg = SkillRegistry()
    doc_skills.register_doc_skills(reg)
    handler = reg.skills["doc_read"].handler
    out = asyncio.run(
        handler(file="1", user_id="selftest", group_id=None, start_page=1)
    )
    print("\n===== doc_read 返回（前 1600 字） =====")
    print(out[:1600])
    print("=======================================")
    print(f"返回总长度：{len(out)} 字")
    shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
