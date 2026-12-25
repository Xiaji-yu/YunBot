from __future__ import annotations

import inspect
import json
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any

from agentcore.llm.client import LLMClient
from agentcore.skills.access import AccessPolicy
from agentcore.skills.levels import LEVELS, permission_level_override
from agentcore.skills.permissions import PermissionChecker
from agentcore.workspace.utils import permission_identity

logger = logging.getLogger(__name__)


def _group_extra_skills() -> set[str]:
    """AGENT_GROUP_EXTRA_SKILLS：群聊显式加开的技能名（csv，默认空）。

    只对 private 技能生效（白名单加不开别的）；脏值不 crash（未知名字
    无效果），「登记清单与实际注册集一致性」由 drift 守卫在 CI 锁
    （test_group_skill_drift）。
    """
    import os

    raw = (os.getenv("AGENT_GROUP_EXTRA_SKILLS") or "").strip()
    # 分隔符容忍 , ; 与空白：运维手写这个 env 时用哪种都有，严格 csv 会把
    # 「a b」当成一个不存在的技能名而静默失效（白名单项不生效且无告警）。
    return {p for p in re.split(r"[,;\s]+", raw) if p}


Handler = Callable[..., Awaitable[Any]]


def _normalize_platforms(value: Any) -> frozenset[str] | None:
    """None = 全平台通用；其余归一为非空字符串集合（空集合 = 全平台禁用）。"""
    if value is None:
        return None
    if isinstance(value, str):
        parts = [p.strip().lower() for p in value.split(",") if p.strip()]
        return frozenset(parts)
    return frozenset(str(p).strip().lower() for p in value if str(p).strip())


class Skill:
    def __init__(
        self,
        name: str,
        description: str,
        params_schema: dict,
        handler: Handler,
        permission: str = "public",
        manifest: Any = None,
        read_only: bool = False,
        sessions: str = "all",
        min_level: str = "low",
        low_readonly: bool = False,
        group_member_allowed: bool = False,
        platforms: frozenset[str] | None = None,
    ):
        if min_level not in LEVELS:
            raise ValueError(f"未知级别：{min_level!r}（合法：{sorted(LEVELS)})")
        self.name = name
        self.description = description
        self.params_schema = params_schema
        self.handler = handler
        self.permission = permission
        # where 轴（AC-group-guest-mode D1）：all=群聊/私聊均可见；
        # private=仅私聊（群聊不可见，AGENT_GROUP_EXTRA_SKILLS 可显式加开）。
        # **superuser-only 技能默认即 private**（register 的默认规则，31 处
        # 既有注册零标注自动收窄）——群内 owner 的高危技能面整体移除；
        # 要 group 里用只读类技能走白名单显式加开。
        self.sessions = sessions
        self.manifest = manifest
        # 只读声明：引擎据此判断一步内的多个工具调用可否并行执行。
        # 默认 False——副作用类工具（发文件/写工作区/提醒增删）绝不能并行。
        self.read_only = read_only
        # low 档只读子集声明：仅当 handler 在 low 档强制只读时才可 opt-in。
        # 不改变 read_only，因此 medium/high 仍按普通写技能执行且不可并行。
        self.low_readonly = low_readonly
        # 显式允许白名单群内的普通数字成员使用（保持 read_only 语义不变，
        # 仅用于代码注册的 public low 工具；默认 False，fail-closed）。
        self.group_member_allowed = group_member_allowed
        # 平台能力声明：None = 所有平台通用；非 None 时只对列出的平台暴露/可执行。
        # 依赖 OneBot/QQ 投递/文件或图片发送等的技能必须显式标 {"qq"}。
        self.platforms = _normalize_platforms(platforms)
        # 同名技能可声明不同平台的不同 handler；仅 merge_platforms 注册会填充。
        self.platform_handlers: dict[str, Handler] = {}
        # 最低权限级别：schema 披露与 execute 使用同一门禁。
        self.min_level = min_level

    def to_openai_schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.params_schema,
            },
        }


