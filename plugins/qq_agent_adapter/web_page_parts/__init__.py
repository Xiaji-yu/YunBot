"""管理页面的内联 CSS 与 JavaScript 片段。"""

from .script_automation import _AUTOMATION
from .script_backup import _BACKUP
from .script_core import _CORE
from .script_logs import _LOGS
from .script_memory import _MEMORY
from .script_settings import _SETTINGS
from .script_views import _VIEWS
from .style import _STYLE as _STYLE

# 顺序与原页面脚本一致；最终进入同一个经典 script 作用域。
_SCRIPT = "".join([_CORE, _SETTINGS, _VIEWS, _MEMORY, _LOGS, _AUTOMATION, _BACKUP])
