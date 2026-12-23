"""运行 eval/cases 下的离线 Agent 行为用例。

用法：``uv run python -m eval.run``；退出码 0=无意外失败，1=有意外失败。
``metadata.expected_failure`` 标记的已知产品缺口单独计为 XFAIL，不会被隐藏。
"""

import argparse
import asyncio
from collections import defaultdict
from pathlib import Path

from eval.harness import load_cases, run_case


async def _main(path: Path | None) -> int:
    cases = load_cases(path)
    by_domain: dict[str, dict[str, list[str]]] = defaultdict(
        lambda: {"PASS": [], "XFAIL": [], "FAIL": []}
    )
    failures = []
    expected_failures = []
    for case in cases:
        result = await run_case(case)
        expected = case.get("metadata", {}).get("expected_failure", False)
        if result["passed"]:
            status = "PASS"
        elif expected:
            status = "XFAIL"
            expected_failures.append(result["id"])
        else:
            status = "FAIL"
            failures.append(result["id"])
        print(f"[{status}] {result['id']} ({result['domain']})")
        if status == "XFAIL":
            print(f"       已知缺口：{case['metadata'].get('reason', '未填写原因')}")
            for failure in result["failures"]:
                print(f"       - {failure}")
        elif status == "FAIL":
            for failure in result["failures"]:
                print(f"       - {failure}")
        by_domain[result["domain"]][status].append(result["id"])
    print(
        f"\n总计 {len(cases)}，通过 {len(cases) - len(failures) - len(expected_failures)}，"
        f"已知缺口 {len(expected_failures)}，意外失败 {len(failures)}"
    )
    for domain, groups in sorted(by_domain.items()):
        print(
            f"  {domain}: 通过 {len(groups['PASS'])}，"
            f"XFAIL {len(groups['XFAIL'])}，FAIL {len(groups['FAIL'])}"
        )
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, help="替代默认的用例 YAML")
    args = parser.parse_args()
    return asyncio.run(_main(args.cases))


if __name__ == "__main__":
    raise SystemExit(main())
