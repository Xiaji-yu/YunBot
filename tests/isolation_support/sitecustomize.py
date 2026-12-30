"""让 pytest 启动的 Python 子进程也默认不读取开发/部署 ``.env``。

包装 ``dotenv.load_dotenv`` 的无路径/无流调用，以及 NoneBot 的默认
``_env_file=None``；显式传入路径、流或 ``_env_file`` 的调用仍按原意读取
指定文件。仅在 ``YUNBOT_TEST_ISOLATION=1`` 时生效。
"""

from __future__ import annotations

import functools
import os

if os.getenv("YUNBOT_TEST_ISOLATION") == "1":
    import dotenv.main
    import nonebot

    _original_load_dotenv = dotenv.main.load_dotenv

    @functools.wraps(_original_load_dotenv)
    def _load_dotenv_without_default(dotenv_path=None, stream=None, *args, **kwargs):
        if dotenv_path is None and stream is None:
            return False
        return _original_load_dotenv(dotenv_path, stream, *args, **kwargs)

    dotenv.load_dotenv = _load_dotenv_without_default
    dotenv.main.load_dotenv = _load_dotenv_without_default

    _original_init = nonebot.init

    @functools.wraps(_original_init)
    def _init_without_default_dotenv(*, _env_file=None, **kwargs):
        if _env_file is None:
            _env_file = (os.devnull,)
        return _original_init(_env_file=_env_file, **kwargs)

    nonebot.init = _init_without_default_dotenv