class SkillRegistry:
    """Skill 注册表：带权限过滤 + 按用户/群可见性 + 动态安装/卸载。"""

    def __init__(self, permission_checker: PermissionChecker | None = None):
        self.skills: dict[str, Skill] = {}
        self.permission_checker = permission_checker
        self._warned_extra: set[str] = set()

    def register(
        self,
        name: str,
        description: str,
        params_schema: dict,
        permission: str = "public",
        manifest: Any = None,
        read_only: bool = False,
        sessions: str | None = None,
        min_level: str = "low",
        low_readonly: bool = False,
        group_member_allowed: bool = False,
        platforms: frozenset[str] | None = None,
        merge_platforms: bool = False,
    ):
        if min_level not in LEVELS:
            raise ValueError(f"未知级别：{min_level!r}（合法：{sorted(LEVELS)})")

        def decorator(handler: Handler):
            normalized_platforms = _normalize_platforms(platforms)
            # sessions 缺省按权限自动推导：superuser-only → private（群聊
            # 不可见），其余 → all。显式传值可覆盖（只读运维类在白名单
            # AGENT_GROUP_EXTRA_SKILLS 里加开，不改注册）。
            effective_sessions = (
                sessions
                if sessions is not None
                else ("private" if permission == "superuser" else "all")
            )
            existing = self.skills.get(name)
            if (
                merge_platforms
                and existing is not None
                and existing.platforms is not None
                and normalized_platforms is not None
            ):
                metadata = (
                    description,
                    params_schema,
                    permission,
                    read_only,
                    low_readonly,
                    group_member_allowed,
                    min_level,
                    effective_sessions,
                )
                existing_metadata = (
                    existing.description,
                    existing.params_schema,
                    existing.permission,
                    existing.read_only,
                    existing.low_readonly,
                    existing.group_member_allowed,
                    existing.min_level,
                    existing.sessions,
                )
                if existing_metadata != metadata:
                    raise ValueError(
                        f"技能 {name!r} 跨平台合并元数据不一致；"
                        "同名技能必须共享描述、schema 与权限声明"
                    )
                existing.platforms = existing.platforms | normalized_platforms
                for platform in normalized_platforms:
                    existing.platform_handlers[platform] = handler
                return handler
            self.skills[name] = Skill(
                name,
                description,
                params_schema,
                handler,
                permission,
                manifest,
                read_only,
                effective_sessions,
                min_level,
                low_readonly=low_readonly,
                group_member_allowed=group_member_allowed,
                platforms=platforms,
            )
            return handler

        return decorator

    def mark_read_only(self, *names: str) -> None:
        """给已注册技能补打只读标记（builtin 注册表尾的**集中审计点**）。

        新工具默认非只读（fail-closed）；确认无副作用后在白名单里加名字。
        未知名字静默跳过：条件注册的技能（如未配 SEARCH_API_KEY 的搜索）
        不该让这里报错。
        """
        for name in names:
            skill = self.skills.get(name)
            if skill is None:
                logger.debug("mark_read_only: unknown skill %s", name)
                continue
            skill.read_only = True

    def is_read_only(self, name: str) -> bool:
        """该技能是否声明为只读；未知/未标记一律 False。"""
        skill = self.skills.get(name)
        return bool(skill and skill.read_only)

    def has_skill(self, name: str) -> bool:
        """注册表是否知道该技能；未知调用必须继续走既有 unknown 熔断。"""
        return name in self.skills

    def is_code_tool(self, name: str) -> bool:
        """是否由代码提供真实 handler；prompt manifest 的名称冒用不算。"""
        skill = self.skills.get(name)
        return bool(
            skill
            and (
                skill.manifest is None
                or getattr(skill.manifest, "type", None) == "tool"
            )
        )

    def set_permission_checker(self, checker: PermissionChecker) -> None:
        self.permission_checker = checker

    def get_schemas(
        self,
        user_id: str | None = None,
        group_id: str | None = None,
        perm_user_id: str | None = None,
        *,
        platform: str | None = "qq",
    ) -> list[dict]:
        """按可见性过滤技能 schema。

        ``perm_user_id``：权限身份（AC-cron-trusted，cron trusted 轮次传
        owner）——只影响谁看得到/调得动；数据身份仍用 user_id。
        ``platform``：平台能力过滤；缺省 ``"qq"`` 兼容既有调用方。
        """
        self._warn_unknown_extras()
        effective_platform = platform or "qq"
        return [
            s.to_openai_schema()
            for s in self.skills.values()
            if self._is_allowed(
                s, perm_user_id or user_id, group_id, platform=effective_platform
            )
        ]

    def _handler_level_override(
        self,
        user_id: str | None,
        group_id: str | None,
        perm_user_id: str | None = None,
    ) -> str | None:
        """群聊按身份固定 handler 可见级别，私聊不覆盖。

        这是纵深防线：run_command 等 handler 内置 ``at_least`` 直接读全局
        级别。superuser 在白名单群按真实级别运行；普通群成员固定 low，
        不能借全局 medium/high 获得写/执行能力。
        """
        policy = getattr(self.permission_checker, "policy", None) or AccessPolicy()
        context = policy.evaluate(user_id, group_id, permission_user_id=perm_user_id)
        if not context.is_superuser and (
            group_id is not None
            or (
                context.identity_allowed
                and context.identity_user_id.startswith("cron:")
            )
        ):
            # 群聊普通成员与新增准入的非 trusted cron 私聊目标都固定 low，
            # 不能借全局 medium/high 让 handler 的 at_least 检查看到更高档。
            return "low"
        return None if group_id is None else context.level

    async def execute(
        self,
        name: str,
        /,
        user_id: str | None = None,
        group_id: str | None = None,
        *,
        delivery_user_id: str | None = None,
        delivery_group_id: str | None = None,
        delivery_targets: list[str] | None = None,
        perm_user_id: str | None = None,
        platform: str | None = "qq",
        **kwargs,
    ) -> str:
        self._warn_unknown_extras()
        skill = self.skills.get(name)
        if not skill:
            return f"Error: unknown skill {name}"
        # perm_user_id：权限身份（cron trusted 轮次 = owner）；数据身份仍是
        # user_id（handler 收到的还是它，投递走 delivery_*）。
        effective_platform = platform or "qq"
        if not self._is_allowed(
            skill,
            perm_user_id or user_id,
            group_id,
            platform=effective_platform,
        ):
            # 拒绝与 unknown 同文案（「直接忽略」语义）：对无权限者不确认
            # 该技能的存在——schema 未过滤到的幻觉调用得不到任何探针信息。
            # 只在 execute 拒绝时留 WARNING（含会话键）：get_schemas 每轮
            # LLM 请求都调，若也记会把日志刷爆（AC D1 的留痕口径）
            logger.warning(
                "skill denied by where axis: %s (user=%s group=%s)",
                name,
                user_id,
                group_id or "-",
            )
            return f"Error: unknown skill {name}"
        try:
            params = dict(kwargs)
            # schema 必填项缺失：返回指名错误让模型自纠（此前与真异常同文案，
            # 模型只会原样空转重试）；只查 required，不做类型强校验（避免把
            # "5" 这类能被 handler 容忍的调用打破）
            required = (skill.params_schema or {}).get("required") or []
            missing = [k for k in required if k not in params]
            if missing:
                return f"Error: skill {name} missing required parameters: " + ", ".join(
                    missing
                )
            try:
                handler = skill.platform_handlers.get(effective_platform, skill.handler)
                sig = inspect.signature(handler)
                if "user_id" in sig.parameters and user_id is not None:
                    params["user_id"] = user_id
                if "group_id" in sig.parameters and group_id is not None:
                    params["group_id"] = group_id
                multi_target = bool(delivery_targets and len(delivery_targets) > 1)
                if (
                    multi_target
                    and (
                        "delivery_user_id" in sig.parameters
                        or "delivery_group_id" in sig.parameters
                    )
                    and "delivery_targets" not in sig.parameters
                ):
                    # 单数 delivery 参数无法表达「同一份结果发多个目标」。拒绝而
                    # 不是偷偷取首目标，否则文件/图片技能会在多目标 cron 轮次里
                    # 只投一个会话，任务状态却显示全部成功。
                    return f"Error: skill {name} does not support multi-target delivery"
                if (
                    "delivery_targets" in sig.parameters
                    and delivery_targets is not None
                ):
                    params["delivery_targets"] = list(delivery_targets)
                # 单目标轮次保留原有 singular delivery 注入，避免破坏文件发送
                # 等既有 handler 的调用契约；多目标轮次只注入 targets-aware 参数。
                if not multi_target and (
                    "delivery_user_id" in sig.parameters
                    and delivery_user_id is not None
                ):
                    params["delivery_user_id"] = delivery_user_id
                if not multi_target and (
                    "delivery_group_id" in sig.parameters
                    and delivery_group_id is not None
                ):
                    params["delivery_group_id"] = delivery_group_id
            except (TypeError, ValueError):
                pass
            # trusted cron 的权限身份只在 handler 调用期间生效；数据身份
            # （user_id / 会话键 / 预算 / growth）仍按伪用户走。
            with (
                permission_identity(perm_user_id),
                permission_level_override(
                    self._handler_level_override(user_id, group_id, perm_user_id)
                ),
            ):
                result = await handler(**params)
                # 写/执行工具的 None 可能是“已执行但不返回内容”，不能当成
                # 空字符串成功结果，否则模型会在后续步骤原样重放副作用。
                if result is None and not skill.read_only:
                    return f"uncertain: {name} 结果不确定，本轮不再重试。"
                return result if result is not None else ""
        except Exception:
            logger.exception("skill execution failed: %s", name)
            if not skill.read_only:
                return f"uncertain: {name} 执行结果不确定，本轮不再重试。"
            return "Error: skill 执行失败，请稍后再试。"

    def is_allowed(
        self,
        skill_name: str,
        user_id: str | None,
        group_id: str | None,
        *,
        platform: str | None = "qq",
    ) -> bool:
        skill = self.skills.get(skill_name)
        if not skill:
            return False
        return self._is_allowed(skill, user_id, group_id, platform=(platform or "qq"))

    def _warn_unknown_extras(self) -> None:
        for name in _group_extra_skills() - set(self.skills):
            if name not in self._warned_extra:
                self._warned_extra.add(name)
                logger.warning("AGENT_GROUP_EXTRA_SKILLS 忽略 %s：未注册技能", name)

    def _is_group_extra(self, skill: Skill) -> bool:
        """AGENT_GROUP_EXTRA_SKILLS 只能加开 public 且只读的 private 技能。

        非只读、permission 非 public、未知名字一律忽略并告警；superuser 技能
        绝不因此对群聊开放。
        """
        if skill.name not in _group_extra_skills():
            return False
        if skill.permission != "public" or not skill.read_only:
            if skill.name not in self._warned_extra:
                self._warned_extra.add(skill.name)
                logger.warning(
                    "AGENT_GROUP_EXTRA_SKILLS 忽略 %s：只允许 public 且 read_only "
                    "的 private 技能",
                    skill.name,
                )
            return False
        return True

    def _sessions_allowed(
        self,
        skill: Skill,
        group_id: str | None,
    ) -> bool:
        """where 轴：private 技能在群聊不可见；extra 只加开只读 public。

        判据用调用参数 group_id（engine 在群聊/私聊分别传真实群号/None）；
        cron 的 agent_turn 同样带目标群 → 无人值守任务天然看不到运维技能
        （纵深：即使 cron 配置被改坏，它能调用的工具面也收窄）。
        """
        if group_id is None:
            return True
        if skill.sessions != "private":
            return True
        return self._is_group_extra(skill)

    def _platform_allowed(self, skill: Skill, platform: str) -> bool:
        if skill.platforms is None:
            return True
        return platform in skill.platforms

    def _is_allowed(
        self,
        skill: Skill,
        user_id: str | None,
        group_id: str | None,
        *,
        platform: str = "qq",
    ) -> bool:
        if not self._platform_allowed(skill, platform):
            return False
        group_extra = self._is_group_extra(skill)
        if self.permission_checker:
            # 完整 policy 负责 sessions：superuser 的 high 只读 private 是
            # 显式群内例外，不能提前被 where 轴拦掉。
            return self.permission_checker.is_allowed(
                skill.name,
                user_id,
                group_id,
                skill_permission=skill.permission,
                min_level=skill.min_level,
                read_only=skill.read_only,
                low_readonly=skill.low_readonly,
                sessions=skill.sessions,
                group_extra=group_extra,
                group_member_allowed=skill.group_member_allowed,
            )
        # 未注入 checker 的底层注册表也必须使用同一 AccessPolicy：普通成员
        # 只在白名单群获得 public low 只读面，非白名单群/私聊仍拒绝。
        policy = AccessPolicy()
        context = policy.evaluate(user_id, group_id)
        if not context.identity_allowed:
            return False
        return context.allows_skill(
            permission=skill.permission,
            min_level=skill.min_level,
            read_only=skill.read_only,
            low_readonly=skill.low_readonly,
            sessions=skill.sessions,
            group_extra=group_extra,
            group_member_allowed=skill.group_member_allowed,
        )

    def install(
        self,
        manifest: Any,
        handler: Handler | None = None,
        *,
        platforms: frozenset[str] | None = None,
    ) -> None:
        """动态安装 skill：若未提供 handler，则安装为 prompt skill。

        tool 型 manifest **必须**携带 handler：旧实现会把它静默包装成 prompt
        skill——真搜索技能被同名空 prompt 桩覆盖后，模型只能对着 JSON 编造
        结果，且落盘后每次重启重新覆盖（持久损坏）。这里改为 fail-closed 拒装。
        """
        if hasattr(manifest, "validate"):
            manifest.validate()
        if manifest.type == "tool" and handler is None:
            raise ValueError(
                f"tool 型技能 {manifest.name} 缺少 handler：工具必须由代码注册，"
                "不能降级为 prompt skill（会静默覆盖同名内置工具）"
            )
        # L10（REVIEW-de09478..workdir）：prompt 型 manifest 不得静默覆盖代码
        # 注册的内置工具。旧实现下 data/skills 里一个同名 manifest 就会让真
        # handler 被空 prompt 桩顶替（模型只能对着 JSON 编造结果），且每次重启
        # 重新覆盖（持久损坏）。tool 型 + 显式 handler 的安装是管理员显式动作
        # （admin handler 对 tool 型直接拒绝），这里只对 prompt 路径 fail-closed。
        if handler is None and manifest.name in self.skills:
            existing = self.skills[manifest.name]
            if existing.manifest is None:  # 代码注册（register()）的内置工具
                raise ValueError(
                    f"拒绝安装：{manifest.name} 是代码注册的内置工具，"
                    "prompt 型 manifest 不得覆盖它"
                )
        # 参数定义里的 name/required 是清单元数据，不是 JSON Schema 字段：
        # 原样塞进 properties 会产出非标准 schema（properties.query={"name":…}），
        # 严格网关按结构校验会整请求 400
        params_schema = {
            "type": "object",
            "properties": {
                p["name"]: {k: v for k, v in p.items() if k not in ("name", "required")}
                for p in (manifest.parameters or [])
            },
            "required": [
                p["name"] for p in (manifest.parameters or []) if p.get("required")
            ],
        }
        is_prompt_skill = handler is None
        if handler is None:
            handler = _make_prompt_skill_handler(manifest)
        # manifest 的 guest 声明映射到 sessions 轴：guest=true = 显式在群聊
        # 放开（含 superuser 型安装技能），缺省仍按 permission 自动推导。
        # 没有这层映射，YAML 里写 guest: true 会静默无效——安装面的群聊
        # 准入必须有一个真实的落点。
        guest_open = bool(getattr(manifest, "guest", False))
        effective_platforms = (
            platforms if platforms is not None else getattr(manifest, "platforms", None)
        )
        self.skills[manifest.name] = Skill(
            name=manifest.name,
            description=manifest.description,
            params_schema=params_schema,
            handler=handler,
            permission=manifest.permission,
            manifest=manifest,
            # prompt 型 handler 只调用 LLM、不接受工具，不产生写入副作用；
            # 因此 public + guest 的 prompt 天然属于普通群 low 只读面。
            # tool 型仍必须显式声明 read_only，默认 False（fail-closed）。
            read_only=(
                manifest.type == "prompt"
                if is_prompt_skill
                else bool(getattr(manifest, "read_only", False))
            ),
            sessions="all" if guest_open else "private",
            min_level=getattr(manifest, "min_level", "low"),
            platforms=effective_platforms,
        )
        logger.info("Installed skill: %s", manifest.name)

    def uninstall(self, name: str) -> bool:
        if name not in self.skills:
            return False
        del self.skills[name]
        logger.info("Uninstalled skill: %s", name)
        return True


