"""Web 面板人格（persona）视图、群人格与删除守卫。公共脚手架见 ``tests/web_support.py``。"""

from pathlib import Path

from plugins.qq_agent_adapter import web
from tests.test_web_settings_write import TestSettingsWrite as _TestSettingsWrite
from tests.web_support import _clean_env as _clean_env


class TestPersonaWeb:
    """人格导入/编辑/删除（web 写面）：两段确认 + 审计 + 覆盖备份 + default 拒删。

    变异锚点：去掉 _NAME_RE 预校验、去掉覆盖备份、去掉 default 拒删、
    去掉 _consume_confirm，都必须有用例红。
    """

    SAVE = f"{web.PREFIX}/api/personas/save"
    DELETE = f"{web.PREFIX}/api/personas/delete"
    LIST = f"{web.PREFIX}/api/personas"

    @staticmethod
    def _pm(monkeypatch, tmp_path):
        from types import SimpleNamespace

        import nonebot

        from agentcore.memory.store import InMemoryMemoryStore
        from agentcore.personas import PersonaManager

        pm = PersonaManager(tmp_path / "personas")
        memory = InMemoryMemoryStore()
        # 测试环境 nonebot 未 init（get_driver 抛 ValueError）：注入假 driver，
        # 走与生产相同的 getattr(driver, "_agent_*") 路径
        monkeypatch.setattr(
            nonebot,
            "_driver",
            SimpleNamespace(_agent_persona_manager=pm, _agent_memory=memory),
        )
        return pm

    def _mount(self, monkeypatch, tmp_path, **kw):
        return _TestSettingsWrite()._mount_write(monkeypatch, tmp_path, **kw)

    def _save(self, c, **kw):
        body = {"name": "tester", "description": "测试人格", "body": "你是测试员。"}
        body.update(kw)
        r1 = c.post(self.SAVE, json=body)
        assert r1.status_code == 200, r1.text
        data = r1.json()
        assert data.get("need_confirm") is True
        r2 = c.post(
            self.SAVE,
            json={
                **body,
                "confirm_token": data["confirm_token"],
                "confirm_nonce": data["confirm_nonce"],
            },
        )
        return r2

    # ---- 只读面 ----

    def test_list_and_detail(self, monkeypatch, tmp_path):
        pm = self._pm(monkeypatch, tmp_path)
        pm.save("tester", description="测试人格", body="你是测试员。")
        c, _ = self._mount(monkeypatch, tmp_path, write=None)  # 只读 mount 也可见
        d = c.get(self.LIST).json()
        assert [p["name"] for p in d["personas"]] == ["tester"]
        assert d["personas"][0]["description"] == "测试人格"
        assert d["write_enabled"] is False  # 写面未开：列表照常，写入入口关闭
        assert d["dir"] == str(pm.dir)
        detail = c.get(f"{self.LIST}/detail/tester").json()
        assert detail["body"] == "你是测试员。"
        assert c.get(f"{self.LIST}/detail/nope").status_code == 404
        # 非法名（路径字符/空格）走 get 的 _NAME_RE → 404，不碰盘
        assert c.get(f"{self.LIST}/detail/bad%20name").status_code == 404

    def test_list_and_detail_expose_revision_and_effective_default(
        self, monkeypatch, tmp_path
    ):
        pm = self._pm(monkeypatch, tmp_path)
        pm.save("tester", description="测试人格", body="第一版")
        pm.save("assistant", description="前端默认", body="前端默认正文", default=True)
        pm.save("env_default", description="环境默认", body="默认正文")
        monkeypatch.setenv("PERSONAS_DEFAULT", "env_default")
        c, _ = self._mount(monkeypatch, tmp_path, write=None)

        listing = c.get(self.LIST).json()
        assert listing["effective_default_known"] is True
        assert listing["effective_default"] == "env_default"
        summaries = {item["name"]: item for item in listing["personas"]}
        assert summaries["assistant"]["default"] is True
        assert summaries["assistant"]["effective_default"] is False
        assert summaries["tester"]["effective_default"] is False
        assert summaries["env_default"]["effective_default"] is True
        revision = summaries["tester"]["revision"]
        assert isinstance(revision, str) and len(revision) == 64

        detail = c.get(f"{self.LIST}/detail/tester").json()
        assert detail["revision"] == revision
        assert detail["effective_default"] is False
        assert (
            c.get(f"{self.LIST}/detail/env_default").json()["effective_default"] is True
        )

        pm.save("tester", description="测试人格", body="第二版")
        changed = c.get(f"{self.LIST}/detail/tester").json()
        assert changed["revision"] != revision

    def test_list_without_manager_degrades(self, monkeypatch, tmp_path):
        """driver 上没有 persona manager：空列表 + write_enabled，绝不 500。"""
        c, _ = self._mount(monkeypatch, tmp_path)
        d = c.get(self.LIST).json()
        assert d["personas"] == [] and d["dir"] is None

    # ---- 写面 ----

    def test_save_two_phase_lands_file_and_audits(self, monkeypatch, tmp_path):
        from agentcore.diagnostics import clear as _clear
        from agentcore.diagnostics import recent as _recent

        pm = self._pm(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        _clear()
        try:
            r = self._save(c)
            assert r.status_code == 200, r.text
            assert r.json()["ok"] is True
            path = pm.dir / "tester.md"
            assert path.is_file()
            text = path.read_text(encoding="utf-8")
            assert "name: tester" in text and "你是测试员。" in text
            # 审计留痕（不含正文）
            ev = [e for e in _recent() if e.get("mode") == "persona-save"]
            assert ev and ev[-1]["key"] == "persona:save:tester"
            assert "你是测试员" not in str(ev)
        finally:
            _clear()

    def test_save_invalid_name_422_without_challenge(self, monkeypatch, tmp_path):
        self._pm(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        r = c.post(self.SAVE, json={"name": "../evil", "body": "x"})
        assert r.status_code == 422  # 预校验直接拒，不发挑战码
        assert "need_confirm" not in r.json()

    def test_save_oversized_body_422(self, monkeypatch, tmp_path):
        self._pm(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        r = c.post(self.SAVE, json={"name": "big", "body": "x" * 20001})
        assert r.status_code == 422

    def test_save_overwrite_backs_up_old_file(self, monkeypatch, tmp_path):
        pm = self._pm(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        assert self._save(c, body="第一版").status_code == 200
        r = self._save(c, body="第二版")
        assert r.status_code == 200, r.text
        assert r.json()["backup"] is not None
        assert (pm.dir / "tester.md").read_text(encoding="utf-8").find("第二版") > 0
        # 备份必须落 web 备份根（AGENT_WEB_BACKUP_DIR=tmp/bk）下的 personas/，
        # 不能落进人格目录本身（e2e 实测抓到 .bak 落进 PERSONAS_DIR）
        backups = list((tmp_path / "bk" / "personas").glob("*.bak"))
        assert len(backups) == 1 and "第一版" in backups[0].read_text(encoding="utf-8")
        assert list(pm.dir.glob("*.bak")) == []  # 人格目录里不许有备份残留

    def test_save_overwrite_backup_is_0600_unique_and_rotated(
        self, monkeypatch, tmp_path
    ):
        """上轮遗留 M1（REVIEW-2ed7c63..1b16fa7）三重不一致收口：
        ① 0644 → 0600 一步到位；② 秒级同名互覆 → 唯一名；③ 无滚动 → 保留 N 份。
        """
        import stat as stat_mod

        pm = self._pm(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        self._save(c, body="v0")
        names = set()
        for i in range(1, 9):  # 连续 8 次覆盖：每次都该留下 0600 的唯一备份
            r = self._save(c, body=f"v{i}")
            assert r.status_code == 200, r.text
            names.add(r.json()["backup"])
        assert len(names) == 8, "每次覆盖的备份名必须唯一（同秒互覆已修）"
        bdir = tmp_path / "bk" / "personas"
        left = sorted(bdir.glob("*.bak"))
        assert len(left) == 5, f"滚动保留 5 份，实得 {len(left)}"
        for p in left:
            assert stat_mod.S_IMODE(p.stat().st_mode) == 0o600, p
        # 人格正文本体同样 0600（save 的 tmp 窗口是上轮遗留 M2）
        assert stat_mod.S_IMODE((pm.dir / "tester.md").stat().st_mode) == 0o600

    def test_save_confirm_is_single_use(self, monkeypatch, tmp_path):
        self._pm(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        r1 = c.post(self.SAVE, json={"name": "tester", "body": "b"})
        nonce, token = r1.json()["confirm_nonce"], r1.json()["confirm_token"]
        body = {
            "name": "tester",
            "body": "b",
            "confirm_token": token,
            "confirm_nonce": nonce,
        }
        assert c.post(self.SAVE, json=body).status_code == 200
        assert c.post(self.SAVE, json=body).status_code == 400  # 重放被拒

    def test_save_confirm_binds_value(self, monkeypatch, tmp_path):
        """挑战后改正文再确认：HMAC 绑定最终文本，改内容 = 码失效。"""
        self._pm(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        r1 = c.post(self.SAVE, json={"name": "tester", "body": "原始正文"})
        r2 = c.post(
            self.SAVE,
            json={
                "name": "tester",
                "body": "偷换后的正文",
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 400

    def test_save_rejects_content_change_since_confirm(self, monkeypatch, tmp_path):
        pm = self._pm(monkeypatch, tmp_path)
        pm.save("tester", description="测试人格", body="确认前版本")
        c, _ = self._mount(monkeypatch, tmp_path)
        body = {"name": "tester", "description": "测试人格", "body": "待写入版本"}
        first = c.post(self.SAVE, json=body)
        assert first.status_code == 200
        pm.save("tester", description="测试人格", body="确认期间被其他请求修改")
        second = c.post(
            self.SAVE,
            json={
                **body,
                "confirm_token": first.json()["confirm_token"],
                "confirm_nonce": first.json()["confirm_nonce"],
            },
        )
        assert second.status_code == 409
        assert second.json()["detail"] == "stale_revision"
        current = pm.get("tester")
        assert current is not None
        assert current.body == "确认期间被其他请求修改"

    def test_save_rejects_effective_default_change_since_confirm(
        self, monkeypatch, tmp_path
    ):
        pm = self._pm(monkeypatch, tmp_path)
        pm.save("base", description="基础默认", body="基础", default=True)
        pm.save("tester", description="测试人格", body="测试")
        pm.save("other", description="其他", body="其他")
        c, _ = self._mount(monkeypatch, tmp_path)
        body = {"name": "tester", "description": "测试人格", "body": "待写入"}
        first = c.post(self.SAVE, json=body)
        assert first.status_code == 200
        monkeypatch.setenv("PERSONAS_DEFAULT", "other")
        second = c.post(
            self.SAVE,
            json={
                **body,
                "confirm_token": first.json()["confirm_token"],
                "confirm_nonce": first.json()["confirm_nonce"],
            },
        )
        assert second.status_code == 409
        assert second.json()["detail"] == "stale_revision"
        current = pm.get("tester")
        assert current is not None
        assert current.body == "测试"

    def test_save_rejects_expired_confirmation(self, monkeypatch, tmp_path):
        pm = self._pm(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        body = {"name": "tester", "body": "正文"}
        first = c.post(self.SAVE, json=body)
        monkeypatch.setattr(web, "_WRITE_WINDOW", -1)
        second = c.post(
            self.SAVE,
            json={
                **body,
                "confirm_token": first.json()["confirm_token"],
                "confirm_nonce": first.json()["confirm_nonce"],
            },
        )
        assert second.status_code == 400
        assert second.json()["detail"] == "confirm_invalid_or_expired"
        assert pm.get("tester") is None

    def test_delete_two_phase(self, monkeypatch, tmp_path):
        pm = self._pm(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        assert self._save(c).status_code == 200
        r1 = c.post(self.DELETE, json={"name": "tester"})
        assert r1.status_code == 200 and r1.json()["need_confirm"] is True
        r2 = c.post(
            self.DELETE,
            json={
                "name": "tester",
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200, r2.text
        assert not (pm.dir / "tester.md").exists()
        assert [p["name"] for p in c.get(self.LIST).json()["personas"]] == []

    def test_delete_rejects_content_change_since_confirm(self, monkeypatch, tmp_path):
        pm = self._pm(monkeypatch, tmp_path)
        pm.save("tester", description="测试人格", body="确认前版本")
        c, _ = self._mount(monkeypatch, tmp_path)
        first = c.post(self.DELETE, json={"name": "tester"})
        assert first.status_code == 200
        pm.save("tester", description="测试人格", body="确认期间被修改")
        second = c.post(
            self.DELETE,
            json={
                "name": "tester",
                "confirm_token": first.json()["confirm_token"],
                "confirm_nonce": first.json()["confirm_nonce"],
            },
        )
        assert second.status_code == 409
        assert second.json()["detail"] == "stale_revision"
        current = pm.get("tester")
        assert current is not None
        assert current.body == "确认期间被修改"

    def test_delete_rejects_deleted_target_since_confirm(self, monkeypatch, tmp_path):
        pm = self._pm(monkeypatch, tmp_path)
        pm.save("tester", description="测试人格", body="测试")
        c, _ = self._mount(monkeypatch, tmp_path)
        first = c.post(self.DELETE, json={"name": "tester"})
        assert first.status_code == 200
        assert pm.delete("tester") is True
        second = c.post(
            self.DELETE,
            json={
                "name": "tester",
                "confirm_token": first.json()["confirm_token"],
                "confirm_nonce": first.json()["confirm_nonce"],
            },
        )
        assert second.status_code == 409
        assert second.json()["detail"] == "stale_revision"

    def test_delete_rejects_becoming_default_since_confirm(self, monkeypatch, tmp_path):
        pm = self._pm(monkeypatch, tmp_path)
        pm.save("base", description="基础默认", body="基础", default=True)
        pm.save("tester", description="测试人格", body="测试")
        c, _ = self._mount(monkeypatch, tmp_path)
        first = c.post(self.DELETE, json={"name": "tester"})
        assert first.status_code == 200
        monkeypatch.setenv("PERSONAS_DEFAULT", "tester")
        second = c.post(
            self.DELETE,
            json={
                "name": "tester",
                "confirm_token": first.json()["confirm_token"],
                "confirm_nonce": first.json()["confirm_nonce"],
            },
        )
        assert second.status_code == 409
        assert second.json()["detail"] == "stale_revision"
        assert pm.get("tester") is not None

    def test_delete_backs_up_file_and_audits(self, monkeypatch, tmp_path):
        import stat as stat_mod

        from agentcore.diagnostics import clear as _clear
        from agentcore.diagnostics import recent as _recent

        pm = self._pm(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        assert self._save(c, body="删除前正文").status_code == 200
        _clear()
        try:
            r1 = c.post(self.DELETE, json={"name": "tester"})
            assert r1.status_code == 200 and r1.json()["need_confirm"] is True
            r2 = c.post(
                self.DELETE,
                json={
                    "name": "tester",
                    "confirm_token": r1.json()["confirm_token"],
                    "confirm_nonce": r1.json()["confirm_nonce"],
                },
            )
            assert r2.status_code == 200, r2.text
            backup_name = r2.json()["backup"]
            assert backup_name is not None
            backup = tmp_path / "bk" / "personas" / backup_name
            assert backup.is_file()
            assert stat_mod.S_IMODE(backup.stat().st_mode) == 0o600
            assert "删除前正文" in backup.read_text(encoding="utf-8")
            assert not (pm.dir / "tester.md").exists()
            ev = [e for e in _recent() if e.get("mode") == "persona-delete"]
            assert ev and ev[-1]["backup"] == backup_name
        finally:
            _clear()

    def test_wrong_name_file_delete_uses_actual_file(self, monkeypatch, tmp_path):
        pm = self._pm(monkeypatch, tmp_path)
        pm.dir.mkdir(parents=True, exist_ok=True)
        (pm.dir / "custom.md").write_text(
            "---\nname: foo\ndescription: 错名\n---\n旧正文", encoding="utf-8"
        )
        c, _ = self._mount(monkeypatch, tmp_path)
        r1 = c.post(self.DELETE, json={"name": "foo"})
        assert r1.status_code == 200, r1.text
        r2 = c.post(
            self.DELETE,
            json={
                "name": "foo",
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200, r2.text
        assert not (pm.dir / "custom.md").exists()
        backup = tmp_path / "bk" / "personas" / r2.json()["backup"]
        assert "旧正文" in backup.read_text(encoding="utf-8")

    def test_duplicate_name_save_rejected(self, monkeypatch, tmp_path):
        self._pm(monkeypatch, tmp_path)
        dir_path = tmp_path / "personas"
        dir_path.mkdir(parents=True, exist_ok=True)
        (dir_path / "foo.md").write_text(
            "---\nname: foo\n---\n当前正文", encoding="utf-8"
        )
        (dir_path / "z_old.md").write_text(
            "---\nname: foo\n---\n旧正文", encoding="utf-8"
        )
        c, _ = self._mount(monkeypatch, tmp_path)
        r = c.post(self.SAVE, json={"name": "foo", "body": "新正文"})
        assert r.status_code == 409
        assert r.json()["detail"] == "persona_name_conflict"
        assert "当前正文" in (dir_path / "foo.md").read_text(encoding="utf-8")

    def test_save_backs_up_corrupt_and_non_utf8_files(self, monkeypatch, tmp_path):
        pm = self._pm(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        pm.dir.mkdir(parents=True, exist_ok=True)
        corrupt = b"---\nname: broken\n"  # 无结束分隔线
        non_utf8 = b"\xff\xfe\x00bad"
        (pm.dir / "broken.md").write_bytes(corrupt)
        (pm.dir / "binary.md").write_bytes(non_utf8)
        for name, old in (("broken", corrupt), ("binary", non_utf8)):
            r = self._save(c, name=name, body=f"{name}-新正文")
            assert r.status_code == 200, r.text
            assert r.json()["backup"] is not None
            backup = tmp_path / "bk" / "personas" / r.json()["backup"]
            assert backup.read_bytes() == old
            assert f"{name}-新正文" in (pm.dir / f"{name}.md").read_text(
                encoding="utf-8"
            )

    def test_delete_non_object_payload_422(self, monkeypatch, tmp_path):
        self._pm(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        for payload in ([], "text"):
            r = c.post(self.DELETE, json=payload)
            assert r.status_code == 422
            assert r.json()["detail"] == "not_an_object"
        r_null = c.post(
            self.DELETE,
            content="null",
            headers={"content-type": "application/json"},
        )
        assert r_null.status_code == 422
        assert r_null.json()["detail"] == "not_an_object"

    def test_save_non_object_payload_422(self, monkeypatch, tmp_path):
        self._pm(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        for payload in ([], "text"):
            r = c.post(self.SAVE, json=payload)
            assert r.status_code == 422
            assert r.json()["detail"] == "not_an_object"

    def test_delete_default_rejected(self, monkeypatch, tmp_path):
        self._pm(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        assert self._save(c, default=True).status_code == 200
        r = c.post(self.DELETE, json={"name": "tester"})
        assert r.status_code == 409 and r.json()["detail"] == "persona_default"

    def test_delete_missing_404(self, monkeypatch, tmp_path):
        self._pm(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        assert c.post(self.DELETE, json={"name": "nope"}).status_code == 404

    def test_write_gate_404(self, monkeypatch, tmp_path):
        """写面未挂载：save/delete 路由不存在（404），列表照常。"""
        self._pm(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path, write=None)
        assert (
            c.post(self.SAVE, json={"name": "tester", "body": "b"}).status_code == 404
        )
        assert c.post(self.DELETE, json={"name": "tester"}).status_code == 404
        assert c.get(self.LIST).status_code == 200

    def test_save_without_manager_409(self, monkeypatch, tmp_path):
        c, _ = self._mount(monkeypatch, tmp_path)
        r = c.post(self.SAVE, json={"name": "tester", "body": "b"})
        assert r.status_code == 409
        assert r.json()["detail"] == "persona_manager_not_initialized"

    def test_page_has_persona_tab(self):
        """页面必须有人格标签与导入/编辑/删除函数（前端接线回归锁）。"""
        assert 'id="tabPersona"' in web._PAGE
        assert 'id="personaView"' in web._PAGE
        assert "api/personas" in web._PAGE
        assert "function renderPersonaView" in web._PAGE
        assert "function personaSave" in web._PAGE
        assert "function personaEdit" in web._PAGE
        assert "function personaDelete" in web._PAGE
        assert "function personaFillFromFile" in web._PAGE
        # 表单只建一次 + 列表局部刷新：5s 轮询整体重写 innerHTML 会把用户
        # 正在填的表单清空（2026-10-20 实测反馈，行为由 e2e 复核）
        assert "el.dataset.built" in web._PAGE
        assert "function renderPersonaList" in web._PAGE
        assert 'id="personaLists"' in web._PAGE


class TestPersonaGroupWeb:
    """群人格 web 管理（2026-10-20）：两段确认 + 审计 + 校验 + 写面门禁。

    变异锚点：去掉 ASCII 数字校验（全角数字应 422）、去掉 persona 存在性校验、
    去掉两段确认，都必须有用例红。
    """

    PATH = f"{web.PREFIX}/api/personas/group"
    LIST = f"{web.PREFIX}/api/personas"

    @staticmethod
    def _setup(monkeypatch, tmp_path):
        pm = TestPersonaWeb._pm(monkeypatch, tmp_path)
        pm.save("group_x", description="群人格")
        import nonebot

        memory = getattr(getattr(nonebot, "_driver", None), "_agent_memory", None)
        assert memory is not None
        return pm, memory

    def _mount(self, monkeypatch, tmp_path, **kw):
        return _TestSettingsWrite()._mount_write(monkeypatch, tmp_path, **kw)

    def _save_group(self, c, group_id="999", persona="group_x"):
        body = {"action": "save", "group_id": group_id, "persona": persona}
        r1 = c.post(self.PATH, json=body)
        assert r1.status_code == 200, r1.text
        assert r1.json().get("need_confirm") is True
        return c.post(
            self.PATH,
            json={
                **body,
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )

    def test_list_includes_groups(self, monkeypatch, tmp_path):
        import asyncio

        pm, memory = self._setup(monkeypatch, tmp_path)
        asyncio.run(memory.set_group_persona("999", "group_x"))
        c, _ = self._mount(monkeypatch, tmp_path)
        d = c.get(self.LIST).json()
        assert d["group_personas"] == [{"group_id": "999", "persona": "group_x"}]
        assert isinstance(d["known_groups"], list)

    def test_save_two_phase_and_live(self, monkeypatch, tmp_path):
        import asyncio

        from agentcore.diagnostics import clear as _clear
        from agentcore.diagnostics import recent as _recent

        pm, memory = self._setup(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        _clear()
        r = self._save_group(c)
        assert r.status_code == 200, r.text
        assert r.json()["ok"] is True
        # live 生效：写完 store 里立即可读（无需重启）
        assert asyncio.run(memory.get_group_persona("999")) == "group_x"
        ev = [e for e in _recent() if e.get("mode") == "persona-group"]
        assert ev and ev[-1]["key"] == "persona:group:999"
        _clear()

    def test_save_rejects_persona_change_since_confirm(self, monkeypatch, tmp_path):
        import asyncio

        pm, memory = self._setup(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        body = {"action": "save", "group_id": "999", "persona": "group_x"}
        first = c.post(self.PATH, json=body)
        assert first.status_code == 200
        pm.save("group_x", description="群人格", body="确认期间被修改")
        second = c.post(
            self.PATH,
            json={
                **body,
                "confirm_token": first.json()["confirm_token"],
                "confirm_nonce": first.json()["confirm_nonce"],
            },
        )
        assert second.status_code == 409
        assert second.json()["detail"] == "stale_revision"
        assert asyncio.run(memory.get_group_persona("999")) is None

    def test_save_rejects_deleted_persona_since_confirm(self, monkeypatch, tmp_path):
        import asyncio

        pm, memory = self._setup(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        body = {"action": "save", "group_id": "999", "persona": "group_x"}
        first = c.post(self.PATH, json=body)
        assert first.status_code == 200
        assert pm.delete("group_x") is True
        second = c.post(
            self.PATH,
            json={
                **body,
                "confirm_token": first.json()["confirm_token"],
                "confirm_nonce": first.json()["confirm_nonce"],
            },
        )
        assert second.status_code == 409
        assert second.json()["detail"] == "stale_revision"
        assert asyncio.run(memory.get_group_persona("999")) is None

    def test_delete_rejects_binding_change_since_confirm(self, monkeypatch, tmp_path):
        import asyncio

        pm, memory = self._setup(monkeypatch, tmp_path)
        pm.save("other", description="其他人格")
        asyncio.run(memory.set_group_persona("999", "group_x"))
        c, _ = self._mount(monkeypatch, tmp_path)
        body = {"action": "delete", "group_id": "999"}
        first = c.post(self.PATH, json=body)
        assert first.status_code == 200
        asyncio.run(memory.set_group_persona("999", "other"))
        second = c.post(
            self.PATH,
            json={
                **body,
                "confirm_token": first.json()["confirm_token"],
                "confirm_nonce": first.json()["confirm_nonce"],
            },
        )
        assert second.status_code == 409
        assert second.json()["detail"] == "stale_revision"
        assert asyncio.run(memory.get_group_persona("999")) == "other"

    def test_invalid_group_id(self, monkeypatch, tmp_path):
        self._setup(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        for gid in ("abc", "１２３", "", "-1", "1 2"):
            r = c.post(
                self.PATH,
                json={"action": "save", "group_id": gid, "persona": "group_x"},
            )
            assert r.status_code == 422, gid

    def test_unknown_persona_rejected(self, monkeypatch, tmp_path):
        self._setup(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        r = c.post(
            self.PATH,
            json={"action": "save", "group_id": "999", "persona": "nope"},
        )
        assert r.status_code == 422 and r.json()["detail"] == "persona_not_found"

    def test_group_cas_rejects_write_after_final_snapshot(self, monkeypatch, tmp_path):
        import asyncio

        pm, memory = self._setup(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        body = {"action": "save", "group_id": "999", "persona": "group_x"}
        first = c.post(self.PATH, json=body)
        assert first.status_code == 200
        original_cas = memory.set_group_persona_cas

        async def racing_cas(group_id, persona_name, expected):
            # 模拟快照检查通过后、写入前另一写入者修改了绑定
            memory.group_personas[str(group_id)] = "other"
            return await original_cas(group_id, persona_name, expected)

        monkeypatch.setattr(memory, "set_group_persona_cas", racing_cas)
        second = c.post(
            self.PATH,
            json={
                **body,
                "confirm_token": first.json()["confirm_token"],
                "confirm_nonce": first.json()["confirm_nonce"],
            },
        )
        assert second.status_code == 409
        assert second.json()["detail"] == "stale_revision"
        assert asyncio.run(memory.get_group_persona("999")) == "other"

    def test_group_store_cas_semantics(self):
        import asyncio

        from agentcore.memory.store import InMemoryMemoryStore

        memory = InMemoryMemoryStore()

        async def scenario():
            assert await memory.set_group_persona_cas("g", "a", None) is True
            assert await memory.set_group_persona_cas("g", "b", None) is False
            assert await memory.set_group_persona_cas("g", "b", "a") is True
            assert await memory.clear_group_persona_cas("g", "a") is False
            assert await memory.clear_group_persona_cas("g", "b") is True
            assert await memory.get_group_persona("g") is None

        asyncio.run(scenario())

    def test_delete_two_phase_and_missing(self, monkeypatch, tmp_path):
        import asyncio

        pm, memory = self._setup(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path)
        asyncio.run(memory.set_group_persona("999", "group_x"))
        r1 = c.post(self.PATH, json={"action": "delete", "group_id": "999"})
        assert r1.json()["need_confirm"] is True
        r2 = c.post(
            self.PATH,
            json={
                "action": "delete",
                "group_id": "999",
                "confirm_token": r1.json()["confirm_token"],
                "confirm_nonce": r1.json()["confirm_nonce"],
            },
        )
        assert r2.status_code == 200
        assert asyncio.run(memory.get_group_persona("999")) is None
        # 再删一次：挑战通过但记录已不存在 → 404
        r3 = c.post(self.PATH, json={"action": "delete", "group_id": "999"})
        r4 = c.post(
            self.PATH,
            json={
                "action": "delete",
                "group_id": "999",
                "confirm_token": r3.json()["confirm_token"],
                "confirm_nonce": r3.json()["confirm_nonce"],
            },
        )
        assert r4.status_code == 404

    def test_write_gate_404(self, monkeypatch, tmp_path):
        self._setup(monkeypatch, tmp_path)
        c, _ = self._mount(monkeypatch, tmp_path, write=None)
        r = c.post(
            self.PATH,
            json={"action": "save", "group_id": "999", "persona": "group_x"},
        )
        assert r.status_code == 404
        # 群人格配置在只读模式下仍可见（列表接口）
        assert c.get(self.LIST).status_code == 200

    def test_page_has_group_persona_ui(self):
        assert 'id="personaGroups"' in web._PAGE
        assert "function renderPersonaGroups" in web._PAGE
        assert "function personaGroupSave" in web._PAGE
        assert "function personaGroupDelete" in web._PAGE
        assert 'id="psGroupList"' in web._PAGE


class TestPersonaDeleteGuard:
    """人格删除守卫与 PersonaManager.default() 同源（f76cadf 同款问题在 main）。

    PERSONAS_DEFAULT 指定的默认人格其 md 标志可能不是 default——只查
    target.default 会漏判，删掉后「未选人格的用户」静默失去兜底。
    """

    def test_delete_guard_uses_pm_default(self, monkeypatch, tmp_path):

        monkeypatch.setenv("PERSONAS_DEFAULT", "yun")
        src = (
            Path(__file__).resolve().parents[1]
            / "plugins"
            / "qq_agent_adapter"
            / "web_routes_personas.py"
        ).read_text(encoding="utf-8")
        # 源码护栏：删除守卫的判定必须是 pm.default() 同源，而非仅 target.default
        guard_start = src.rindex('f"{ctx.PREFIX}/api/personas/delete"')
        guard = src[guard_start : guard_start + 2500]
        assert "pm.default()" in guard, "删除守卫必须用 pm.default() 同源判定"
        # 只查代码行（守卫区注释里就有「只查 target.default 会漏判」的说明文字）
        code_only = "\n".join(
            line for line in guard.splitlines() if not line.lstrip().startswith("#")
        )
        assert "target.default" not in code_only, (
            "只查 target.default 会漏判 PERSONAS_DEFAULT 指定的默认人格"
        )

    def test_persona_default_env_honored(self, monkeypatch, tmp_path):
        """PERSONAS_DEFAULT 指定的人格：其 md 无 default 标志时 default() 仍返回它。

        自包含夹具（tmp 目录自造 md，不依赖仓库内置人格——CI 与各机器的
        内置集不同）：默认标志的 assistant + 无标志的 custom，env 指向 custom。"""
        from agentcore.personas.manager import PersonaManager

        (tmp_path / "assistant.md").write_text(
            "---\nname: assistant\ndescription: 默认\ndefault: true\n---\n正文",
            encoding="utf-8",
        )
        (tmp_path / "custom.md").write_text(
            "---\nname: custom\ndescription: 无标志\n---\n正文",
            encoding="utf-8",
        )
        monkeypatch.setenv("PERSONAS_DIR", str(tmp_path))
        monkeypatch.setenv("PERSONAS_DEFAULT", "custom")
        pm = PersonaManager()
        d = pm.default()
        assert d is not None and d.name == "custom"
        # custom.md 的 frontmatter default 标志为 False——正是漏判形态
        raw = pm.get("custom")
        assert raw is not None and raw.default is False
