"""Web 面板备份 API。公共脚手架见 ``tests/web_support.py``。"""

import gzip
import hashlib
import os
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from plugins.qq_agent_adapter import web
from tests.web_support import _clean_env as _clean_env
from tests.web_support import _client_ip as _client_ip


@pytest.mark.asyncio
async def test_cancel_verify_keeps_locks_until_worker_exits(tmp_path):
    import asyncio
    import threading
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from plugins.qq_agent_adapter import web_routes_core as core

    started = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()

    def verify(_):
        loop.call_soon_threadsafe(started.set)
        release.wait(5)

    lock = asyncio.Lock()
    ctx = SimpleNamespace(
        PREFIX="/x",
        _backup_settings=lambda: {"dir": tmp_path},
        _resolve_dir=Path,
        _find_backup=lambda *_: tmp_path / "fake",
        _verify_lock=lock,
        _backup_job={"running": False},
        _verify_backup_cached=verify,
        BackupChangedError=ValueError,
        _VERIFY_TIMEOUT=10,
    )
    app = FastAPI()
    core.mount(app, lambda: None, ctx)
    fn = next(r.endpoint for r in app.routes if r.path.endswith("/backup/verify"))
    task = asyncio.create_task(
        fn(SimpleNamespace(json=AsyncMock(return_value={"name": "fake"})))
    )
    try:
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert lock.locked()
        with pytest.raises(RuntimeError), core._backup_lock(tmp_path):
            pytest.fail("file lock released early")
    finally:
        release.set()
    await asyncio.wait_for(lock.acquire(), 2)
    lock.release()
    with core._backup_lock(tmp_path):
        pass


