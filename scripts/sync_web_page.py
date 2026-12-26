"""同步 React beta 构建产物到 Python 自包含页面模块。

运行期（包括 Docker）只依赖 Python，因此 ``web/dist/index.html`` 必须转成
仓库内跟踪的 Python 字符串。开发时修改 ``web/`` 后运行本脚本；CI 用
``--check`` 检查生成文件是否漂移。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "web" / "dist" / "index.html"
TARGET = ROOT / "plugins" / "qq_agent_adapter" / "web_page_beta_generated.py"
CHUNK_SIZE = 1000


def render(html: str) -> str:
    chunks = [
        html[index : index + CHUNK_SIZE] for index in range(0, len(html), CHUNK_SIZE)
    ]
    literals = "\n".join(f"    {chunk!r}" for chunk in chunks)
    return (
        '"""由 scripts/sync_web_page.py 生成；请修改 web/ 源码后重新生成。"""\n\n'
        "# ruff: noqa: E501\n"
        "# fmt: off\n"
        "BETA_PAGE = (\n"
        f"{literals}\n"
        ")\n"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只检查生成文件是否最新")
    args = parser.parse_args()

    if not SOURCE.is_file():
        print(
            f"缺少构建产物：{SOURCE}；请先在 web/ 运行 npm run build。",
            file=sys.stderr,
        )
        return 1
    expected = render(SOURCE.read_bytes().decode("utf-8"))
    if args.check:
        if not TARGET.is_file() or TARGET.read_text(encoding="utf-8") != expected:
            print(
                "beta 页面生成文件已漂移；请运行 scripts/sync_web_page.py。",
                file=sys.stderr,
            )
            return 1
        print("beta 页面生成文件是最新的。")
        return 0

    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(expected, encoding="utf-8", newline="\n")
    print(f"已生成 {TARGET.relative_to(ROOT)}（{SOURCE.stat().st_size} bytes）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
