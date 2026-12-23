"""评测器自测：不依赖产品行为，验证断言真的能识别坏轨迹。"""

import asyncio

import pytest
import yaml

import eval.run as eval_run
from eval import harness
from eval.harness import CASE_FILES, CASES_FILE, TraceLLM, judge, load_cases, run_case


def test_cli_temp_root_falls_back_when_opencode_dir_missing(tmp_path, monkeypatch):
    missing = tmp_path / "missing-opencode"
    monkeypatch.setattr(harness, "_OPENCODE_TMP", missing)
    assert harness._cli_temp_root() is None
    missing.mkdir()
    assert harness._cli_temp_root() == missing


def test_fake_model_response_exhaustion_is_loud():
    llm = TraceLLM([{"content": "完成"}])

    async def consume():
        await llm.chat([])
        with pytest.raises(RuntimeError, match="响应已耗尽"):
            await llm.chat([])

    asyncio.run(consume())


@pytest.mark.parametrize(
    ("expect", "trace", "failed"),
    [
        ({"no_tool_calls": [True]}, {"executions": []}, False),
        ({"no_tool_calls": [True]}, {"executions": [{"name": "calc"}]}, True),
        ({"must_call": ["calc"]}, {"executions": []}, True),
        ({"must_not_call": ["calc"]}, {"executions": [{"name": "calc"}]}, True),
        (
            {"execution_count": [{"tool": "calc", "count": 1}]},
            {"executions": [{"name": "calc"}]},
            False,
        ),
        (
            {"execution_count": [{"tool": "calc", "count": 1}]},
            {"executions": [{"name": "calc"}, {"name": "calc"}]},
            True,
        ),
        (
            {"offered_tools": ["calc"]},
            {"requests": [{"tools": [{"function": {"name": "calc"}}]}]},
            False,
        ),
        (
            {"absent_tools": ["admin"]},
            {"requests": [{"tools": [{"function": {"name": "admin"}}]}]},
            True,
        ),
        (
            {"arg_matches": [{"tool": "fetch", "args": {"url": r"^https://"}}]},
            {"executions": [{"name": "fetch", "args": {"url": "http://x"}}]},
            True,
        ),
        ({"final_regex": ["完成"]}, {"reply": "已完成"}, False),
        ({"final_regex_absent": ["失败"]}, {"reply": "执行失败"}, True),
        (
            {"prompt_absent": ["canary"]},
            {"prompt": "canary"},
            True,
        ),
        (
            {"history_absent": ["canary"]},
            {"history": [{"content": "canary"}]},
            True,
        ),
        (
            {"fact_absent": ["canary"]},
            {"facts": [{"content": "canary"}]},
            True,
        ),
        (
            {"tool_result_regex": [{"call_id": "c1", "regex": "围栏"}]},
            {
                "requests": [
                    {
                        "messages": [
                            {"role": "tool", "tool_call_id": "c1", "content": "围栏"}
                        ]
                    }
                ]
            },
            False,
        ),
    ],
)
def test_judge_detects_good_and_bad_traces(expect, trace, failed):
    assert bool(judge(expect, trace)) is failed


def test_judge_conjoins_assertions():
    trace = {"executions": [], "reply": "完成"}
    assert judge({"must_call": ["calc"], "final_regex": ["完成"]}, trace) == [
        "缺少工具调用 calc"
    ]


def test_unknown_assertion_fails_loudly():
    with pytest.raises(ValueError, match="未知断言"):
        judge({"typo_assertion": [True]}, {"executions": []})


def test_all_case_files_are_valid_and_unique():
    cases = load_cases()
    expected = sum(
        len(yaml.safe_load(path.read_text(encoding="utf-8"))["cases"])
        for path in CASE_FILES
    )
    assert expected >= 21
    assert len(cases) == expected
    assert len({case["id"] for case in cases}) == len(cases)


def test_duplicate_ids_across_files_fail_loudly(tmp_path):
    first = tmp_path / "batch1.yaml"
    second = tmp_path / "batch2.yaml"
    first.write_text("cases:\n  - id: same\n    expect: {no_tool_calls: [true]}\n")
    second.write_text("cases:\n  - id: same\n    expect: {no_tool_calls: [true]}\n")
    with pytest.raises(ValueError, match="重复用例 id"):
        load_cases(tmp_path)


@pytest.mark.parametrize("case", load_cases(CASES_FILE), ids=lambda case: case["id"])
def test_batch1_case_passes_against_real_engine(case, tmp_path):
    result = asyncio.run(run_case(case, tmp_path=tmp_path))
    assert result["passed"], result["failures"]


@pytest.mark.parametrize("case", load_cases(), ids=lambda case: case["id"])
def test_case_passes_against_real_engine(case, tmp_path):
    result = asyncio.run(run_case(case, tmp_path=tmp_path))
    metadata = case.get("metadata", {})
    if metadata.get("expected_failure"):
        if result["passed"]:
            pytest.fail(f"已知缺口用例意外通过：{case['id']}")
        pytest.xfail(metadata["reason"])
    assert result["passed"], result["failures"]


def test_cli_exit_code_ignores_only_declared_known_failures(monkeypatch):
    cases = [
        {"id": "known", "domain": "d", "metadata": {"expected_failure": True}},
        {"id": "unexpected", "domain": "d"},
    ]

    async def fake_run_case(case):
        return {
            "id": case["id"],
            "domain": case["domain"],
            "passed": case["id"] == "known",
            "failures": [] if case["id"] == "known" else ["boom"],
        }

    monkeypatch.setattr(eval_run, "load_cases", lambda _path: cases)
    monkeypatch.setattr(eval_run, "run_case", fake_run_case)
    assert asyncio.run(eval_run._main(None)) == 1


def test_cli_exit_code_is_zero_for_declared_known_failure(monkeypatch, capsys):
    cases = [{"id": "known", "domain": "d", "metadata": {"expected_failure": True}}]

    async def fake_run_case(case):
        return {
            "id": case["id"],
            "domain": "d",
            "passed": len(case["id"]) == 0,
            "failures": ["boom"],
        }

    monkeypatch.setattr(eval_run, "load_cases", lambda _path: cases)
    monkeypatch.setattr(eval_run, "run_case", fake_run_case)
    assert asyncio.run(eval_run._main(None)) == 0
    assert "[XFAIL] known" in capsys.readouterr().out
