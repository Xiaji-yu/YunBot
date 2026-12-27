"""cron 共享更新服务：部分更新、下次时间策略与并发不丢任务。"""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from agentcore.scheduler import jobs as jobs_mod
from agentcore.scheduler.cron_service import apply_update, preview_update


def _raw(jid: str, **over) -> dict:
    raw = {
        "id": jid,
        "name": f"任务-{jid}",
        "enabled": True,
        "schedule": {"kind": "cron", "expr": "0 9 * * *", "tz": "Asia/Shanghai"},
        "payload": {
            "kind": "agent_turn",
            "message": "旧内容",
            "channel": "onebot",
            "to": "private:10000",
        },
    }
    raw.update(over)
    return raw


def _seed(tmp_path, *ids: str):
    p = tmp_path / "jobs.json"
    jobs, errors = jobs_mod.parse_jobs({"jobs": [_raw(jid) for jid in ids]})
    assert not errors
    jobs_mod.save(jobs, p)
    return p


def test_update_keeps_invalid_siblings(tmp_path):
    p = tmp_path / "jobs.json"
    raw = {"jobs": [_raw("a"), {"id": "repair"}]}
    p.write_text(json.dumps(raw))
    with pytest.raises(jobs_mod.JobsError):
        apply_update("a", {"name": "new"}, jobs_path=p)
    assert json.loads(p.read_text()) == raw


def test_update_rejects_recreated_job(tmp_path):
    p = _seed(tmp_path, "a")
    change = {"name": "new"}
    preview = preview_update("a", change, jobs_path=p)
    jobs_mod.save([], p)
    _seed(tmp_path, "a")
    with pytest.raises(jobs_mod.JobsError, match="预览"):
        apply_update("a", change, jobs_path=p, expected_before=preview["before"])


def test_once_schedule_requires_matching_instant(tmp_path):
    p = _seed(tmp_path, "a")
    ts = (int(time.time() / 86400) + 2) * 86400000
    apply_update(
        "a",
        {"cron": "0 0 * * *", "tz": "UTC", "delete_after_run": True, "once_at_ms": ts},
        jobs_path=p,
    )
    with pytest.raises(jobs_mod.JobsError, match="once_at_ms"):
        preview_update("a", {"cron": "0 12 * * *"}, jobs_path=p)
    apply_update("a", {"cron": "0 12 * * *", "once_at_ms": ts + 43200000}, jobs_path=p)
    assert jobs_mod.load(p)[0][0].next_run_at_ms == ts + 43200000


def test_partial_content_update_preserves_next_and_other_jobs(tmp_path):
    p = _seed(tmp_path, "a", "b")
    jobs_mod.set_next_run("a", 9999999999999, p)
    jobs_mod.set_next_run("b", 8888888888888, p)

    apply_update("a", {"message": "新内容", "to": "group:1051425116"}, jobs_path=p)

    jobs, _ = jobs_mod.load(p)
    assert [j.id for j in jobs] == ["a", "b"]
    assert jobs[0].message == "新内容"
    assert jobs[0].to == "group:1051425116"
    assert jobs[0].name == "任务-a"
    assert jobs[0].next_run_at_ms == 9999999999999
    assert jobs[1].message == "旧内容"
    assert jobs[1].next_run_at_ms == 8888888888888


def test_schedule_update_recomputes_next_run(tmp_path):
    p = _seed(tmp_path, "a")
    jobs_mod.set_next_run("a", 1, p)

    apply_update("a", {"cron": "30 10 * * *"}, jobs_path=p)

    jobs, _ = jobs_mod.load(p)
    assert jobs[0].cron == "30 10 * * *"
    assert jobs[0].next_run_at_ms > int(time.time() * 1000)


