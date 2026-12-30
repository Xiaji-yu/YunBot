"""scripts/perf_baseline.py 的解析与劣化判定单测（纯函数，不跑子进程）。"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SCRIPT = _REPO_ROOT / "scripts" / "perf_baseline.py"
_spec = importlib.util.spec_from_file_location("perf_baseline", _SCRIPT)
assert _spec and _spec.loader
perf_baseline = importlib.util.module_from_spec(_spec)
sys.modules["perf_baseline"] = perf_baseline
_spec.loader.exec_module(perf_baseline)


SAMPLE = """
.[metric] split_message_ms=11.000  # 240k 字符切分
.[metric] qq_plain_ms=30.500  # 300k 字符纯文本化
[metric] debouncer_task_delta=0.000  # 任务数增量（应为 0）
9 passed in 3.13s
"""


class TestParseMetrics:
    def test_parses_all_lines(self):
        metrics = perf_baseline.parse_metrics(SAMPLE)
        assert metrics == {
            "split_message_ms": 11.0,
            "qq_plain_ms": 30.5,
            "debouncer_task_delta": 0.0,
        }

    def test_ignores_noise(self):
        assert perf_baseline.parse_metrics("普通日志\n9 passed") == {}
        assert perf_baseline.parse_metrics("") == {}


class TestMedianMetrics:
    def test_odd_count_takes_middle(self):
        series = [
            {"qq_plain_ms": 60.0, "fs_list_ms": 5.0},
            {"qq_plain_ms": 30.0, "fs_list_ms": 9.0},
            {"qq_plain_ms": 45.0, "fs_list_ms": 7.0},
        ]
        assert perf_baseline.median_metrics(series) == {
            "qq_plain_ms": 45.0,
            "fs_list_ms": 7.0,
        }

    def test_even_count_averages_middle_two(self):
        series = [{"m_ms": 10.0}, {"m_ms": 20.0}, {"m_ms": 30.0}, {"m_ms": 40.0}]
        assert perf_baseline.median_metrics(series) == {"m_ms": 25.0}

    def test_union_of_keys_and_partial_samples(self):
        series = [{"a_ms": 1.0}, {"a_ms": 3.0, "b_ms": 5.0}]
        assert perf_baseline.median_metrics(series) == {"a_ms": 2.0, "b_ms": 5.0}

    def test_empty_series(self):
        assert perf_baseline.median_metrics([]) == {}

    def test_spike_does_not_move_median(self):
        # 单次 CPU 竞争尖峰（30 -> 90）不得让中位数劣化
        series = [{"qq_plain_ms": 30.0}, {"qq_plain_ms": 90.0}, {"qq_plain_ms": 31.0}]
        assert perf_baseline.median_metrics(series)["qq_plain_ms"] == 31.0


class TestCompare:
    def test_detects_regression(self):
        base = {"qq_plain_ms": 30.0}
        cur = {"qq_plain_ms": 90.0}  # 3x
        out = perf_baseline.compare(cur, base, threshold=1.5)
        assert [r["key"] for r in out] == ["qq_plain_ms"]
        assert out[0]["ratio"] == pytest.approx(3.0)

    def test_ignores_within_threshold(self):
        out = perf_baseline.compare(
            {"qq_plain_ms": 40.0}, {"qq_plain_ms": 30.0}, threshold=1.5
        )
        assert out == []

    def test_ignores_below_noise_floor(self):
        # 2ms -> 8ms 是 4x，但都在噪音下限之下，不报警
        out = perf_baseline.compare(
            {"fs_list_ms": 8.0}, {"fs_list_ms": 2.0}, floor_ms=5.0
        )
        assert out == []

    def test_mb_floor_is_separate(self):
        # 0.02MB -> 0.5MB 比值虽大，但低于 1.0MB 下限，不报警
        out = perf_baseline.compare(
            {"recent_image_peak_mb": 0.5}, {"recent_image_peak_mb": 0.02}
        )
        assert out == []

    def test_delta_floor(self):
        # 任务数增量 0 -> 0.4 低于 0.5 下限，不报警
        out = perf_baseline.compare(
            {"debouncer_task_delta": 0.4}, {"debouncer_task_delta": 0.0}
        )
        assert out == []

    def test_new_or_missing_baseline_metric_skipped(self):
        out = perf_baseline.compare({"new_metric_ms": 999.0}, {})
        assert out == []

    def test_improvement_not_flagged(self):
        out = perf_baseline.compare({"qq_plain_ms": 5.0}, {"qq_plain_ms": 100.0})
        assert out == []


def _main_code(argv: list[str]) -> int:
    """把 argparse 的 SystemExit 也转成退出码，便于在 RED 阶段得到断言失败。"""
    try:
        return perf_baseline.main(argv)
    except SystemExit as exc:
        return int(exc.code)


class TestPerfCollection:
    def test_default_pytest_does_not_collect_perf_suite(self):
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "--collect-only", "-q"],
            cwd=_REPO_ROOT,
            capture_output=True,
            text=True,
        )
        output = proc.stdout + proc.stderr
        assert proc.returncode == 0, output[-2000:]
        assert "tests/test_perf.py" not in output
        assert "perf/test_perf.py" not in output

    def test_explicit_perf_path_collects_nine_cases(self):
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "perf/test_perf.py",
                "--collect-only",
                "-q",
            ],
            cwd=_REPO_ROOT,
            capture_output=True,
            text=True,
        )
        output = proc.stdout + proc.stderr
        assert proc.returncode == 0, output[-2000:]
        collected = [
            line
            for line in output.splitlines()
            if line.startswith("perf/test_perf.py::")
        ]
        assert len(collected) == 9


class TestRecordHistory:
    def test_collect_samples_returns_each_round(self, monkeypatch):
        rounds = iter(
            [
                (0, "[metric] m_ms=10.0"),
                (0, "[metric] m_ms=20.0"),
                (0, "[metric] m_ms=30.0"),
            ]
        )
        monkeypatch.setattr(perf_baseline, "run_perf_tests", lambda: next(rounds))

        samples, output = perf_baseline.collect_samples(3)

        assert samples == [{"m_ms": 10.0}, {"m_ms": 20.0}, {"m_ms": 30.0}]
        assert output == "[metric] m_ms=30.0"

    def test_record_writes_samples_metrics_and_environment(self, monkeypatch, tmp_path):
        history = tmp_path / "history.jsonl"
        monkeypatch.setattr(
            perf_baseline,
            "collect_samples",
            lambda repeat: (
                [{"m_ms": 10.0}, {"m_ms": 20.0}, {"m_ms": 30.0}],
                "raw output",
            ),
        )
        monkeypatch.setattr(perf_baseline, "load_baseline", lambda: {"m_ms": 15.0})
        monkeypatch.setattr(perf_baseline, "HISTORY_PATH", history, raising=False)
        monkeypatch.setattr(
            perf_baseline, "git_commit", lambda: "abc123", raising=False
        )

        assert _main_code(["--record"]) == 0

        rows = [json.loads(line) for line in history.read_text().splitlines()]
        assert len(rows) == 1
        row = rows[0]
        assert row["schema"] == 1
        assert row["commit"] == "abc123"
        assert row["python"]
        assert row["platform"]
        assert row["cpu_count"] is not None
        assert row["repeat"] == 3
        assert row["threshold"] == 1.5
        assert row["floor_ms"] == 5.0
        assert row["samples"] == [{"m_ms": 10.0}, {"m_ms": 20.0}, {"m_ms": 30.0}]
        assert row["metrics"] == {"m_ms": 20.0}
        assert row["regressions"] == []
        assert row["status"] == "ok"
        assert row["recorded_at"].endswith("+00:00")

    def test_record_does_not_write_when_metrics_missing(self, monkeypatch, tmp_path):
        history = tmp_path / "history.jsonl"
        monkeypatch.setattr(
            perf_baseline, "collect_samples", lambda repeat: ([], "failed output")
        )
        monkeypatch.setattr(perf_baseline, "load_baseline", lambda: {"m_ms": 1.0})
        monkeypatch.setattr(perf_baseline, "HISTORY_PATH", history, raising=False)
        monkeypatch.setattr(
            perf_baseline, "git_commit", lambda: "abc123", raising=False
        )

        assert _main_code(["--record"]) == 1
        assert not history.exists()

    def test_record_writes_even_when_regression_detected(self, monkeypatch, tmp_path):
        history = tmp_path / "history.jsonl"
        monkeypatch.setattr(
            perf_baseline, "collect_samples", lambda repeat: ([{"m_ms": 90.0}], "raw")
        )
        monkeypatch.setattr(perf_baseline, "load_baseline", lambda: {"m_ms": 30.0})
        monkeypatch.setattr(perf_baseline, "HISTORY_PATH", history, raising=False)
        monkeypatch.setattr(
            perf_baseline, "git_commit", lambda: "abc123", raising=False
        )

        assert _main_code(["--record"]) == 1

        row = json.loads(history.read_text())
        assert row["status"] == "regression"
        assert row["regressions"][0]["key"] == "m_ms"
        assert row["regressions"][0]["ratio"] == pytest.approx(3.0)

    def test_record_writes_without_baseline_and_returns_two(
        self, monkeypatch, tmp_path
    ):
        history = tmp_path / "history.jsonl"
        monkeypatch.setattr(
            perf_baseline, "collect_samples", lambda repeat: ([{"m_ms": 10.0}], "raw")
        )
        monkeypatch.setattr(perf_baseline, "load_baseline", lambda: {})
        monkeypatch.setattr(perf_baseline, "HISTORY_PATH", history, raising=False)
        monkeypatch.setattr(
            perf_baseline, "git_commit", lambda: "abc123", raising=False
        )

        assert _main_code(["--record"]) == 2

        row = json.loads(history.read_text())
        assert row["status"] == "no_baseline"
        assert row["metrics"] == {"m_ms": 10.0}
