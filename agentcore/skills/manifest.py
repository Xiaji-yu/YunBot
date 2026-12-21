"""Skill 清单：YAML 解析、校验、序列化。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import yaml

from agentcore.boolenv import parse_bool

RE_NAME = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)*$")
RE_PARAM_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PARAM_TYPES = {"string", "integer", "number", "boolean", "object", "array", "null"}


@dataclass
class SkillManifest:
    name: str
    description: str
    type: str = "prompt"
    prompt: str = ""
    parameters: list[dict[str, Any]] = field(default_factory=list)
    permission: str = "public"
    # 访客面（群内非 superuser 可见/可调）。默认 False = fail-closed；
    # 安装型技能由部署者显式在 YAML 里写 ``guest: true`` 才给群友。
    guest: bool = False
    # 最低权限级别（仅调节 superuser 的能力上限）；缺省 low 兼容旧 YAML。
    min_level: str = "low"

    def __post_init__(self):
        self.validate()

    def validate(self) -> None:
        if not RE_NAME.match(self.name):
            raise ValueError(f"Invalid skill name: {self.name}")
        if self.type not in {"prompt", "tool"}:
            raise ValueError(f"Invalid skill type: {self.type}")
        if self.type == "prompt" and not self.prompt.strip():
            raise ValueError("Prompt skills require a non-empty prompt")
        if self.permission not in {"public", "superuser", "private"}:
            raise ValueError(f"Invalid permission: {self.permission}")
        if self.min_level not in {"low", "medium", "high"}:
            raise ValueError(f"Invalid min_level: {self.min_level}")
        if not isinstance(self.guest, bool):
            raise ValueError("Skill guest must be boolean")
        if not isinstance(self.parameters, list):
            raise ValueError("Skill parameters must be a list")
        seen: set[str] = set()
        for param in self.parameters:
            if not isinstance(param, dict):
                raise ValueError("Each skill parameter must be a mapping")
            name = param.get("name")
            if not isinstance(name, str) or not RE_PARAM_NAME.fullmatch(name):
                raise ValueError(f"Invalid skill parameter name: {name!r}")
            if name in seen:
                raise ValueError(f"Duplicate skill parameter: {name}")
            seen.add(name)
            if "required" in param and not isinstance(param["required"], bool):
                raise ValueError(f"Parameter {name} required must be boolean")
            if "type" in param:
                ptype = param["type"]
                if not isinstance(ptype, str) or ptype not in _PARAM_TYPES:
                    raise ValueError(f"Parameter {name} has invalid type: {ptype!r}")

    @classmethod
    def from_yaml(cls, text: str) -> SkillManifest:
        data = yaml.safe_load(text) or {}
        if not isinstance(data, dict):
            raise ValueError("Skill manifest must be a YAML mapping")
        parameters = data.get("parameters", [])
        if parameters is None:
            parameters = []
        if not isinstance(parameters, list):
            raise ValueError("Skill parameters must be a list")
        raw_guest = data.get("guest", False)
        guest = raw_guest if isinstance(raw_guest, bool) else parse_bool(raw_guest)
        if guest is None:
            raise ValueError("Skill guest must be boolean")
        manifest = cls(
            name=str(data.get("name", "")).strip(),
            description=str(data.get("description", "")).strip(),
            type=str(data.get("type", "prompt")).strip(),
            prompt=str(data.get("prompt", "")).strip(),
            parameters=parameters,
            permission=str(data.get("permission", "public")).strip(),
            guest=guest,
            min_level=str(data.get("min_level", "low")).strip().lower(),
        )
        manifest.validate()
        return manifest

    def to_yaml(self) -> str:
        return yaml.safe_dump(
            {
                "name": self.name,
                "description": self.description,
                "type": self.type,
                "prompt": self.prompt,
                "parameters": self.parameters,
                "permission": self.permission,
                "guest": self.guest,
                "min_level": self.min_level,
            },
            allow_unicode=True,
            sort_keys=False,
        )
