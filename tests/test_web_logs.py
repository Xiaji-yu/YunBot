"""Web 面板日志视图。公共脚手架见 ``tests/web_support.py``。"""

import os
import re

import pytest
from fastapi.testclient import TestClient

from plugins.qq_agent_adapter import web
from tests.web_support import _clean_env as _clean_env
from tests.web_support import _client as _client
from tests.web_support import _mount as _mount


class TestLogsView:
    """日志查看（/api/logs*）：文件白名单、tail 行对齐、增量游标、过滤、下载。

    内容口径（D4，2026-09-29 管理员决策）：**原始日志不脱敏**——matcher 的
    [msg]/[reply] 行含消息正文前 200 字，这是与"响应体不含消息正文"不变量之间
    显式批准的例外；有一条用例专门把"不脱敏"钉成回归。
    """

    URL = f"{web.PREFIX}/api/logs"

    @pytest.fixture
    def logdir(self, monkeypatch, tmp_path):
        """临时日志目录 + 已挂载的 app。"""
        d = tmp_path / "logs"
        d.mkdir()
        monkeypatch.setenv("AGENT_LOG_DIR", str(d))
        return d

    def _write(self, logdir, name, text):
        p = logdir / name
        p.write_text(text, encoding="utf-8")
        return p

    def _get(self, monkeypatch, query, **mount_kw):
        app = _mount(monkeypatch, **mount_kw)
        return _client(app)[0].get(self.URL + query)

    def test_files_list_whitelisted_only(self, logdir, monkeypatch):
        self._write(logdir, "agent.log", "x")
        self._write(logdir, "agent.log.2026-09-20", "y")
        self._write(logdir, "junk.txt", "z")
        self._write(logdir, "agent.log.evil", "w")
        app = _mount(monkeypatch)
        c, _ = _client(app)
        d = c.get(f"{web.PREFIX}/api/logs/files").json()
        names = {f["name"] for f in d["files"]}
        assert names == {"agent.log", "agent.log.2026-09-20"}
        current = [f for f in d["files"] if f["name"] == "agent.log"]
        assert current and current[0]["current"] is True

    def test_traversal_rejected(self, logdir, monkeypatch):
        self._write(logdir, "agent.log", "x")
        for bad in ("../../etc/passwd", "/etc/passwd", "agent.log/../../x", ""):
            r = self._get(monkeypatch, f"?file={bad}")
            assert r.status_code == 200  # 路由不炸
            assert r.json()["lines"] == [] and r.json()["errors"], bad

    def test_download_traversal_rejected(self, logdir, monkeypatch):
        app = _mount(monkeypatch)
        r = _client(app)[0].get(f"{web.PREFIX}/api/logs/download?file=../../secrets")
        assert r.status_code == 400

    def test_tail_and_structured_parse(self, logdir, monkeypatch):
        self._write(
            logdir,
            "agent.log",
            "2026-09-28 15:45:18,806 INFO plugins.qq_agent_adapter.matcher: [msg] hello\n"
            "2026-09-28 15:45:19,001 ERROR agentcore.llm.client: boom\n"
            "Traceback (most recent call last):\n"
            '  File "x.py", line 1\n'
            "ValueError: bad\n",
        )
        d = self._get(monkeypatch, "?file=agent.log").json()
        assert d["errors"] == [] and d["returned"] == 2
        first, second = d["lines"]
        assert first["level"] == "INFO" and "hello" in first["msg"]
        assert second["level"] == "ERROR"
        # 异常栈续行归并进上一条，不丢行
        assert "Traceback" in second["msg"] and "ValueError" in second["msg"]

    def test_tail_alignment_no_partial_line(self, logdir, monkeypatch):
        """窗口切在半行上：首残行必须丢弃，页面不出现半个时间戳。"""
        line1 = "2026-09-28 10:00:00,000 INFO m: " + "A" * 2000 + "\n"
        line2 = "2026-09-28 10:00:01,000 INFO m: short\n"
        self._write(logdir, "agent.log", line1 + line2)
        # bytes 恰好切在 line1 中间（>1024 下限，钳制不掩盖）
        d = self._get(monkeypatch, f"?file=agent.log&bytes={len(line1) - 5}").json()
        assert d["truncated"] is True
        assert all(x["ts"].startswith("2026-") for x in d["lines"])
        assert d["lines"][0]["msg"].startswith("short")
        # 行对齐记账：start_offset 必须落在首条完整行的行首（=line1 的长度），
        # 否则增量游标会从半行中间续读（解析器归并恰好兜住显示，偏移却已失真）
        assert d["start_offset"] == len(line1), d["start_offset"]

    def test_after_cursor_increment(self, logdir, monkeypatch):
        p = self._write(logdir, "agent.log", "2026-09-28 10:00:00,000 INFO m: one\n")
        d = self._get(monkeypatch, "?file=agent.log").json()
        assert d["returned"] == 1
        with open(p, "a", encoding="utf-8") as f:
            f.write("2026-09-28 10:00:01,000 INFO m: two\n")
        d2 = self._get(monkeypatch, f"?file=agent.log&after={d['end_offset']}").json()
        assert d2["returned"] == 1 and d2["lines"][0]["msg"] == "two"
        assert d2["reset"] is False

    def test_after_cursor_reset_on_rotation(self, logdir, monkeypatch):
        self._write(logdir, "agent.log", "2026-09-28 10:00:00,000 INFO m: old\n")
        d = self._get(monkeypatch, "?file=agent.log").json()
        # 模拟轮转：文件被换新且更小
        self._write(logdir, "agent.log", "2026-09-28 11:00:00,000 INFO m: new\n")
        d2 = self._get(
            monkeypatch, f"?file=agent.log&after={d['end_offset'] + 5000}"
        ).json()
        assert d2["reset"] is True
        assert d2["lines"][0]["msg"] == "new"  # 轮转后读到的是新文件内容

    def test_filters_matrix(self, logdir, monkeypatch):
        self._write(
            logdir,
            "agent.log",
            "2026-09-28 10:00:00,000 INFO plugins.qq_agent_adapter.matcher: [msg] alpha\n"
            "2026-09-28 10:00:01,000 WARNING agentcore.llm.client: beta\n"
            "2026-09-28 10:00:02,000 ERROR plugins.qq_agent_adapter.outbound: gamma\n",
        )
        q = "?file=agent.log&level=WARNING,ERROR"
        d = self._get(monkeypatch, q).json()
        assert [x["level"] for x in d["lines"]] == ["WARNING", "ERROR"]
        d = self._get(
            monkeypatch, "?file=agent.log&module=plugins.qq_agent_adapter"
        ).json()
        assert len(d["lines"]) == 2 and "agentcore.llm" not in {
            x["logger"] for x in d["lines"]
        }
        d = self._get(monkeypatch, "?file=agent.log&grep=gamma").json()
        assert len(d["lines"]) == 1 and d["lines"][0]["msg"].endswith("gamma")

    def test_grep_too_long_400(self, monkeypatch):
        r = self._get(monkeypatch, f"?file=agent.log&grep={'x' * 101}")
        assert r.status_code == 400

    def test_raw_logs_not_redacted(self, logdir, monkeypatch):
        """内容口径 C 的回归锚点：text= 载荷必须原样返回（不脱敏是显式决策）。"""
        secret_line = (
            "2026-09-28 15:45:18,806 INFO plugins.qq_agent_adapter.matcher: "
            "[msg] group:1 | user=2 | text=这是用户的原话内容\n"
        )
        self._write(logdir, "agent.log", secret_line)
        d = self._get(monkeypatch, "?file=agent.log").json()
        assert "这是用户的原话内容" in d["lines"][0]["msg"]

    def test_download_happy_and_audit(self, logdir, monkeypatch):
        from agentcore.diagnostics import clear as _clear
        from agentcore.diagnostics import recent as _recent

        self._write(logdir, "agent.log", "hello log\n")
        app = _mount(monkeypatch)
        _clear()
        try:
            r = _client(app)[0].get(f"{web.PREFIX}/api/logs/download?file=agent.log")
            assert r.status_code == 200
            assert "agent.log" in r.headers.get("content-disposition", "")
            assert "hello log" in r.text
            assert r.headers.get("cache-control") == "no-store"
            events = _recent(5)
            assert events[0]["source_ip"] == "testclient"
            assert events[0]["kind"] == "logs_downloaded"
            assert events[0]["file"] == "agent.log"
            assert "hello" not in str(events[0])  # 审计不含内容
        finally:
            _clear()

    def test_download_size_cap(self, logdir, monkeypatch):
        self._write(logdir, "agent.log", "x" * 100)
        monkeypatch.setattr(web, "_LOG_DOWNLOAD_MAX", 10)
        r = _client(_mount(monkeypatch))[0].get(
            f"{web.PREFIX}/api/logs/download?file=agent.log"
        )
        assert r.status_code == 400

    def test_logs_gate_same_as_settings(self, monkeypatch):
        app = _mount(monkeypatch)
        assert TestClient(app).get(self.URL).status_code == 401
        assert TestClient(app).get(self.URL + "/download").status_code == 401

    def test_logs_tab_wired_in_page(self):
        assert 'id="tabLogs"' in web._PAGE
        assert 'id="logsView"' in web._PAGE
        assert "renderLogs" in web._PAGE
        assert "api/logs" in web._PAGE

    def test_auto_refresh_appends_not_replaces(self):
        """线上反馈（2026-09-30）：勾选自动刷新后只剩 0–2 行。

        根因：增量轮询（after=游标）也走 innerHTML 整体替换，历史窗口被冲掉。
        护栏：增量必须 appendChild + DOM 上限；全量窗口仍 replaceChildren；
        日志行走 textContent（正文不可信，不拼 HTML）。
        """
        src = web._PAGE
        assert "appendChild" in src, "增量轮询必须追加行"
        assert "LOG_DOM_CAP" in src, "追加模式必须有 DOM 行数上限"
        assert "replaceChildren" in src, "全量窗口（手动刷新）仍走整体替换"
        assert "logph" in src, "空态占位需可被追加前清除"
        assert "div.textContent = x.ts" in src, "日志行必须用 textContent 构建"
        # REVIEW-de09478..workdir L5：轮转（reset）时增量必须退回整体替换，
        # 否则新文件尾窗接在旧文件行后（两文件 DOM 混排）
        assert "logState.after > 0 && !d.reset" in src, (
            "reset（轮转/截断）时禁止增量追加"
        )
        # REVIEW-de09478..workdir L5：在途互斥，防响应 >5s 时同批行追加两次。
        # 断言必须钉在**守卫语句本体**（`if (logInFlight) return;`）——旧断言
        # 只查 "logInFlight" 这个子串，而它同时出现在赋值/复位处：把整行守卫
        # 删掉测试依然绿（恒真断言）。钉语句后，删守卫 = 删子串 = 必然失败。
        assert "if (logInFlight) return;" in src, (
            "自动刷新轮询必须在发起前做在途互斥（守卫语句本体必须在位）"
        )
        # 守卫必须真的包住请求发起：赋值紧跟其后（否则 return 后不会再有人复位，
        # mutex 一旦误入 true 就永久卡死轮询——方向相反的恒真也要防）
        assert re.search(
            r"if \(logInFlight\) return;\s*\n\s*logInFlight = true;", src
        ), "互斥置位必须紧跟在守卫之后"