def _make_prompt_skill_handler(manifest: Any):
    async def _handler(**kwargs):
        return await _run_prompt_skill(manifest, kwargs)

    _handler.__name__ = f"prompt_skill_{manifest.name}"
    return _handler


_shared_llm_client = None


def get_shared_llm_client() -> LLMClient:
    """进程内共享 LLMClient（一个 httpx 连接池），供 prompt skill 与引擎复用。

    避免每次执行 prompt 型 skill 都 new 一个连接池且从不释放（P1-4）。
    """
    global _shared_llm_client
    if _shared_llm_client is None:
        _shared_llm_client = LLMClient()
    return _shared_llm_client


async def close_shared_llm_client() -> None:
    """停机回收共享连接池（P1-6）。"""
    global _shared_llm_client
    if _shared_llm_client is not None:
        await _shared_llm_client.aclose()
        _shared_llm_client = None


async def _run_prompt_skill(manifest: Any, arguments: dict) -> str:
    llm = get_shared_llm_client()
    try:
        user_content = json.dumps(arguments, ensure_ascii=False)
        messages = [
            {"role": "system", "content": manifest.prompt},
            {"role": "user", "content": user_content},
        ]
        response = await llm.chat(messages, tools=None)
        choice = (response.get("choices") or [{}])[0].get("message") or {}
        return (choice.get("content") or "").strip() or "（skill 无输出）"
    except Exception:
        logger.exception("prompt skill execution failed: %s", manifest.name)
        return "Error: prompt skill 执行失败，请稍后再试。"


registry = SkillRegistry()
