"""飞书适配层配置：仅读环境变量，不在 import 时发网络请求。"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

APP_ID_ENV = "FEISHU_APP_ID"
APP_SECRET_ENV = "FEISHU_APP_SECRET"

_disabled_logged = False


@dataclass(frozen=True)
class FeishuConfig:
    app_id: str = ""
    app_secret: str = field(default="", repr=False)

    @property
    def enabled(self) -> bool:
        return bool(self.app_id and self.app_secret)


def load_config() -> FeishuConfig:
    return FeishuConfig(
        app_id=(os.getenv(APP_ID_ENV) or "").strip(),
        app_secret=(os.getenv(APP_SECRET_ENV) or "").strip(),
    )


def log_disabled_once() -> None:
    """缺少凭据时只记一次非敏感日志并静默跳过（不输出任何值）。"""
    global _disabled_logged
    if _disabled_logged:
        return
    _disabled_logged = True
    logger.info(
        "飞书适配层未启用：FEISHU_APP_ID / FEISHU_APP_SECRET 未同时配置，已静默跳过"
    )


def reset_disabled_log_for_tests() -> None:
    global _disabled_logged
    _disabled_logged = False