class TestLogsHardening:
    """M51/M59/M60/L06/L11/L26 回归。"""

    URL = f"{web.PREFIX}/api/logs"

    @pytest.fixture
    def logdir(self, monkeypatch, tmp_path):
        d = tmp_path / "logs"
        d.mkdir()
        monkeypatch.setenv("AGENT_LOG_DIR", str(d))
        return d

    def _write(self, logdir, name, text):
        p = logdir / name
        p.write_text(text, encoding="utf-8")
        return p

    def _get(self, monkeypatch, query):
        app = _mount(monkeypatch)
        return _client(app)[0].get(self.URL + query)

    def test_returned_always_present(self, logdir, monkeypatch):
        self._write(
            logdir,
            "agent.log",
            "2026-09-28 10:00:00,000 INFO m: line\n",
        )
        bad = self._get(monkeypatch, "?file=../../x").json()
        assert bad["returned"] == 0 and bad["lines"] == [] and bad["errors"]
        # 末尾半行未换行：不推进游标，但仍必须返回 returned=0
        d = self._get(monkeypatch, "?file=agent.log").json()
        p = logdir / "agent.log"
        with open(p, "a", encoding="utf-8") as fh:
            fh.write("2026-09-28 10:00:01,000 INFO m: partial")
        d2 = self._get(monkeypatch, f"?file=agent.log&after={d['end_offset']}").json()
        assert d2["returned"] == 0
        assert d2["end_offset"] == d["end_offset"]
        assert "returned" in d2 and "start_offset" in d2

    def test_incremental_long_line_not_stalled(self, logdir, monkeypatch):
        p = self._write(
            logdir,
            "agent.log",
            "2026-09-28 10:00:00,000 INFO m: first\n",
        )
        d = self._get(monkeypatch, "?file=agent.log").json()
        line = "2026-09-28 10:00:01,000 INFO m: " + "L" * 5000 + "\n"
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(line)
        d2 = self._get(
            monkeypatch,
            f"?file=agent.log&after={d['end_offset']}&bytes=1024",
        ).json()
        assert d2["returned"] == 1
        assert len(d2["lines"][0]["msg"]) >= 5000
        assert d2["end_offset"] == d["end_offset"] + len(line.encode())
        assert d2["errors"] == []

    def test_incremental_oversized_line_skipped_and_advances(self, logdir, monkeypatch):
        from plugins.qq_agent_adapter import web_logs

        monkeypatch.setattr(web_logs, "_LOG_LINE_MAX", 200)
        p = self._write(logdir, "agent.log", "2026-09-28 10:00:00,000 INFO m: ok\n")
        d = self._get(monkeypatch, "?file=agent.log").json()
        huge = "2026-09-28 10:00:01,000 INFO m: " + "X" * 500 + "\n"
        good = "2026-09-28 10:00:02,000 INFO m: after\n"
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(huge + good)
        d2 = self._get(monkeypatch, f"?file=agent.log&after={d['end_offset']}").json()
        assert d2["end_offset"] == d["end_offset"] + len(huge.encode())
        assert d2["returned"] == 0
        assert d2["truncated"] is True
        assert "line_truncated" in d2["errors"]
        d3 = self._get(monkeypatch, f"?file=agent.log&after={d2['end_offset']}").json()
        assert d3["returned"] == 1 and d3["lines"][0]["msg"] == "after"

    def test_incremental_reset_on_generation_change_when_new_file_larger(
        self, logdir, monkeypatch
    ):
        p = self._write(
            logdir,
            "agent.log",
            "2026-09-28 10:00:00,000 INFO m: old1\n"
            "2026-09-28 10:00:01,000 INFO m: old2\n",
        )
        d = self._get(monkeypatch, "?file=agent.log").json()
        gen = d["generation"]
        assert gen and d["file_identity"] == gen
        # 原地截断重写（同 inode）且新文件更大：必须凭 generation 识别轮转
        new_text = "".join(
            f"2026-09-28 11:00:0{i},000 INFO m: new{i}\n" for i in range(6)
        )
        assert len(new_text.encode()) > d["end_offset"]
        p.write_text(new_text, encoding="utf-8")
        d2 = self._get(
            monkeypatch,
            f"?file=agent.log&after={d['end_offset']}&generation={gen}",
        ).json()
        assert d2["reset"] is True
        assert [x["msg"] for x in d2["lines"]] == [f"new{i}" for i in range(6)]
        assert d2["generation"] != gen

    def test_incremental_non_line_boundary_resets(self, logdir, monkeypatch):
        self._write(
            logdir,
            "agent.log",
            "2026-09-28 10:00:00,000 INFO m: abcdef\n",
        )
        d = self._get(monkeypatch, "?file=agent.log").json()
        d2 = self._get(
            monkeypatch, f"?file=agent.log&after={max(1, d['end_offset'] - 2)}"
        ).json()
        assert d2["reset"] is True

    def test_tail_start_offset_bytes_crlf_and_invalid_level(self, logdir, monkeypatch):
        line1 = "2026-09-28 10:00:00,000 INFO m: " + "中文" * 500 + "\r\n"
        line2 = "2026-09-28 10:00:01,000 INFO m: tail\r\n"
        self._write(logdir, "agent.log", line1 + line2)
        d = self._get(monkeypatch, "?file=agent.log&bytes=1200").json()
        assert d["start_offset"] == len(line1.encode("utf-8"))
        assert d["lines"][-1]["msg"] == "tail"
        assert all("\r" not in x["msg"] for x in d["lines"])
        bad = self._get(monkeypatch, "?file=agent.log&level=BOGUS")
        assert bad.status_code == 422

    @pytest.mark.skipif(os.name == "nt", reason="POSIX symlink semantics")
    def test_symlink_log_rejected_everywhere(self, logdir, monkeypatch, tmp_path):
        target = tmp_path / "outside-secret.txt"
        target.write_text("SECRET-LOG-123\n", encoding="utf-8")
        (logdir / "agent.log").symlink_to(target)
        app = _mount(monkeypatch)
        c, _ = _client(app)
        files = c.get(f"{web.PREFIX}/api/logs/files").json()["files"]
        assert all(f["name"] != "agent.log" for f in files)
        d = c.get(self.URL + "?file=agent.log").json()
        assert d["lines"] == [] and d["errors"] and d["returned"] == 0
        r = c.get(f"{web.PREFIX}/api/logs/download?file=agent.log")
        assert r.status_code == 404
        assert "SECRET-LOG-123" not in r.text
