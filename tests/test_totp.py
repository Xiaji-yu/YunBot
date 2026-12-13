"""TOTP 双因素认证：secret 管理 / 滚动码生成 / 验证 / 窗口容忍。"""

import json
import os
import stat
import time

import pytest

from agentcore import totp


@pytest.fixture
def secret_file(tmp_path, monkeypatch):
    p = tmp_path / "2fa-secret.json"
    monkeypatch.setenv("AGENT_2FA_SECRET_FILE", str(p))
    return p


class TestSecret:
    def test_generate_is_base32(self):
        s = totp.generate_secret()
        assert len(s) == 32
        assert s.isascii() and s.isalnum() and s.isupper()

    def test_load_or_create_0600_and_idempotent(self, secret_file):
        s1 = totp.load_or_create_secret()
        assert secret_file.exists()
        assert stat.S_IMODE(secret_file.stat().st_mode) == 0o600
        assert totp.load_or_create_secret() == s1  # 幂等

    @pytest.mark.skipif(os.name != "posix", reason="POSIX mode bits")
    def test_existing_secret_is_tightened_to_0600(self, secret_file):
        import json

        secret_file.write_text(
            json.dumps({"secret": totp.generate_secret()}), encoding="utf-8"
        )
        secret_file.chmod(0o644)
        secret = totp.load_or_create_secret()
        assert totp.verify(secret, totp.current_code(secret), time.time())
        assert stat.S_IMODE(secret_file.stat().st_mode) == 0o600

    def test_corrupt_file_regenerates(self, secret_file):
        secret_file.write_text("{bad json", encoding="utf-8")
        s = totp.load_or_create_secret()
        assert len(s) == 32
        assert totp.load_or_create_secret() == s

    @pytest.mark.parametrize(
        "name",
        [
            ".env",
            ".env.local",
            "config.env",
            "settings.yaml",
            "state.db",
            "cache.sqlite3",
        ],
    )
    def test_non_dedicated_file_is_never_overwritten(
        self, secret_file, monkeypatch, name
    ):
        """H4（REVIEW-858afcc..909e19e）：Web 曾允许 secret 路径指向配置文件。"""
        target = secret_file.parent / name
        original = "do-not-overwrite"
        target.write_text(original, encoding="utf-8")
        monkeypatch.setenv("AGENT_2FA_SECRET_FILE", str(target))
        first = totp.load_or_create_secret()
        assert len(first) == 32
        # 危险路径被拒绝后，同一进程内必须稳定：否则 Web 写面与 /2fa 命令
        # 持有不同 secret，2FA 永久无法匹配且 Web 被锁死。
        assert totp.load_or_create_secret() == first
        assert target.read_text(encoding="utf-8") == original
        assert not target.with_name(f"{name}.{os.getpid()}.tmp").exists()

    @pytest.mark.skipif(os.name != "posix", reason="POSIX symlink")
    def test_symlink_target_is_never_read_or_replaced(self, secret_file, monkeypatch):
        target = secret_file.parent / "real-secret.json"
        stored = totp.generate_secret()
        target.write_text(json.dumps({"secret": stored}), encoding="utf-8")
        secret_file.symlink_to(target)
        secret = totp.load_or_create_secret()
        assert len(secret) == 32
        assert json.loads(target.read_text(encoding="utf-8"))["secret"] == stored

    def test_empty_env_falls_back_to_default(self, monkeypatch, tmp_path):
        """M18（REVIEW-1b16fa7..9c2d3c1）：env 空串（`KEY=` 的 dotenv 注入形态）
        必须回落默认路径——旧实现 `os.getenv(ENV, default)` 空串不回落 →
        Path("") = "." → 写分支 ValueError 逃逸 → /2fa 无响应 + web 写面全 500。
        """
        monkeypatch.setenv("AGENT_2FA_SECRET_FILE", "")
        monkeypatch.setattr(totp, "_DEFAULT_PATH", str(tmp_path / "d" / "2fa.json"))
        p = totp._secret_path()
        assert p == tmp_path / "d" / "2fa.json"
        s = totp.load_or_create_secret()  # 不得抛
        assert len(s) == 32
        assert (tmp_path / "d" / "2fa.json").exists()

    def test_non_base32_secret_regenerates(self, secret_file):
        """L2：JSON 合法但 secret 非 base32（手工损坏）时按损坏重生成——
        否则 verify/current_code 抛 binascii.Error，/2fa 与全部写路由 500 死锁。
        """
        secret_file.write_text('{"secret": "abc@@@"}', encoding="utf-8")
        s = totp.load_or_create_secret()
        assert len(s) == 32
        assert totp.verify(s, totp.current_code(s, 1_000_000_000), 1_000_000_000)


class TestCode:
    def test_current_code_is_6_digits(self):
        s = totp.generate_secret()
        code = totp.current_code(s, 1_000_000_000)
        assert len(code) == 6 and code.isdigit()

    def test_verify_current(self):
        s = totp.generate_secret()
        t = 1_000_000_000
        assert totp.verify(s, totp.current_code(s, t), t)

    def test_verify_rejects_wrong(self):
        s = totp.generate_secret()
        t = 1_000_000_000
        # L1：取一个确定非当前码的错码——旧写法 `not verify(...) or current==...`
        # 在当前码恰为该串时恒真（1/10⁶ 漏抓窗），变异测试可能假阴性
        wrong = "000000" if totp.current_code(s, t) != "000000" else "111111"
        assert not totp.verify(s, wrong, t)
        assert not totp.verify(s, "abc", t)
        assert not totp.verify(s, "12345", t)  # 非 6 位

    def test_window_tolerance(self):
        s = totp.generate_secret()
        t = 1_000_000_000
        assert totp.verify(s, totp.current_code(s, t - 300), t)  # 上一窗
        assert totp.verify(s, totp.current_code(s, t + 300), t)  # 下一窗
        assert not totp.verify(s, totp.current_code(s, t - 1200), t)  # 超 4 窗
