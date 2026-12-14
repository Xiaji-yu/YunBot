"""第三方 SKILL.md 导入：只取说明与提示词，不执行脚本、不安装依赖。

SKILL.md 的 frontmatter 只提供 name/description；正文转换为项目自己的
prompt 型 Skill。实际使用权限由安装命令显式指定，忽略文件里的
permission/guest 声明，避免来源自封权限。
"""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

import yaml

from agentcore.docs.fetch import download_document
from agentcore.skills.manifest import SkillManifest

MAX_SKILL_BYTES = 256 * 1024
_MAX_DESCRIPTION = 500
_MAX_PROMPT = 20000
_RE_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class _NoAliasSafeLoader(yaml.SafeLoader):
    """拒绝 YAML 别名，避免远端 frontmatter 用引用图放大解析内存。"""

    def compose_node(self, parent, index):
        if isinstance(self.peek_event(), yaml.events.AliasEvent):
            raise yaml.YAMLError("frontmatter aliases not supported")
        return super().compose_node(parent, index)


def parse_skill_markdown(text: str) -> SkillManifest:
    """解析单个 SKILL.md；非法或超限内容抛 ValueError，不产生任何写入。"""
    if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_SKILL_BYTES:
        raise ValueError(f"SKILL.md 超过 {MAX_SKILL_BYTES // 1024}KB 上限")
    body = text.lstrip("\ufeff")
    lines = body.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("SKILL.md 缺少 YAML frontmatter")
    end = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        raise ValueError("SKILL.md frontmatter 未闭合")
    try:
        meta = yaml.load("\n".join(lines[1:end]), Loader=_NoAliasSafeLoader) or {}
    except yaml.YAMLError as exc:
        raise ValueError("SKILL.md frontmatter 不是合法 YAML") from exc
    if not isinstance(meta, dict):
        raise ValueError("SKILL.md frontmatter 必须是映射")
    if str(meta.get("type", "prompt")).strip() != "prompt":
        raise ValueError("只支持 prompt 型 SKILL.md，不支持 tool 型")

    raw_name = str(meta.get("name", "")).strip().lower().replace("-", "_")
    if not _RE_NAME.fullmatch(raw_name):
        raise ValueError("SKILL.md 名称无效（小写字母/数字/下划线，最长 64 字）")
    description = str(meta.get("description", "")).strip()
    if not description:
        raise ValueError("SKILL.md 缺少 description")
    if len(description) > _MAX_DESCRIPTION:
        raise ValueError(f"description 超过 {_MAX_DESCRIPTION} 字上限")
    prompt = "\n".join(lines[end + 1 :]).strip()
    if not prompt:
        raise ValueError("SKILL.md 正文为空")
    if len(prompt) > _MAX_PROMPT:
        raise ValueError(f"正文超过 {_MAX_PROMPT:,} 字上限")
    return SkillManifest(
        name=raw_name,
        description=description,
        type="prompt",
        prompt=prompt,
        permission="private",
        guest=False,
    )


async def download_skill(url: str, skills_dir: Path) -> SkillManifest:
    """下载并解析；临时文件自动清理，失败时 skills_dir 不留下 Skill。"""
    if len(url) > 2048:
        raise ValueError("SKILL.md URL 过长")
    skills_dir = Path(skills_dir)
    # 临时目录与安装目录同文件系统，且权限收紧；不触碰任何既有文件。
    with tempfile.TemporaryDirectory(
        prefix=".skill-download-", dir=skills_dir.parent
    ) as tmp:
        dest, _ = await download_document(url, Path(tmp), "SKILL.md", MAX_SKILL_BYTES)
        return parse_skill_markdown(dest.read_text(encoding="utf-8"))


def parse_skill_cmd(raw: str) -> tuple[str, str, str | None, bool | None]:
    """解析 /skill <URL|name> [--public|--private] [--group] 与 /skill rm <name>。

    返回 (action, target, permission, group)。action 为 install/update/rm；
    update 未带权限参数时 permission/group 均为 None，调用方只显示现状。
    """
    # 协议端可能把 @bot /skill 一起回传；先剥 @，再剥 / 与命令词。
    tokens = [t.strip().lstrip("@") for t in (raw or "").split()]
    if len(tokens) >= 2 and tokens[0] == "bot" and tokens[1].startswith("/"):
        tokens = tokens[1:]
    while tokens and (
        tokens[0].startswith("/") or tokens[0] in {"skill", "skills", "技能管理"}
    ):
        tokens = tokens[1:]
    if not tokens:
        raise ValueError(
            "用法：/skill <URL> [--public|--private] [--group]；/skill rm <名称>；/skill <名称> [--public|--private] [--group]"
        )
    if tokens[0] == "rm":
        if len(tokens) != 2:
            raise ValueError("用法：/skill rm <名称>")
        return "rm", tokens[1], "private", False
    target = tokens[0]
    permission = None
    group = None
    seen_permission = False
    for token in tokens[1:]:
        if token in {"--public", "--private"}:
            if seen_permission:
                raise ValueError("只能指定一个 --public / --private")
            seen_permission = True
            permission = token[2:]
        elif token == "--group":
            if group:
                raise ValueError("--group 不能重复指定")
            group = True
        else:
            raise ValueError(f"未知参数：{token}")
    if target.startswith(("http://", "https://")):
        return "install", target, permission or "private", bool(group)
    if "://" in target:
        raise ValueError("只支持 http/https 地址")
    return "update", target, permission, group
