"""身份 × 场景 × 级别的能力授权真值表。

纯 Python policy：不依赖 NoneBot。群白名单就是 ALLOWED_GROUPS；superuser
私聊不受群白名单限制，群内必须命中白名单。普通数字用户在白名单群内可进入
agent，但仅获得 public low 只读技能；级别仍只调节 superuser 的能力上限。
"""

from __future__ import annotations

import pytest

from agentcore.skills.access import AccessPolicy
from agentcore.skills.levels import LEVELS


def _policy(level: str, *, superusers: set[str] | None = None) -> AccessPolicy:
    return AccessPolicy(
        superusers=superusers or {"111"},
        allowed_groups={"123"},
        level=level,
    )


def _allows(
    policy: AccessPolicy,
    user_id: str,
    group_id: str | None,
    **skill_kw,
) -> bool:
    permission_user_id = skill_kw.pop("permission_user_id", None)
    return policy.evaluate(
        user_id, group_id, permission_user_id=permission_user_id
    ).allows_skill(**skill_kw)


class TestIdentitySceneTruthTable:
    @pytest.mark.parametrize(
        ("user_id", "group_id", "expected"),
        [
            ("111", None, True),  # superuser 私聊不受 ALLOWED_GROUPS 限制
            ("222", None, False),  # 普通用户私聊不开放执行器
            ("111", "123", True),  # superuser + 白名单群
            ("222", "123", True),  # 普通数字用户在白名单群获得 low 只读准入
            ("111", "456", False),  # superuser 也不是非白名单群例外
            ("222", "456", False),
            ("", "123", False),
            ("", None, False),
        ],
    )
    def test_identity_scene(self, user_id, group_id, expected):
        assert _allows(_policy("medium"), user_id, group_id, read_only=True) is expected

    def test_superuser_flag_and_scene_are_reported(self):
        ctx = _policy("high").evaluate("111", "123")
        assert ctx.is_superuser is True
        assert ctx.scene == "group"
        assert ctx.group_allowed is True
        assert ctx.identity_allowed is True
        assert ctx.level == "high"
        private = _policy("high").evaluate("111", None)
        assert private.scene == "private"
        assert private.group_allowed is False
        assert private.identity_allowed is True

    def test_ordinary_user_in_allowed_group_has_readonly_identity(self):
        ctx = _policy("high").evaluate("222", "123")
        assert ctx.group_allowed is True
        assert ctx.is_superuser is False
        assert ctx.identity_allowed is True

    @pytest.mark.parametrize("user_id", ["", "not-numeric", "１２３"])
    def test_non_numeric_identity_cannot_use_ordinary_group_path(self, user_id):
        ctx = _policy("high").evaluate(user_id, "123")
        assert ctx.identity_allowed is False
        assert ctx.allows_skill(permission="public", read_only=True) is False

    @pytest.mark.parametrize("level", ["low", "medium", "high"])
    def test_non_trusted_cron_keeps_public_low_readonly_across_targets(self, level):
        policy = _policy(level)
        for group_id in ("123", "__cron_multi_group__", None):
            ctx = policy.evaluate("cron:j1", group_id)
            assert ctx.identity_allowed is True
            assert (
                _allows(
                    policy, "cron:j1", group_id, permission="public", read_only=True
                )
                is True
            )
            denied = [
                {"permission": "private"},
                {"permission": "superuser"},
                {"permission": "restricted"},
                {"min_level": "medium"},
                {"read_only": False},
            ]
            if group_id is not None:
                denied.append({"sessions": "private"})
            for kwargs in denied:
                assert _allows(policy, "cron:j1", group_id, **kwargs) is False, (
                    group_id,
                    kwargs,
                )

    def test_non_trusted_cron_still_requires_allowed_real_group(self):
        policy = _policy("high")
        assert policy.evaluate("cron:j1", "456").identity_allowed is False
        assert (
            policy.evaluate("cron:j1", "__cron_multi_group__").identity_allowed is True
        )

    @pytest.mark.parametrize("level", ["low", "medium", "high"])
    def test_ordinary_group_member_only_gets_public_low_readonly(self, level):
        policy = _policy(level)
        assert _allows(policy, "222", "123", read_only=True) is True
        assert _allows(policy, "222", "456", read_only=True) is False
        assert _allows(policy, "222", None, read_only=True) is False
        for permission in ("superuser", "private", "restricted"):
            assert (
                _allows(
                    policy,
                    "222",
                    "123",
                    permission=permission,
                    read_only=True,
                    group_extra=True,
                )
                is False
            )
        assert (
            _allows(policy, "222", "123", min_level="medium", read_only=True) is False
        )
        assert _allows(policy, "222", "123", min_level="high", read_only=True) is False
        assert _allows(policy, "222", "123", min_level="low") is False
        # low_readonly 是 superuser 的 handler 子集声明，不给普通成员放开写技能。
        assert _allows(policy, "222", "123", low_readonly=True) is False
        assert (
            _allows(policy, "222", "123", read_only=True, sessions="private") is False
        )

    @pytest.mark.parametrize("level", ["low", "medium", "high"])
    def test_explicit_group_member_skill_only_in_allowed_group(self, level):
        policy = _policy(level)
        assert _allows(policy, "222", "123", group_member_allowed=True) is True
        assert _allows(policy, "222", "456", group_member_allowed=True) is False
        assert _allows(policy, "222", None, group_member_allowed=True) is False
        assert (
            _allows(
                policy, "cron:j1", "__cron_multi_group__", group_member_allowed=True
            )
            is True
        )
        assert _allows(policy, "cron:j1", "123", group_member_allowed=True) is True
        assert _allows(policy, "cron:j1", "456", group_member_allowed=True) is False
        assert _allows(policy, "cron:j1", None, group_member_allowed=True) is False
        assert (
            _allows(
                policy,
                "222",
                "123",
                group_member_allowed=True,
                min_level="medium",
            )
            is False
        )
        assert (
            _allows(
                policy,
                "222",
                "123",
                group_member_allowed=True,
                sessions="private",
            )
            is False
        )
        assert (
            _allows(
                policy,
                "222",
                "123",
                permission="superuser",
                group_member_allowed=True,
            )
            is False
        )

    @pytest.mark.parametrize("level", ["low", "medium", "high"])
    def test_cron_multi_group_tool_exception_stays_narrow(self, level):
        policy = _policy(level)
        for user_id in ("cron:j1", "cron:每日AI与科技资讯摘要"):
            assert (
                _allows(
                    policy,
                    user_id,
                    "__cron_multi_group__",
                    permission="public",
                    read_only=False,
                    group_member_allowed=True,
                    min_level="low",
                )
                is True
            )
            for denied in (
                {"group_member_allowed": False},
                {"permission": "private"},
                {"permission": "superuser"},
                {"permission": "restricted"},
                {"min_level": "medium"},
                {"sessions": "private"},
                {"default_permission": "private"},
            ):
                kwargs = {
                    "permission": "public",
                    "group_member_allowed": True,
                    **denied,
                }
                assert (
                    _allows(
                        policy,
                        user_id,
                        "__cron_multi_group__",
                        **kwargs,
                    )
                    is False
                ), denied

    def test_permission_identity_wins_but_data_identity_is_kept(self):
        policy = _policy("medium")
        ctx = policy.evaluate("cron:j1", "123", permission_user_id="111")
        assert ctx.is_superuser is True
        assert ctx.identity_allowed is True
        assert ctx.user_id == "cron:j1"
        assert _allows(policy, "cron:j1", "123", permission="superuser") is False

    def test_empty_whitelist_denies_every_group(self):
        policy = AccessPolicy(superusers={"111"}, allowed_groups=set(), level="high")
        assert policy.evaluate("111", "123").identity_allowed is False
        assert policy.evaluate("222", "123").identity_allowed is False
        assert policy.evaluate("222", "__cron_multi_group__").identity_allowed is False

    def test_wildcard_superuser_fails_closed(self, caplog):
        with caplog.at_level("WARNING"):
            policy = AccessPolicy(superusers={"*"}, allowed_groups={"123"})
        assert policy.superusers == set()
        assert _allows(policy, "222", None) is False
        assert caplog.records

    def test_cron_multi_group_sentinel_is_group_not_private(self):
        policy = _policy("high")
        ctx = policy.evaluate("cron:j1", "__cron_multi_group__")
        assert ctx.scene == "group"
        assert ctx.identity_allowed is True
        # 非 trusted 多目标 cron 只获得 public low 只读面，供资讯任务搜索/渲染。
        assert (
            _allows(
                policy,
                "cron:j1",
                "__cron_multi_group__",
                permission="public",
                read_only=True,
                min_level="low",
            )
            is True
        )
        assert (
            _allows(policy, "cron:j1", "__cron_multi_group__", min_level="low") is False
        )
        assert (
            _allows(
                policy,
                "cron:j1",
                "__cron_multi_group__",
                read_only=True,
                min_level="medium",
            )
            is False
        )
        assert (
            _allows(
                policy,
                "cron:j1",
                "__cron_multi_group__",
                permission="public",
                read_only=True,
                sessions="private",
            )
            is False
        )
        assert (
            _allows(
                policy,
                "cron:j1",
                "__cron_multi_group__",
                permission_user_id="111",
            )
            is True
        )


