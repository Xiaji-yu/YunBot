"""新版 beta 管理页面的 Python 出口。

HTML 由 ``web/`` 构建后通过 ``scripts/sync_web_page.py`` 生成，保持旧版
``web_page.py`` 完全独立。
"""

from .web_page_beta_generated import BETA_PAGE

_BETA_PAGE = BETA_PAGE

__all__ = ["_BETA_PAGE"]
