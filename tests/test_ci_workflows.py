from pathlib import Path

import pytest
import yaml

WORKFLOW_DIR = Path(__file__).resolve().parents[1] / ".github" / "workflows"

DOCKER_CACHE_SCOPES = {
    "arm64.yml": ("docker-arm64-native", "yunbot-native-arm64"),
    "docker-arm64.yml": ("build-arm64", "yunbot-qemu-arm64"),
    "docker-publish.yml": ("build-and-push", "yunbot-publish"),
}

IMAGE_CONTENT_PATHS = {
    "agentcore/**",
    "plugins/**",
    "bot.py",
    "config.yaml",
    "data/fonts/**",
}


def _load_workflow(name: str) -> dict:
    # BaseLoader 保留 YAML 1.1 的 "on" 键，避免 safe_load 将其解析成布尔值。
    return yaml.load(
        (WORKFLOW_DIR / name).read_text(encoding="utf-8"), Loader=yaml.BaseLoader
    )


def _build_step(workflow: dict, job_id: str) -> dict:
    job = workflow["jobs"][job_id]
    return next(
        step
        for step in job["steps"]
        if step.get("uses", "").startswith("docker/build-push-action@")
    )


def _cache_scope(cache: str) -> str:
    return next(
        entry.split("=", 1)[1]
        for entry in cache.split(",")
        if entry.startswith("scope=")
    )


def test_review_docs_stats_check_only_runs_on_x86() -> None:
    arm64 = (WORKFLOW_DIR / "arm64.yml").read_text(encoding="utf-8")
    ci = (WORKFLOW_DIR / "ci.yml").read_text(encoding="utf-8")

    assert "--check-stats" not in arm64
    assert "--check-stats" in ci


@pytest.mark.parametrize(
    ("workflow_name", "job_id", "step_name"),
    [
        ("ci.yml", "coverage", "Coverage gate"),
        ("arm64.yml", "test-arm64", "Full test suite (including PostgreSQL contracts)"),
    ],
)
def test_timing_baseline_is_enabled(
    workflow_name: str, job_id: str, step_name: str
) -> None:
    workflow = _load_workflow(workflow_name)
    step = next(
        step
        for step in workflow["jobs"][job_id]["steps"]
        if step.get("name") == step_name
    )

    assert "--durations=50" in step["run"]


@pytest.mark.parametrize("workflow_name", ["ci.yml", "arm64.yml", "docker-arm64.yml"])
def test_push_only_triggers_on_main(workflow_name: str) -> None:
    triggers = _load_workflow(workflow_name)["on"]

    assert triggers["push"]["branches"] == ["main"]
    assert "pull_request" in triggers
    if workflow_name in {"arm64.yml", "docker-arm64.yml"}:
        assert "workflow_dispatch" in triggers


@pytest.mark.parametrize("workflow_name", ["ci.yml", "arm64.yml"])
def test_ffmpeg_steps_have_retries_and_timeout(workflow_name: str) -> None:
    workflow = _load_workflow(workflow_name)
    ffmpeg_steps = [
        step
        for job in workflow["jobs"].values()
        for step in job["steps"]
        if step.get("name") == "Install system deps (ffmpeg)"
    ]

    assert ffmpeg_steps
    for step in ffmpeg_steps:
        assert int(step["timeout-minutes"]) <= 10
        assert step["run"] == (
            "sudo apt-get -o Acquire::Retries=3 update && "
            "sudo apt-get -o Acquire::Retries=3 install -y --no-install-recommends ffmpeg"
        )


@pytest.mark.parametrize("workflow_name", ["ci.yml", "arm64.yml"])
def test_workflow_concurrency_cancels_superseded_runs(workflow_name: str) -> None:
    workflow = _load_workflow(workflow_name)

    assert workflow["concurrency"] == {
        "group": "${{ github.workflow }}-${{ github.ref }}",
        "cancel-in-progress": "true",
    }


@pytest.mark.parametrize("event", ["push", "pull_request"])
def test_docker_arm64_triggers_on_image_content(event: str) -> None:
    workflow = _load_workflow("docker-arm64.yml")
    paths = set(workflow["on"][event]["paths"])

    assert IMAGE_CONTENT_PATHS <= paths


def test_docker_cache_scopes_are_distinct_and_consistent() -> None:
    actual_scopes = {}

    for workflow_name, (job_id, expected_scope) in DOCKER_CACHE_SCOPES.items():
        build = _build_step(_load_workflow(workflow_name), job_id)["with"]
        cache_from = _cache_scope(build["cache-from"])
        cache_to = _cache_scope(build["cache-to"])

        assert cache_from == expected_scope
        assert cache_to == cache_from
        actual_scopes[workflow_name] = cache_from

    assert len(set(actual_scopes.values())) == len(DOCKER_CACHE_SCOPES)


def test_perf_workflow_is_schedule_or_manual_only() -> None:
    triggers = _load_workflow("perf.yml")["on"]

    assert set(triggers) == {"schedule", "workflow_dispatch"}


def test_perf_workflow_records_and_uploads_history() -> None:
    workflow = _load_workflow("perf.yml")
    job = workflow["jobs"]["perf"]
    run_steps = [step for step in job["steps"] if "run" in step]
    upload = next(
        step
        for step in job["steps"]
        if step.get("uses", "").startswith("actions/upload-artifact@")
    )

    assert any(
        "scripts/perf_baseline.py" in step["run"]
        and "--repeat 3 --record" in step["run"]
        for step in run_steps
    )
    assert upload["if"] == "always()"
    assert "perf/history.jsonl" in upload["with"]["path"]


def test_perf_workflow_has_no_postgres_service() -> None:
    workflow_text = (WORKFLOW_DIR / "perf.yml").read_text(encoding="utf-8")

    assert "services:" not in workflow_text
    assert "TEST_DATABASE_URL" not in workflow_text


@pytest.mark.parametrize("workflow_name", ["ci.yml", "arm64.yml"])
def test_lint_commands_include_independent_perf_suite(workflow_name: str) -> None:
    workflow_text = (WORKFLOW_DIR / workflow_name).read_text(encoding="utf-8")
    lint_commands = [
        line.strip()
        for line in workflow_text.splitlines()
        if "ruff check " in line or "ruff format --check " in line
    ]

    assert lint_commands
    assert all(command.endswith(" perf") for command in lint_commands)
