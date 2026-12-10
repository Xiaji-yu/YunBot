"""OpenAI 兼容 TTS 核心：配置、文本校验、合成、限额与 SILK 发送编排。

本包保持 NoneBot 无关；QQ 路由与 ACL 位于 ``plugins/qq_agent_adapter/tts_route.py``。
"""

from .config import TTSConfig, load_config
from .service import TTSResult, TTSService, get_tts_service

__all__ = ["TTSConfig", "TTSResult", "TTSService", "get_tts_service", "load_config"]