class TestBackupAPI:
    """备份面：只读列表 + 显式动作（校验/删除/下载/立即备份）。

    重点与其余 web 用例一致：门禁、白名单（不许 ``../``）、2FA 单次消费、
    最新一份保护、响应不含路径/密钥。
    """

    BACKUP = f"{web.PREFIX}/api/backup"
    RUN = f"{web.PREFIX}/api/backup/run"
    VERIFY = f"{web.PREFIX}/api/backup/verify"
    DELETE = f"{web.PREFIX}/api/backup/delete"
    DOWNLOAD = f"{web.PREFIX}/api/backup/download"

    def _mount_write(
        self,
        monkeypatch,
        tmp_path,
        write: str | None = "1",
        cidrs: str | None = "10.0.0.0/8",
    ):
        import asyncio

        d = tmp_path / "backups"
        d.mkdir()
        # mtime 显式错开：list_backups 按 mtime 倒序，同值则保持名字升序
        # （sorted 稳定）⇒ 两个文件背靠背写可能拿到同一个时间戳（WSL ext4
        # 实测必然相同、CI 上偶发），「最新一份是谁」会变成时钟粒度的函数。
        for i, day in enumerate(("22", "23")):
            p = d / f"agent-demo-2026-10-{day}.sql.gz"
            p.write_bytes(gzip.compress(b"-- fake dump\n"))
            stamp = time.time() - (2 - i) * 60
            os.utime(p, (stamp, stamp))
            p.with_name(p.name + ".sha256").write_text(
                hashlib.sha256(p.read_bytes()).hexdigest(), encoding="utf-8"
            )
        monkeypatch.setenv("AGENT_BACKUP_DIR", str(d))
        monkeypatch.setenv("AGENT_BACKUP_KEEP", "7")
        # conftest 会把 .env 注入的 DATABASE_URL 剥掉；立即备份需要它存在
        # （backup_database 已被 mock，不会真连库）。
        monkeypatch.setenv("DATABASE_URL", "postgresql://fake/db")
        monkeypatch.setenv("AGENT_WEB_TOKEN", "t0ken")
        monkeypatch.setenv("AGENT_WEB_ALLOW_CIDRS", cidrs)
        if write is None:
            monkeypatch.delenv("AGENT_WEB_WRITE", raising=False)
        else:
            monkeypatch.setenv("AGENT_WEB_WRITE", write)
        # 模块级 job/锁在测试间会串：job 清空，Lock 重建（避免绑定旧事件循环）。
        web._backup_job.update(
            running=False, started_at=0.0, last=None, last_error=None
        )
        web._backup_job.pop("_task", None)
        monkeypatch.setattr(web, "_backup_op_lock", asyncio.Lock())
        monkeypatch.setattr(web, "_verify_lock", asyncio.Lock())
        app = FastAPI()
        assert web.mount_web(app) is True
        # 走真实登录门（token+2FA）换会话；源 IP 落在白名单网段内
        c = _client_ip(app)
        return c, d

    def _post(self, c, url, body):
        return c.post(url, json=body)

    def _fake_backup(self, d):
        async def fake(db_url, out_dir, *, keep=7, mirror_dir=None):
            return {
                "path": str(d / "agent-demo-2026-10-24.sql.gz"),
                "strategy": "fake",
                "bytes": 10,
                "pruned": [],
                "mirrored": False,
            }

        return fake

    @staticmethod
    def _download_id(url: str) -> str:
        values = parse_qs(urlsplit(url).query).get("download_id", [])
        assert len(values) == 1
        return values[0]

    @classmethod
    def _download_cookie(cls, url: str) -> str:
        return f"{web._DOWNLOAD_COOKIE}_{cls._download_id(url)}"

    def _confirmed_download(self, c, name: str):
        first = self._post(c, self.DOWNLOAD, {"name": name})
        assert first.status_code == 200, first.text
        assert first.json()["need_confirm"] is True
        second = self._post(
            c,
            self.DOWNLOAD,
            {
                "name": name,
                "confirm_token": first.json()["confirm_token"],
                "confirm_nonce": first.json()["confirm_nonce"],
            },
        )
        assert second.status_code == 200, second.text
        return second

    @staticmethod
    def _replace_same_stat(path, data: bytes) -> None:
        """原子替换同名文件，并保持 size/mtime，确保身份不只依赖文件名。"""
        previous = path.stat()
        assert len(data) == previous.st_size
        replacement = path.with_name(f"{path.name}.replacement")
        replacement.write_bytes(data)
        os.utime(
            replacement,
            ns=(previous.st_atime_ns, previous.st_mtime_ns),
        )
        os.replace(replacement, path)

    def test_status_requires_auth_and_hides_paths(self, monkeypatch, tmp_path):
        c, d = self._mount_write(monkeypatch, tmp_path)
        anon = TestClient(c.app, client=("10.1.2.3", 5000))
        assert anon.get(self.BACKUP).status_code == 401
        r = c.get(self.BACKUP)
        assert r.status_code == 200
        data = r.json()
        names = [i["name"] for i in data["items"]]
        assert names == [
            "agent-demo-2026-10-23.sql.gz",
            "agent-demo-2026-10-22.sql.gz",
        ], "列表必须按 mtime 最新在前"
        assert data["latest"]["name"] == "agent-demo-2026-10-23.sql.gz"
        assert data["write_enabled"] is True
        assert data["items"][0]["has_sha256"] is True
        assert data["disk"]["free"] > 0
        assert "path" not in data["items"][0], "响应不得带绝对路径"
        assert "DATABASE_URL" not in r.text

    def test_write_gate_hides_actions_but_download_works(self, monkeypatch, tmp_path):
        c, _ = self._mount_write(monkeypatch, tmp_path, write=None)
        assert self._post(c, self.RUN, {}).status_code == 404, "写面未开启时路由不挂载"
        assert (
            self._post(
                c, self.DELETE, {"name": "agent-demo-2026-10-22.sql.gz"}
            ).status_code
            == 404
        )
        assert c.get(self.BACKUP).status_code == 200
        # 下载是只读面 + 独立 2FA，不依赖 AGENT_WEB_WRITE
        r = self._post(c, self.DOWNLOAD, {"name": "agent-demo-2026-10-22.sql.gz"})
        assert r.status_code == 200 and r.json()["need_confirm"] is True

    def test_run_two_step_completes_and_audits(self, monkeypatch, tmp_path):
        c, d = self._mount_write(monkeypatch, tmp_path)
        import agentcore.backup as backup_mod

        monkeypatch.setattr(backup_mod, "backup_database", self._fake_backup(d))
        r1 = self._post(c, self.RUN, {})
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        r2 = self._post(
            c,
            self.RUN,
            {
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200, r2.text
        data = c.get(self.BACKUP).json()
        for _ in range(40):
            if not data["job"]["running"]:
                break
            time.sleep(0.05)
            data = c.get(self.BACKUP).json()
        assert data["job"]["running"] is False
        assert data["job"]["last"]["name"] == "agent-demo-2026-10-24.sql.gz"
        assert data["job"]["last_error"] is None
        assert any(e["kind"] == "backup_run" for e in web._recent_events(50))

    def test_run_rejects_replay(self, monkeypatch, tmp_path):
        """challenge 单次消费：同 nonce 重放拒绝（2FA 已前移到登录，
        totp_code 字段被忽略也不影响防重放）。"""
        c, d = self._mount_write(monkeypatch, tmp_path)
        import agentcore.backup as backup_mod

        monkeypatch.setattr(backup_mod, "backup_database", self._fake_backup(d))
        r1 = self._post(c, self.RUN, {})
        body = {
            "confirm_token": r1.json()["confirm_token"],
            "confirm_nonce": r1.json()["confirm_nonce"],
        }
        assert self._post(c, self.RUN, body).status_code == 200
        replay = self._post(c, self.RUN, body)
        assert replay.status_code == 400
        assert replay.json()["detail"] == "confirm_reused"

    def test_delete_protects_latest_and_removes_sidecar(self, monkeypatch, tmp_path):
        c, d = self._mount_write(monkeypatch, tmp_path)
        latest = "agent-demo-2026-10-23.sql.gz"
        r1 = self._post(c, self.DELETE, {"name": latest})
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        r2 = self._post(
            c,
            self.DELETE,
            {
                "name": latest,
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 409
        assert r2.json()["detail"] == "latest_protected"

        old = "agent-demo-2026-10-22.sql.gz"
        r3 = self._post(c, self.DELETE, {"name": old})
        r4 = self._post(
            c,
            self.DELETE,
            {
                "name": old,
                "confirm_token": r3.json()["confirm_token"],
                "confirm_nonce": r3.json()["confirm_nonce"],
            },
        )
        assert r4.status_code == 200, r4.text
        assert not (d / old).exists()
        assert not (d / f"{old}.sha256").exists(), "sidecar 必须一起删"
        assert any(e["kind"] == "backup_delete" for e in web._recent_events(50))

    def test_verify_good_and_bad(self, monkeypatch, tmp_path):
        c, d = self._mount_write(monkeypatch, tmp_path)
        good = self._post(c, self.VERIFY, {"name": "agent-demo-2026-10-22.sql.gz"})
        assert good.status_code == 200
        assert good.json()["ok"] is True
        assert good.json()["checksum"] == "verified"

        bad = d / "agent-demo-2026-10-21.sql.gz"
        bad.write_bytes(b"not gzip")
        bad.with_name(bad.name + ".sha256").write_text(
            hashlib.sha256(b"not gzip").hexdigest(), encoding="utf-8"
        )
        r = self._post(c, self.VERIFY, {"name": bad.name})
        assert r.status_code == 200
        assert r.json()["ok"] is False

    def test_verify_cache_invalidates_on_same_name_file_replacement(
        self, monkeypatch, tmp_path
    ):
        c, d = self._mount_write(monkeypatch, tmp_path)
        import agentcore.backup as backup_mod

        original = backup_mod.verify_backup
        calls = []

        def counted(path):
            calls.append(Path(path).name)
            return original(path)

        monkeypatch.setattr(backup_mod, "verify_backup", counted)
        name = "agent-demo-2026-10-22.sql.gz"
        first = self._post(c, self.VERIFY, {"name": name})
        second = self._post(c, self.VERIFY, {"name": name})
        assert first.json()["ok"] is True and second.json()["ok"] is True
        assert calls == [name], "未变化的同一文件身份应命中校验缓存"

        path = d / name
        previous = path.stat()
        self._replace_same_stat(path, b"x" * previous.st_size)
        path.with_name(path.name + ".sha256").write_text(
            hashlib.sha256(path.read_bytes()).hexdigest(), encoding="utf-8"
        )
        replaced = self._post(c, self.VERIFY, {"name": name})
        assert replaced.status_code == 200
        assert replaced.json()["ok"] is False
        assert calls == [name, name], "同名同大小/mtime 替换必须重新校验"

    def test_download_two_step_headers_and_body(self, monkeypatch, tmp_path):
        c, d = self._mount_write(monkeypatch, tmp_path)
        name = "agent-demo-2026-10-22.sql.gz"
        r1 = self._post(c, self.DOWNLOAD, {"name": name})
        assert r1.status_code == 200
        assert r1.json()["need_confirm"] is True
        assert r1.json()["bytes"] == (d / name).stat().st_size
        r2 = self._post(
            c,
            self.DOWNLOAD,
            {
                "name": name,
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200, r2.text
        data = r2.json()
        assert data["ok"] is True and data["name"] == name
        assert data["download_url"].startswith(
            f"{web.PREFIX}/api/backup/download/file?download_id="
        )
        assert data["expires_in"] == 90
        cookie_name = self._download_cookie(data["download_url"])
        ticket = r2.cookies.get(cookie_name)
        assert ticket, "必须为每次下载下发独立 cookie 名的一次性票据"
        assert ticket not in data["download_url"], "票据本体不得进入 URL"
        set_cookie = r2.headers["set-cookie"]
        assert "HttpOnly" in set_cookie and "SameSite=lax" in set_cookie
        assert all(ticket not in str(event) for event in web._recent_events(50))
        # 第二段只回票据，文件由浏览器原生 GET 取（不再走 fetch+Blob）
        r3 = c.get(data["download_url"])
        assert r3.status_code == 200, r3.text
        assert r3.headers["content-type"].startswith("application/gzip")
        assert name in r3.headers["content-disposition"]
        assert r3.headers["cache-control"] == "no-store"
        assert r3.content == (d / name).read_bytes()
        assert any(e["kind"] == "backup_download" for e in web._recent_events(50))
        # 票据单次有效：把同一 ticket 重新塞回对应 cookie 再取一次，必须 403
        c.cookies.set(cookie_name, ticket)
        assert c.get(data["download_url"]).status_code == 403

    def test_download_file_requires_valid_ticket(self, monkeypatch, tmp_path):
        c, _ = self._mount_write(monkeypatch, tmp_path)
        url = f"{web.PREFIX}/api/backup/download/file"
        download_id = "a" * 16
        valid_query = f"{url}?download_id={download_id}"
        missing = c.get(valid_query)
        assert missing.status_code == 403
        assert missing.json()["detail"] == "download_ticket_invalid"
        c.cookies.set(web._download_cookie_name(download_id), "forged")
        forged = c.get(valid_query)
        assert forged.status_code == 403
        assert forged.json()["detail"] == "download_ticket_invalid"

    def test_download_file_rejects_invalid_query_shapes(self, monkeypatch, tmp_path):
        c, _ = self._mount_write(monkeypatch, tmp_path)
        url = f"{web.PREFIX}/api/backup/download/file"
        download_id = "a" * 16
        for query in (
            "",
            "?download_id=forged",
            f"?download_id={download_id}&download_id={download_id}",
            f"?download_id={download_id}&extra=1",
            f"?extra={download_id}",
            f"?download_id={download_id}&download_id=",
        ):
            response = c.get(f"{url}{query}")
            assert response.status_code == 422, query
            assert response.json()["detail"] == "invalid_download_id"

    def test_download_ticket_expires_and_binds_ip(self, monkeypatch, tmp_path):
        c, d = self._mount_write(monkeypatch, tmp_path)
        name = "agent-demo-2026-10-22.sql.gz"
        r1 = self._post(c, self.DOWNLOAD, {"name": name})
        r2 = self._post(
            c,
            self.DOWNLOAD,
            {
                "name": name,
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        ticket = r2.cookies.get(self._download_cookie(r2.json()["download_url"]))
        assert ticket
        # 过期票据：改成 1 秒前过期，必须拒绝
        web._download_tickets[ticket]["exp"] = time.time() - 1
        assert c.get(r2.json()["download_url"]).status_code == 403
        # 换来源 IP 的票据：即便拿着合法 ticket 也不能下
        ticket2 = web._issue_download_ticket(name, "10.99.99.99")
        download_id2 = web._download_tickets[ticket2]["id"]
        c.cookies.set(web._download_cookie_name(download_id2), ticket2)
        assert (
            c.get(
                f"{web.PREFIX}/api/backup/download/file?download_id={download_id2}"
            ).status_code
            == 403
        )

    def test_download_ticket_ip_binding_has_negative_cases(self):
        """M13（REVIEW-4d5c1b8..63f9444）：IP 绑定必须逐个形态钉死。

        上轮把条件从「双侧都非空且不等」改成严格相等，但引用的回归用例
        （上面那条）在旧实现下同样通过——加固处于无回归保护状态。这里直接打
        `_consume_download_ticket`，一空一非空两种混合态都必须拒。
        """
        name = "agent-demo-2026-10-22.sql.gz"
        # 签发时无 IP、消费时有 IP → 拒
        t1 = web._issue_download_ticket(name, "")
        assert web._consume_download_ticket(t1, "10.99.99.99") is None
        # 签发时有 IP、消费时无 IP → 拒
        t2 = web._issue_download_ticket(name, "10.99.99.99")
        assert web._consume_download_ticket(t2, "") is None
        # 双侧同空：双方都拿不到 client 地址，属「无信息」而非绕过
        t3 = web._issue_download_ticket(name, "")
        assert web._consume_download_ticket(t3, "") == name
        # 双侧同非空且相同 → 放行
        t4 = web._issue_download_ticket(name, "10.99.99.99")
        assert web._consume_download_ticket(t4, "10.99.99.99") == name
        # 票据一次性：消费过一次再消费必须 None
        assert web._consume_download_ticket(t4, "10.99.99.99") is None

    def test_download_accepts_challenge_after_2fa_dm_roundtrip(
        self, monkeypatch, tmp_path
    ):
        """线上回归（2026-10-25）：私聊取码花几分钟，challenge 不能先过期。

        原 30s 窗口小于 2FA 的 5 分钟滚动码：用户点下载拿到 challenge，再去
        QQ 私聊 bot 发 /2fa 取码，回来提交时已过期 → 400
        confirm_invalid_or_expired（线上日志实证提交间隔 35s）。窗口须覆盖
        这段往返，因此这里模拟 4 分钟后用同一 nonce 提交。"""
        c, d = self._mount_write(monkeypatch, tmp_path)
        name = "agent-demo-2026-10-22.sql.gz"
        r1 = self._post(c, self.DOWNLOAD, {"name": name})
        assert r1.status_code == 200
        cfg = web._backup_settings()
        path = web._find_backup(web._resolve_dir(cfg["dir"]), name)
        assert path is not None
        token = web._confirm_token(
            r1.json()["confirm_nonce"],
            f"backup:download:{name}",
            web._backup_confirmation_value(cfg, path),
            ts=int(time.time()) - 240,
        )
        r2 = self._post(
            c,
            self.DOWNLOAD,
            {
                "name": name,
                "confirm_token": token,
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200, r2.text
        assert c.get(r2.json()["download_url"]).content == (d / name).read_bytes()

    def test_download_rejects_traversal(self, monkeypatch, tmp_path):
        c, _ = self._mount_write(monkeypatch, tmp_path)
        for bad in (
            "../.env",
            "/etc/passwd",
            "agent-demo-2026-10-22.sql.gz.sha256",
            "..",
            "",
        ):
            r = self._post(c, self.DOWNLOAD, {"name": bad})
            assert r.status_code == 404, f"{bad!r} 不应被接受"

    def test_download_replay_rejected(self, monkeypatch, tmp_path):
        """下载的两段确认仍在（challenge 单次消费）；2FA 已前移到登录。"""
        c, _ = self._mount_write(monkeypatch, tmp_path)
        name = "agent-demo-2026-10-22.sql.gz"
        r1 = self._post(c, self.DOWNLOAD, {"name": name})
        body = {
            "name": name,
            "confirm_token": r1.json()["confirm_token"],
            "confirm_nonce": r1.json()["confirm_nonce"],
        }
        r2 = self._post(c, self.DOWNLOAD, body)
        assert r2.status_code == 200
        assert c.get(r2.json()["download_url"]).status_code == 200
        assert self._post(c, self.DOWNLOAD, body).status_code == 400

    def test_download_rejects_same_name_replacement_since_confirm(
        self, monkeypatch, tmp_path
    ):
        c, d = self._mount_write(monkeypatch, tmp_path)
        name = "agent-demo-2026-10-22.sql.gz"
        first = self._post(c, self.DOWNLOAD, {"name": name})
        path = d / name
        previous = path.stat()
        self._replace_same_stat(path, b"x" * previous.st_size)
        second = self._post(
            c,
            self.DOWNLOAD,
            {
                "name": name,
                "confirm_token": first.json()["confirm_token"],
                "confirm_nonce": first.json()["confirm_nonce"],
            },
        )
        assert second.status_code == 400
        assert second.json()["detail"] == "confirm_invalid_or_expired"
        assert path.read_bytes() == b"x" * previous.st_size

    def test_download_rejects_config_change_since_confirm(self, monkeypatch, tmp_path):
        c, _ = self._mount_write(monkeypatch, tmp_path)
        name = "agent-demo-2026-10-22.sql.gz"
        first = self._post(c, self.DOWNLOAD, {"name": name})
        monkeypatch.setenv("AGENT_BACKUP_KEEP", "8")
        second = self._post(
            c,
            self.DOWNLOAD,
            {
                "name": name,
                "confirm_token": first.json()["confirm_token"],
                "confirm_nonce": first.json()["confirm_nonce"],
            },
        )
        assert second.status_code == 400
        assert second.json()["detail"] == "confirm_invalid_or_expired"

    def test_download_ticket_rejects_replacement_after_issue(
        self, monkeypatch, tmp_path
    ):
        c, d = self._mount_write(monkeypatch, tmp_path)
        name = "agent-demo-2026-10-22.sql.gz"
        issued = self._confirmed_download(c, name)
        path = d / name
        previous = path.stat()
        self._replace_same_stat(path, b"x" * previous.st_size)
        downloaded = c.get(issued.json()["download_url"])
        assert downloaded.status_code == 409
        assert downloaded.json()["detail"] == "backup_changed"

    def test_download_tickets_are_isolated_across_tabs(self, monkeypatch, tmp_path):
        c, d = self._mount_write(monkeypatch, tmp_path)
        old = "agent-demo-2026-10-22.sql.gz"
        latest = "agent-demo-2026-10-23.sql.gz"
        first = self._confirmed_download(c, old)
        second = self._confirmed_download(c, latest)
        first_cookie = self._download_cookie(first.json()["download_url"])
        second_cookie = self._download_cookie(second.json()["download_url"])
        assert first_cookie != second_cookie
        assert first.cookies.get(first_cookie)
        assert second.cookies.get(second_cookie)

        # 两个 cookie 同时在浏览器 jar 中时，URL 只能选中自己对应的票据。
        first_download = c.get(first.json()["download_url"])
        assert first_download.status_code == 200, first_download.text
        assert first_download.content == (d / old).read_bytes()
        second_download = c.get(second.json()["download_url"])
        assert second_download.status_code == 200, second_download.text
        assert second_download.content == (d / latest).read_bytes()

    def test_download_url_rejects_mismatched_cookie(self, monkeypatch, tmp_path):
        c, _ = self._mount_write(monkeypatch, tmp_path)
        old = "agent-demo-2026-10-22.sql.gz"
        latest = "agent-demo-2026-10-23.sql.gz"
        first = self._confirmed_download(c, old)
        second = self._confirmed_download(c, latest)
        first_cookie = self._download_cookie(first.json()["download_url"])
        second_cookie = self._download_cookie(second.json()["download_url"])
        second_ticket = second.cookies.get(second_cookie)
        assert second_ticket
        c.cookies.set(second_cookie, second_ticket)
        c.cookies.pop(first_cookie, None)
        assert c.get(first.json()["download_url"]).status_code == 403
        # 错误搭配没有消费第一张票，补回对应 cookie 仍可按其 URL 下载。
        first_ticket = first.cookies.get(first_cookie)
        assert first_ticket
        c.cookies.set(first_cookie, first_ticket)
        assert c.get(first.json()["download_url"]).status_code == 200

    def test_delete_rejects_same_name_replacement_since_confirm(
        self, monkeypatch, tmp_path
    ):
        c, d = self._mount_write(monkeypatch, tmp_path)
        name = "agent-demo-2026-10-22.sql.gz"
        first = self._post(c, self.DELETE, {"name": name})
        path = d / name
        previous = path.stat()
        self._replace_same_stat(path, b"x" * previous.st_size)
        second = self._post(
            c,
            self.DELETE,
            {
                "name": name,
                "confirm_token": first.json()["confirm_token"],
                "confirm_nonce": first.json()["confirm_nonce"],
            },
        )
        assert second.status_code == 400
        assert path.exists()

    def test_delete_rejects_config_change_since_confirm(self, monkeypatch, tmp_path):
        c, d = self._mount_write(monkeypatch, tmp_path)
        name = "agent-demo-2026-10-22.sql.gz"
        first = self._post(c, self.DELETE, {"name": name})
        monkeypatch.setenv("AGENT_BACKUP_KEEP", "8")
        second = self._post(
            c,
            self.DELETE,
            {
                "name": name,
                "confirm_token": first.json()["confirm_token"],
                "confirm_nonce": first.json()["confirm_nonce"],
            },
        )
        assert second.status_code == 400
        assert (d / name).exists()

    def test_run_rejects_config_change_since_confirm(self, monkeypatch, tmp_path):
        c, d = self._mount_write(monkeypatch, tmp_path)
        import agentcore.backup as backup_mod

        calls = []

        async def fake(*args, **kwargs):
            calls.append((args, kwargs))
            return await self._fake_backup(d)(*args, **kwargs)

        monkeypatch.setattr(backup_mod, "backup_database", fake)
        first = self._post(c, self.RUN, {})
        monkeypatch.setenv("AGENT_BACKUP_KEEP", "8")
        second = self._post(
            c,
            self.RUN,
            {
                "confirm_token": first.json()["confirm_token"],
                "confirm_nonce": first.json()["confirm_nonce"],
            },
        )
        assert second.status_code == 400
        assert calls == []

    def test_expired_confirmation_is_rejected(self, monkeypatch, tmp_path):
        c, d = self._mount_write(monkeypatch, tmp_path)
        import agentcore.backup as backup_mod

        calls = []

        async def fake(*args, **kwargs):
            calls.append((args, kwargs))
            return await self._fake_backup(d)(*args, **kwargs)

        monkeypatch.setattr(backup_mod, "backup_database", fake)
        first = self._post(c, self.RUN, {})
        monkeypatch.setattr(web, "_WRITE_WINDOW", -1)
        second = self._post(
            c,
            self.RUN,
            {
                "confirm_token": first.json()["confirm_token"],
                "confirm_nonce": first.json()["confirm_nonce"],
            },
        )
        assert second.status_code == 400
        assert second.json()["detail"] == "confirm_invalid_or_expired"
        assert calls == []

    def test_page_has_backup_ui(self):
        for marker in (
            'id="tabBackup"',
            'id="backupView"',
            "function renderBackup",
            "function backupRun",
            "function backupVerify",
            "function backupDelete",
            "function backupDownload",
            "确认：下载备份",
            "a.href = data.download_url",
        ):
            assert marker in web._PAGE, marker


class TestBackupHardening:
    """M51/M52/M53/M55/L12/L13/M08/M09 的 Web 备份回归。"""

    def test_delete_removes_all_sidecar_variants(self, monkeypatch, tmp_path):
        api = TestBackupAPI()
        c, d = api._mount_write(monkeypatch, tmp_path)
        old = "agent-demo-2026-10-22.sql.gz"
        for suffix in (".sha256", ".schema.json", ".age.schema.json"):
            (d / f"{old}{suffix}").write_text(
                hashlib.sha256((d / old).read_bytes()).hexdigest()
                if suffix == ".sha256"
                else "{}",
                encoding="utf-8",
            )
        r1 = api._post(c, api.DELETE, {"name": old})
        r2 = api._post(
            c,
            api.DELETE,
            {
                "name": old,
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200, r2.text
        for suffix in ("", ".sha256", ".schema.json", ".age.schema.json"):
            assert not (d / f"{old}{suffix}").exists(), suffix

    @pytest.mark.skipif(__import__("os").name == "nt", reason="POSIX symlink semantics")
    def test_backup_symlink_not_listed_verified_or_downloadable(
        self, monkeypatch, tmp_path
    ):
        api = TestBackupAPI()
        c, d = api._mount_write(monkeypatch, tmp_path)
        secret = tmp_path / "outside-secret.txt"
        secret.write_text("SECRET-CONTENT-123", encoding="utf-8")
        link = d / "agent-demo-2026-10-20.sql.gz"
        link.symlink_to(secret)
        status = c.get(api.BACKUP).json()
        names = [i["name"] for i in status["items"]]
        assert link.name not in names
        rv = api._post(c, api.VERIFY, {"name": link.name})
        assert rv.status_code == 404
        rd = api._post(c, api.DOWNLOAD, {"name": link.name})
        assert rd.status_code == 404
        assert "SECRET-CONTENT-123" not in rv.text + rd.text
        from agentcore.backup import db_backup

        with pytest.raises(OSError):
            db_backup.file_identity(link)
        assert db_backup.verify_backup(link)["ok"] is False

    def test_verify_and_delete_mutex_with_backup_lock(self, monkeypatch, tmp_path):
        api = TestBackupAPI()
        c, d = api._mount_write(monkeypatch, tmp_path)
        from agentcore.backup.db_backup import _backup_lock

        old = "agent-demo-2026-10-22.sql.gz"
        with _backup_lock(d):
            rv = api._post(c, api.VERIFY, {"name": old})
            assert rv.status_code == 409 and rv.json()["detail"] == "backup_running"
            r1 = api._post(c, api.DELETE, {"name": old})
            assert r1.status_code == 200
            r2 = api._post(
                c,
                api.DELETE,
                {
                    "name": old,
                    "confirm_token": r1.json()["confirm_token"],
                    "confirm_nonce": r1.json()["confirm_nonce"],
                },
            )
            assert r2.status_code == 409
            assert r2.json()["detail"] == "backup_running"
            assert (d / old).exists()

    def test_verify_blocked_while_job_flag_running(self, monkeypatch, tmp_path):
        api = TestBackupAPI()
        c, d = api._mount_write(monkeypatch, tmp_path)
        web._backup_job["running"] = True
        try:
            r = api._post(c, api.VERIFY, {"name": "agent-demo-2026-10-22.sql.gz"})
            assert r.status_code == 409
            assert r.json()["detail"] == "backup_running"
        finally:
            web._backup_job["running"] = False

    def test_verify_timeout_returns_504(self, monkeypatch, tmp_path):
        import threading

        from plugins.qq_agent_adapter import web_routes_core as core

        api = TestBackupAPI()
        c, d = api._mount_write(monkeypatch, tmp_path)
        import agentcore.backup as backup_mod

        started = threading.Event()
        release = threading.Event()
        finished = threading.Event()

        def slow(_path):
            started.set()
            release.wait(timeout=5)
            finished.set()
            return {
                "ok": True,
                "kind": "pg_dump",
                "status": "ok",
                "checksum": "verified",
            }

        monkeypatch.setattr(backup_mod, "verify_backup", slow)
        monkeypatch.setenv("AGENT_WEB_VERIFY_TIMEOUT", "0.05")
        # 保持 TestClient portal 存活：请求线程超时返回 504 后不关闭事件循环，
        # 后台校验线程由 release 事件受控结束，再验证锁清理。
        with c:
            try:
                r = api._post(c, api.VERIFY, {"name": "agent-demo-2026-10-22.sql.gz"})
                assert r.status_code == 504
                assert r.json()["detail"] == "verify_timeout"
                assert started.wait(timeout=2)
                assert not finished.is_set()
                assert web._verify_lock.locked()
                with pytest.raises(RuntimeError), core._backup_lock(d):
                    pytest.fail("file lock released before verify worker exited")
            finally:
                release.set()
                assert finished.wait(timeout=2)
        assert not web._verify_lock.locked()
        with core._backup_lock(d):
            pass

    def test_identity_changes_on_inplace_same_size_mtime_restore(
        self, monkeypatch, tmp_path
    ):
        api = TestBackupAPI()
        _c, d = api._mount_write(monkeypatch, tmp_path)
        path = d / "agent-demo-2026-10-22.sql.gz"
        before = path.stat()
        ident_before = web._backup_file_identity(path)
        data = bytearray(path.read_bytes())
        data[0] ^= 0xFF
        with open(path, "r+b") as fh:
            fh.seek(0)
            fh.write(data)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        ident_after = web._backup_file_identity(path)
        assert ident_after != ident_before

    def test_login_whitelist_uses_real_client_ip_only(self, monkeypatch, tmp_path):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        d = tmp_path / "backups"
        d.mkdir()
        monkeypatch.setenv("AGENT_BACKUP_DIR", str(d))
        monkeypatch.setenv("AGENT_WEB_TOKEN", "t0ken")
        monkeypatch.setenv("AGENT_WEB_ALLOW_CIDRS", "198.51.100.0/24")
        monkeypatch.setenv("AGENT_WEB_TRUSTED_PROXIES", "10.0.0.0/8")
        monkeypatch.delenv("AGENT_WEB_WRITE", raising=False)
        import asyncio

        monkeypatch.setattr(web, "_backup_op_lock", asyncio.Lock())
        monkeypatch.setattr(web, "_verify_lock", asyncio.Lock())
        app = FastAPI()
        assert web.mount_web(app) is True
        ok = TestClient(
            app,
            headers={
                "Authorization": "Bearer t0ken",
                "X-Forwarded-For": "198.51.100.7",
            },
            client=("10.0.0.2", 5000),
        ).post(f"{web.PREFIX}/api/login", json={})
        assert ok.status_code == 200, ok.text
        denied = TestClient(
            app,
            headers={
                "Authorization": "Bearer t0ken",
                "X-Forwarded-For": "203.0.113.9",
            },
            client=("10.0.0.2", 5000),
        ).post(f"{web.PREFIX}/api/login", json={})
        assert denied.status_code == 403

    def test_audit_source_ip_uses_forwarded_client_ip(self, monkeypatch, tmp_path):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        d = tmp_path / "backups"
        d.mkdir()
        p = d / "agent-demo-2026-10-22.sql.gz"
        p.write_bytes(gzip.compress(b"-- fake dump\n"))
        p.with_name(p.name + ".sha256").write_text(
            hashlib.sha256(p.read_bytes()).hexdigest(), encoding="utf-8"
        )
        monkeypatch.setenv("AGENT_BACKUP_DIR", str(d))
        monkeypatch.setenv("AGENT_WEB_TOKEN", "t0ken")
        monkeypatch.setenv("AGENT_WEB_ALLOW_CIDRS", "198.51.100.0/24")
        monkeypatch.setenv("AGENT_WEB_TRUSTED_PROXIES", "10.0.0.0/8")
        monkeypatch.delenv("AGENT_WEB_WRITE", raising=False)
        import asyncio

        monkeypatch.setattr(web, "_backup_op_lock", asyncio.Lock())
        monkeypatch.setattr(web, "_verify_lock", asyncio.Lock())
        web._backup_job.update(
            running=False, started_at=0.0, last=None, last_error=None
        )
        app = FastAPI()
        assert web.mount_web(app) is True
        raw = TestClient(
            app,
            headers={
                "Authorization": "Bearer t0ken",
                "X-Forwarded-For": "198.51.100.7",
            },
            client=("10.0.0.2", 5000),
        )
        login = raw.post(f"{web.PREFIX}/api/login", json={})
        assert login.status_code == 200
        session = login.json()["session"]
        c = TestClient(
            app,
            headers={
                "Authorization": f"Bearer {session}",
                "X-Forwarded-For": "198.51.100.7",
            },
            client=("10.0.0.2", 5000),
        )
        r = c.post(f"{web.PREFIX}/api/backup/verify", json={"name": p.name})
        assert r.status_code == 200, r.text
        events = [e for e in web._recent_events(50) if e.get("kind") == "backup_verify"]
        assert events and events[0].get("source_ip") == "198.51.100.7"
