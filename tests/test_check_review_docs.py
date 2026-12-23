"""评审产物自检脚本（check_review_docs.py）的单元守卫。

M8（REVIEW-6867995..e079b8d）：_changelog_sections 旧实现取
``text[m.start():]`` 到文件尾，段正文被历史段污染——「该版本段没提到键名」
变成「从最新段起全文都没提到」，发布漏记门禁在「键名曾于历史段出现」的形态
下静默漏报。本文件锁住「段正文裁到下一个段标题」的行为。
"""

import importlib.util
import re
import subprocess
from pathlib import Path

import pytest


def _load():
    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location(
        "check_review_docs", root / "scripts" / "check_review_docs.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_changelog_sections_cut_at_next_heading(tmp_path, monkeypatch):
    mod = _load()
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        "# Changelog\n\n"
        "## [2.0.0] - 2026-11-04\n"
        "新版本说明 AGENT_NEW_KEY\n\n"
        "## [1.0.0] - 2026-01-01\n"
        "旧版本补记 AGENT_NEW_KEY\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(mod, "CHANGELOG", changelog)
    secs = mod._changelog_sections()
    assert set(secs) == {"2.0.0", "1.0.0"}
    assert "AGENT_NEW_KEY" in secs["2.0.0"]
    assert "## [1.0.0]" not in secs["2.0.0"], (
        "段正文不得包含更老的段——旧实现裁到文件尾，判据被历史段污染（M8）"
    )
    assert "AGENT_NEW_KEY" in secs["1.0.0"]


def test_changelog_last_section_runs_to_eof(tmp_path, monkeypatch):
    """最老的段没有「下一个标题」，正文到文件尾。"""
    mod = _load()
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        "## [2.0.0] - 2026-11-04\n新版\n\n## [1.0.0] - 2026-01-01\n旧版正文\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(mod, "CHANGELOG", changelog)
    secs = mod._changelog_sections()
    assert secs["1.0.0"].rstrip().endswith("旧版正文")


def test_changelog_missing_file_is_empty(tmp_path, monkeypatch):
    mod = _load()
    monkeypatch.setattr(mod, "CHANGELOG", tmp_path / "nope.md")
    assert mod._changelog_sections() == {}


def _prepare_changelog_gate(
    tmp_path,
    monkeypatch,
    plugin_diff: str,
    *,
    full_diff: str | None = None,
    prev_env: str = "",
    curr_env: str = "",
    spec_keys: set[str] | None = None,
):
    """把 check_changelog 的 git / CHANGELOG 依赖换成固定输入。

    返回 mod；调用方直接 ``mod.check_changelog()``。默认 env 判据刻意喂一份不含
    ``+KEY=`` 新增行的整仓 diff，把变量收窄到命令判据上。
    """
    mod = _load()
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        "# Changelog\n\n## [1.1.0] - 2026-01-02\n本段正文不含任何命令名\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(mod, "CHANGELOG", changelog)
    keys = {"AGENT_OTHER_KEY"} if spec_keys is None else spec_keys
    monkeypatch.setattr(mod, "_settings_env_keys", lambda: keys)

    def fake_git(*args: str) -> str:
        if args[:1] == ("tag",):
            return "v1.1.0\nv1.0.0\n"
        if args[:1] == ("show",):
            ref = args[1]
            if ref.endswith(":.env.example"):
                return prev_env if ref.startswith("v1.0.0:") else curr_env
            return ""
        if args[:1] == ("diff",):
            if args[-1] == "plugins/":
                return plugin_diff
            if full_diff is not None:
                return full_diff
            return "diff --git a/README.md b/README.md\n@@ -1 +1 @@\n-old\n+new\n"
        return ""

    monkeypatch.setattr(mod, "_git", fake_git)
    return mod


def test_changelog_ignores_on_command_in_diff_context_line(tmp_path, monkeypatch):
    """上下文行里的 on_command 不算「新增命令」（M-7 门禁误报）。

    1.2.0 区间只在 update_cmd.py 的别处加了一行，`on_command("update")` 以
    **上下文行**（前导空格）形态出现在 diff 里——整段扫描会把早已发布的
    /update 判成新增，逼着 CHANGELOG 写假话。
    """
    plugin_diff = (
        "diff --git a/plugins/qq_agent_adapter/update_cmd.py "
        "b/plugins/qq_agent_adapter/update_cmd.py\n"
        "@@ -53,6 +55,7 @@\n"
        "+_WATCHER_TASKS: set[asyncio.Task] = set()\n"
        " \n"
        ' update_cmd = on_command("update", priority=5, block=True, rule=_f)\n'
    )
    mod = _prepare_changelog_gate(tmp_path, monkeypatch, plugin_diff)
    assert mod.check_changelog() == [], (
        "上下文行里的 on_command 不得算新增命令——否则 CHANGELOG 被迫记假的新增面"
    )


def test_changelog_still_catches_on_command_in_added_line(tmp_path, monkeypatch):
    """新增行里的 on_command 必须仍被判为漏记（防「改成什么都不扫」的过度修复）。"""
    plugin_diff = (
        "diff --git a/plugins/qq_agent_adapter/new_cmd.py "
        "b/plugins/qq_agent_adapter/new_cmd.py\n"
        "@@ -0,0 +1 @@\n"
        '+new_cmd = on_command("brandnew", priority=5)\n'
    )
    mod = _prepare_changelog_gate(tmp_path, monkeypatch, plugin_diff)
    problems = mod.check_changelog()
    assert any("/brandnew" in p for p in problems), (
        f"新增行里的 on_command 必须报漏记，实际 problems={problems}"
    )


def test_changelog_ignores_env_key_moved_within_example(tmp_path, monkeypatch):
    """键在 .env.example 内移动不算新增（v1.2.1 tag CI 实测误报）。"""
    full_diff = (
        "diff --git a/.env.example b/.env.example\n"
        "@@ -88,7 +88,7 @@\n"
        "-AGENT_WEB_TRUSTED_PROXIES=\n"
        "+AGENT_WEB_TRUSTED_PROXIES=\n"
    )
    mod = _prepare_changelog_gate(
        tmp_path,
        monkeypatch,
        "",
        full_diff=full_diff,
        prev_env="AGENT_WEB_TRUSTED_PROXIES=\n",
        curr_env="AGENT_WEB_TRUSTED_PROXIES=\n",
        spec_keys={"AGENT_WEB_TRUSTED_PROXIES"},
    )
    assert mod.check_changelog() == [], "键只是挪了位置，不能按 diff 新增行误报成新开关"


def test_changelog_still_catches_truly_new_env_key(tmp_path, monkeypatch):
    """真正新增的 env 键仍必须被漏记门禁捕获（防过度修复）。"""
    full_diff = (
        "diff --git a/.env.example b/.env.example\n@@ -0,0 +1 @@\n+AGENT_NEW_KEY=\n"
    )
    mod = _prepare_changelog_gate(
        tmp_path,
        monkeypatch,
        "",
        full_diff=full_diff,
        prev_env="AGENT_OTHER_KEY=\n",
        curr_env="AGENT_OTHER_KEY=\nAGENT_NEW_KEY=\n",
        spec_keys={"AGENT_NEW_KEY"},
    )
    problems = mod.check_changelog()
    assert any("AGENT_NEW_KEY" in p for p in problems), (
        f"真正新增的 env 键必须报漏记，实际 problems={problems}"
    )


def _docs_missing_from_readme(root: Path, text: str) -> set[str]:
    linked = set(re.findall(r"\]\((docs/[^)]+\.md)\)", text))
    return {
        path.relative_to(root).as_posix()
        for path in (root / "docs").rglob("*.md")
        if path.relative_to(root).as_posix() not in linked
    }


def test_doc_index_reverse_coverage_detector(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "new.md").write_text("新主题\n", encoding="utf-8")
    text = "[入口](README.md)\n"
    assert _docs_missing_from_readme(tmp_path, text) == {"docs/new.md"}
    text += "\n[新主题](docs/new.md)\n"
    assert _docs_missing_from_readme(tmp_path, text) == set()


def test_all_docs_are_reachable_from_readme():
    root = Path(__file__).resolve().parent.parent
    text = (root / "README.md").read_text(encoding="utf-8")
    assert _docs_missing_from_readme(root, text) == set(), (
        "docs/ 存在但未进入 README.md 文档索引的主题文档"
    )


def test_agents_does_not_copy_generated_test_counts():
    """计数只由 BACKLOG 的生成块维护，根指令不复制易漂移数字。"""
    root = Path(__file__).resolve().parent.parent
    text = (root / "AGENTS.md").read_text(encoding="utf-8")
    assert "DOCS-STATS" not in text
    assert "收集：" not in text


def test_artifact_regex_covers_audit_and_disposition_docs():
    mod = _load()
    for name in (
        "REVIEW-aaaaaaaa..bbbbbbbb.md",
        "FIX-topic-20260101.md",
        "AC-topic.md",
        "INSTRUCTION-AUDIT.md",
        "PR6-disposition.md",
    ):
        assert mod._ARTIFACT_RE.match(name), name
    for name in ("README.md", "INSTRUCTION-AUDIT-inventory.csv", "notes.md"):
        assert not mod._ARTIFACT_RE.match(name), name


def test_check_index_requires_same_directory_link(tmp_path, monkeypatch):
    """仅在正文提及文件名不算登记；索引必须是同目录 Markdown 链接。"""
    mod = _load()
    review = tmp_path / "review"
    review.mkdir()
    workflow = review / "REVIEW-WORKFLOW.md"
    names = (
        "REVIEW-aaaaaaaa..bbbbbbbb.md",
        "INSTRUCTION-AUDIT.md",
        "PR6-disposition.md",
    )
    for name in names:
        (review / name).write_text("# 产物\n", encoding="utf-8")
    workflow.write_text(" ".join(names) + "\n", encoding="utf-8")
    monkeypatch.setattr(mod, "REVIEW_DIR", review)
    monkeypatch.setattr(mod, "WORKFLOW", workflow)

    problems = mod.check_index()
    for name in names:
        assert any(name in p for p in problems), problems

    workflow.write_text(
        "\n".join(f"- [{name}]({name})" for name in names) + "\n",
        encoding="utf-8",
    )
    assert mod.check_index() == []


def test_check_placement_flags_stray_audit_artifacts(tmp_path, monkeypatch):
    mod = _load()
    review = tmp_path / "review"
    review.mkdir()
    (review / "INSTRUCTION-OK.md").write_text("# 归档\n", encoding="utf-8")
    (tmp_path / "INSTRUCTION-AUDIT.md").write_text("# 散落\n", encoding="utf-8")
    (tmp_path / "PR7-disposition.md").write_text("# 散落\n", encoding="utf-8")
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(mod, "REVIEW_DIR", review)

    problems = mod.check_placement()
    assert any("INSTRUCTION-AUDIT.md" in p for p in problems), problems
    assert any("PR7-disposition.md" in p for p in problems), problems
    assert not any("INSTRUCTION-OK.md" in p for p in problems), problems


def _stub_pytest(mod, monkeypatch, tmp_path, stdout, *, returncode=0, stderr=""):
    """固定 pytest 输出，同时验证数据库 URL 不会传给子进程。"""
    monkeypatch.setenv("TEST_DATABASE_URL", "not-a-real-dsn")
    calls = {}

    def fake_run(cmd, **kwargs):
        calls["cmd"] = cmd
        calls.update(kwargs)
        return subprocess.CompletedProcess(cmd, returncode, stdout, stderr)

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_a.py").write_text("", encoding="utf-8")
    (tests / "test_b.py").write_text("", encoding="utf-8")
    return calls


@pytest.mark.parametrize(
    ("summary", "expected"),
    [
        (
            "5886 passed, 124 skipped, 2 xfailed in 12.34s",
            (2, 6012, 5886, 124, 2, 0),
        ),
        (
            "5887 passed, 124 skipped, 2 xfailed, 1 xpassed in 12.34s",
            (2, 6014, 5887, 124, 2, 1),
        ),
        (
            "10 passed, 2 skipped in 1.23s",
            (2, 12, 10, 2, 0, 0),
        ),
        (
            "test_body.py: 999 passed, 1 xpassed\n10 passed, 2 skipped in 1.23s",
            (2, 12, 10, 2, 0, 0),
        ),
    ],
)
def test_run_pytest_summary_counts_terminal_states(
    tmp_path, monkeypatch, summary, expected
):
    mod = _load()
    calls = _stub_pytest(mod, monkeypatch, tmp_path, summary)

    assert mod.run_pytest_summary() == expected
    assert calls["cmd"] == [mod.sys.executable, "-m", "pytest", "-q"]
    assert "TEST_DATABASE_URL" not in calls["env"]


@pytest.mark.parametrize(
    ("returncode", "stdout"),
    [
        (1, "1 failed, 5886 passed, 124 skipped, 2 xfailed in 1.00s"),
        (0, "pytest: command not found"),
    ],
)
def test_run_pytest_summary_rejects_failure_or_unparseable_output(
    tmp_path, monkeypatch, returncode, stdout
):
    mod = _load()
    _stub_pytest(mod, monkeypatch, tmp_path, stdout, returncode=returncode)

    with pytest.raises(RuntimeError, match="pytest 未通过或输出无法解析"):
        mod.run_pytest_summary()


def test_render_stats_and_parse_include_xfailed_and_xpassed(monkeypatch):
    mod = _load()
    monkeypatch.setattr(mod.time, "strftime", lambda _fmt: "2026-12-23")

    rendered = mod._render_stats(2, 14, 10, 2, 1, 1)

    assert rendered == (
        "测试 2 个文件（**14 收集：10 通过 + 2 跳过 + 1 xfailed + 1 xpassed**"
        "——`pytest -q` 实测 2026-12-23）"
    )
    parsed = mod.STATS_PARSE_RE.search(rendered)
    assert parsed is not None
    assert parsed.groups() == ("2", "14", "10", "2", "1", "1", "2026-12-23")


def test_write_stats_migrates_legacy_block_and_check_stats_round_trips(
    tmp_path, monkeypatch
):
    mod = _load()
    backlog = tmp_path / "BACKLOG.md"
    backlog.write_text(
        "前言\n"
        "<!-- DOCS-STATS:BEGIN -->测试 2 个文件（**12 收集：10 通过 + 2 跳过**"
        "——`pytest -q` 实测 2026-12-22）<!-- DOCS-STATS:END -->\n"
        "后记\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(mod, "BACKLOG", backlog)
    monkeypatch.setattr(mod.time, "strftime", lambda _fmt: "2026-12-23")
    _stub_pytest(
        mod,
        monkeypatch,
        tmp_path,
        "10 passed, 2 skipped, 1 xfailed, 1 xpassed in 1.23s",
    )

    code, rendered = mod.write_stats()

    assert code == 0
    assert rendered == (
        "测试 2 个文件（**14 收集：10 通过 + 2 跳过 + 1 xfailed + 1 xpassed**"
        "——`pytest -q` 实测 2026-12-23）"
    )
    text = backlog.read_text(encoding="utf-8")
    assert text.startswith("前言\n")
    assert text.endswith("\n后记\n")
    assert text.count(rendered) == 1
    assert mod.STATS_PARSE_RE.search(text).groups() == (
        "2",
        "14",
        "10",
        "2",
        "1",
        "1",
        "2026-12-23",
    )
    assert mod.check_stats() == ([], mod.STATS_BEGIN_RE.search(text).group(0))