class TestLevelGate:
    @pytest.mark.parametrize(
        ("level", "low", "medium", "high"),
        [
            ("low", True, False, False),
            ("medium", True, True, False),
            ("high", True, True, True),
        ],
    )
    def test_superuser_private_read_only_min_level(self, level, low, medium, high):
        policy = _policy(level)
        assert _allows(policy, "111", None, min_level="low", read_only=True) is low
        assert (
            _allows(policy, "111", None, min_level="medium", read_only=True) is medium
        )
        assert _allows(policy, "111", None, min_level="high", read_only=True) is high

    @pytest.mark.parametrize(
        ("level", "low", "medium", "high"),
        [
            ("low", False, False, False),
            ("medium", True, True, False),
            ("high", True, True, True),
        ],
    )
    def test_superuser_private_write_requires_medium(self, level, low, medium, high):
        policy = _policy(level)
        assert _allows(policy, "111", None, min_level="low") is low
        assert _allows(policy, "111", None, min_level="medium") is medium
        assert _allows(policy, "111", None, min_level="high") is high

    @pytest.mark.parametrize("group_id", [None, "123"])
    @pytest.mark.parametrize(
        ("level", "low", "medium", "high"),
        [
            ("low", True, False, False),
            ("medium", True, True, False),
            ("high", True, True, True),
        ],
    )
    def test_declared_low_readonly_skill_follows_min_level(
        self, level, low, medium, high, group_id
    ):
        policy = _policy(level)
        # 非只读声明只在 low 档换取 handler 强制只读子集；仍受 min_level 门禁。
        assert (
            _allows(
                policy,
                "111",
                group_id,
                permission="superuser",
                min_level="low",
                low_readonly=True,
            )
            is low
        )
        assert (
            _allows(
                policy,
                "111",
                group_id,
                permission="superuser",
                min_level="medium",
                low_readonly=True,
            )
            is medium
        )
        assert (
            _allows(
                policy,
                "111",
                group_id,
                permission="superuser",
                min_level="high",
                low_readonly=True,
            )
            is high
        )

    @pytest.mark.parametrize(
        ("user_id", "group_id"),
        [("222", None), ("222", "123"), ("111", "456")],
    )
    @pytest.mark.parametrize("level", ["low", "high"])
    def test_low_readonly_never_opens_ordinary_or_unlisted_identity(
        self, user_id, group_id, level
    ):
        policy = _policy(level)
        assert (
            _allows(
                policy,
                user_id,
                group_id,
                permission="superuser",
                min_level="low",
                low_readonly=True,
            )
            is False
        )

    @pytest.mark.parametrize(
        ("level", "expected"),
        [("low", False), ("medium", True), ("high", True)],
    )
    def test_superuser_group_write_follows_real_level(self, level, expected):
        policy = _policy(level)
        # min_level=low 的写技能在 low 档也不开放：群内 low 必须纯只读。
        assert _allows(policy, "111", "123", min_level="low") is expected
        assert _allows(policy, "111", "123", min_level="medium") is expected
        # 群内 high 写技能与私聊一样按真实级别放行。
        assert _allows(policy, "111", "123", min_level="high") is (level == "high")
        # 私聊仍按真实 level 与 min_level，但 low 档纯只读，不能写。
        assert _allows(policy, "111", None, min_level="low") is (level != "low")

    @pytest.mark.parametrize(
        ("level", "low", "medium", "high"),
        [
            ("low", True, False, False),
            ("medium", True, True, False),
            ("high", True, True, True),
        ],
    )
    def test_superuser_group_read_only_can_reach_high(self, level, low, medium, high):
        policy = _policy(level)
        assert _allows(policy, "111", "123", min_level="low", read_only=True) is low
        assert (
            _allows(policy, "111", "123", min_level="medium", read_only=True) is medium
        )
        assert _allows(policy, "111", "123", min_level="high", read_only=True) is high

    def test_non_superuser_never_gains_management_by_level(self):
        policy = _policy("high")
        assert _allows(policy, "222", "123", permission="superuser") is False
        assert _allows(policy, "222", "123", min_level="medium") is False
        assert _allows(policy, "222", "123", min_level="high") is False
        # 普通群成员即使 level=high，也只获得 public low 只读能力。
        assert _allows(policy, "222", "123", min_level="low", read_only=True) is True
        assert _allows(policy, "222", "123", min_level="low") is False

    def test_high_read_only_private_is_explicit_group_exception(self):
        policy = _policy("high")
        assert (
            _allows(
                policy,
                "111",
                "123",
                permission="private",
                min_level="high",
                read_only=True,
                sessions="private",
            )
            is True
        )
        # 非 high 的 private 技能不自动在群内放开
        assert (
            _allows(
                policy,
                "111",
                "123",
                permission="private",
                min_level="low",
                read_only=True,
                sessions="private",
            )
            is False
        )

    def test_group_extra_only_opens_public_read_only_private(self):
        policy = _policy("high")
        assert (
            _allows(
                policy,
                "111",
                "123",
                permission="public",
                read_only=True,
                sessions="private",
                group_extra=True,
            )
            is True
        )
        assert (
            _allows(
                policy,
                "222",
                "123",
                permission="public",
                read_only=True,
                sessions="private",
                group_extra=True,
            )
            is True
        )
        assert (
            _allows(
                policy,
                "222",
                "123",
                permission="public",
                read_only=False,
                sessions="private",
                group_extra=True,
            )
            is False
        )
        assert (
            _allows(
                policy,
                "222",
                "123",
                permission="private",
                read_only=True,
                sessions="private",
                group_extra=True,
            )
            is False
        )
        assert (
            _allows(
                policy,
                "222",
                "123",
                permission="superuser",
                read_only=True,
                sessions="private",
                group_extra=True,
            )
            is False
        )

    def test_superuser_group_scope_follows_real_level(self):
        """群内超管技能：只读与写技能都按真实级别放行；low 档纯只读。"""
        high = _policy("high")
        assert (
            _allows(
                high,
                "111",
                "123",
                permission="superuser",
                min_level="high",
                read_only=True,
                group_extra=False,
            )
            is True
        )
        assert (
            _allows(
                high,
                "111",
                "123",
                permission="superuser",
                min_level="high",
                read_only=False,
                group_extra=True,
            )
            is True
        )
        assert (
            _allows(
                high,
                "111",
                "123",
                permission="superuser",
                min_level="medium",
                read_only=False,
            )
            is True
        )
        assert (
            _allows(
                _policy("low"),
                "111",
                "123",
                permission="superuser",
                min_level="low",
                read_only=False,
            )
            is False
        )
        assert (
            _allows(
                _policy("low"),
                "111",
                "123",
                permission="superuser",
                min_level="low",
                read_only=True,
            )
            is True
        )
        # 私聊 superuser 仍按真实 level：low 档不能用 medium 超管技能。
        assert (
            _allows(
                _policy("low"),
                "111",
                None,
                permission="superuser",
                min_level="medium",
                read_only=True,
            )
            is False
        )

    def test_non_superuser_never_gets_superuser_permission_in_group(self):
        policy = _policy("high")
        for read_only in (False, True):
            assert (
                _allows(
                    policy,
                    "222",
                    "123",
                    permission="superuser",
                    min_level="high",
                    read_only=read_only,
                    group_extra=True,
                )
                is False
            )

    def test_restricted_permission_keeps_superuser_only_semantics(self):
        policy = _policy("medium")
        assert _allows(policy, "111", None, permission="restricted") is True
        assert _allows(policy, "111", "123", permission="restricted") is True
        assert _allows(policy, "222", "123", permission="restricted") is False
        assert _allows(policy, "222", None, permission="restricted") is False

    def test_unknown_permission_or_level_denied(self):
        policy = _policy("high")
        with pytest.raises(ValueError):
            _allows(policy, "111", None, min_level="ultra")
        assert _allows(policy, "111", None, permission="admin") is False


class TestEnvironmentParsing:
    def test_allowed_groups_defaults_to_existing_env_key(self, monkeypatch):
        monkeypatch.setenv("ALLOWED_GROUPS", "123, 456 ,,123")
        policy = AccessPolicy(superusers={"111"})
        assert policy.allowed_groups == {"123", "456"}
        assert policy.evaluate("111", "456").identity_allowed is True

    def test_explicit_level_overrides_env(self, monkeypatch):
        monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "low")
        policy = AccessPolicy(superusers={"111"}, allowed_groups={"123"}, level="high")
        assert policy.level == "high"
        assert LEVELS[policy.level] == LEVELS["high"]

    def test_dirty_level_falls_back_to_medium(self, caplog):
        with caplog.at_level("WARNING"):
            policy = AccessPolicy(
                superusers={"111"}, allowed_groups={"123"}, level="ultra"
            )
        assert policy.level == "medium"
        assert caplog.records