def test_preview_does_not_write_and_confirm_rejects_stale_preview(tmp_path):
    p = _seed(tmp_path, "a")
    before = p.read_text(encoding="utf-8")
    preview = preview_update("a", {"message": "新内容"}, jobs_path=p)
    assert p.read_text(encoding="utf-8") == before

    apply_update("a", {"name": "别人先改了"}, jobs_path=p)
    with pytest.raises(jobs_mod.JobsError, match="预览后已被修改"):
        apply_update(
            "a",
            {"message": "新内容"},
            jobs_path=p,
            expected_before=preview["before"],
        )
    jobs, _ = jobs_mod.load(p)
    assert jobs[0].message == "旧内容"


def test_concurrent_updates_are_serialized_and_do_not_lose_jobs(tmp_path, monkeypatch):
    p = _seed(tmp_path, "a", "b")
    real_load = jobs_mod.load
    real_save = jobs_mod.save
    events: list[str] = []
    start = threading.Barrier(2)

    def slow_load(*args, **kwargs):
        result = real_load(*args, **kwargs)
        time.sleep(0.05)  # 放大无锁时的 load→save 交错窗口
        events.append("load")
        return result

    def logged_save(*args, **kwargs):
        events.append("save")
        return real_save(*args, **kwargs)

    monkeypatch.setattr(jobs_mod, "load", slow_load)
    monkeypatch.setattr(jobs_mod, "save", logged_save)

    def update(jid: str):
        start.wait()
        apply_update(jid, {"message": f"new-{jid}"}, jobs_path=p)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(update, ("a", "b")))

    jobs, _ = jobs_mod.load(p)
    assert {j.id: j.message for j in jobs} == {"a": "new-a", "b": "new-b"}
    assert events[:4] == ["load", "save", "load", "save"], events


def test_invalid_changes_are_rejected_without_write(tmp_path):
    p = _seed(tmp_path, "a")
    before = p.read_text(encoding="utf-8")
    for changes in (
        {"id": "b"},
        {"cron": "not a cron"},
        {"to": "group:abc"},
        {"message": ""},
        {"owner": "cron:fake"},
    ):
        with pytest.raises(jobs_mod.JobsError):
            apply_update("a", changes, jobs_path=p)
    assert p.read_text(encoding="utf-8") == before
    assert json.loads(before)["jobs"][0]["payload"]["message"] == "旧内容"


def test_targets_update_preserves_next_and_other_jobs(tmp_path):
    p = _seed(tmp_path, "a", "b")
    jobs_mod.set_next_run("a", 9999999999999, p)
    jobs_mod.set_next_run("b", 8888888888888, p)

    apply_update(
        "a",
        {"targets": ["private:10000", "group:1051425116", "private:10000"]},
        jobs_path=p,
    )

    jobs, _ = jobs_mod.load(p)
    assert jobs[0].targets == ["private:10000", "group:1051425116"]
    assert jobs[0].to == "private:10000"
    assert jobs[0].next_run_at_ms == 9999999999999
    assert jobs[1].targets == []
    assert jobs[1].next_run_at_ms == 8888888888888


def test_targets_update_can_collapse_back_to_single_to(tmp_path):
    p = _seed(tmp_path, "a")
    apply_update("a", {"targets": ["private:10000", "group:1051425116"]}, jobs_path=p)
    apply_update("a", {"targets": ["group:1051425116"]}, jobs_path=p)
    jobs, _ = jobs_mod.load(p)
    assert jobs[0].targets == []
    assert jobs[0].to == "group:1051425116"
    raw = json.loads(p.read_text(encoding="utf-8"))["jobs"][0]["payload"]
    assert raw["to"] == "group:1051425116" and "targets" not in raw


def test_invalid_targets_changes_rejected_without_write(tmp_path):
    p = _seed(tmp_path, "a")
    before = p.read_text(encoding="utf-8")
    for changes in (
        {"targets": []},
        {"targets": ["private:abc"]},
        {"targets": [f"private:{10000 + i}" for i in range(9)]},
        {"to": "private:10000", "targets": ["group:1051425116"]},
    ):
        with pytest.raises(jobs_mod.JobsError):
            apply_update("a", changes, jobs_path=p)
    assert p.read_text(encoding="utf-8") == before
