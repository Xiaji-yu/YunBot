"""Web 面板测试的公共脚手架：挂载、走登录门换会话、带源 IP 的 client、2FA 滚动码，
以及每个用例前后清空模块级记账的 autouse fixture ``_clean_env``。

各 ``test_web*.py`` 需显式导入用到的名字；autouse fixture 同样只有被导入到
测试模块的命名空间里才对那个文件生效。"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from plugins.qq_agent_adapter import web


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in (
        "AGENT_WEB_TOKEN",
        "AGENT_WEB_ALLOW_CIDRS",
        "AGENT_WEB_TRUSTED_PROXIES",
    ):
        monkeypatch.delenv(key, raising=False)
    # 会话/锁定/nonce 都是模块级记账，跨用例残留会把「锁定中」带进下一个
    # 用例（登录爆破用例尤其敏感）。
    web._sessions.clear()
    web._login_fails.clear()
    web._login_lock_notified.clear()
    web._used_confirms.clear()
    # 星云缓存也是模块级记账：不清会让「缓存命中/刷新」用例互相污染
    web._nebula_cache["value"] = None
    web._nebula_cache["at"] = 0.0
    # 诊断事件是进程级环形缓冲：不清会让「访问审计」用例被上一个用例喂饱
    from agentcore import diagnostics

    diagnostics._events.clear()


def _mount(monkeypatch, token="t0ken", cidrs=None):
    monkeypatch.setenv("AGENT_WEB_TOKEN", token)
    if cidrs is not None:
        monkeypatch.setenv("AGENT_WEB_ALLOW_CIDRS", cidrs)
    app = FastAPI()
    assert web.mount_web(app) is True
    return app


def _login(app, token="t0ken", totp="", client=None):
    """走真实登录门换会话凭证。写面开启时缺码会拿到 totp_required，
    helper 对两种部署透明：先空码试，需要时自动补当前滚动码。"""
    c = client or TestClient(app, headers={"Authorization": f"Bearer {token}"})
    r = c.post(f"{web.PREFIX}/api/login", json={"totp_code": totp})
    if r.status_code == 401 and r.json().get("detail") == "totp_required":
        r = c.post(f"{web.PREFIX}/api/login", json={"totp_code": _totp()})
    assert r.status_code == 200, (r.status_code, r.text)
    return r.json()["session"]


def _client(app, token="t0ken", host="testclient"):
    session = _login(app, token)
    return (
        TestClient(app, headers={"Authorization": f"Bearer {session}"}),
        host,
    )


def _client_ip(app, token="t0ken", addr=("10.1.2.3", 5000)):
    """带源 IP 的已登录 client（CIDR 白名单用例：TestClient 默认 host
    "testclient" 解析不了 IP，登录口同样受白名单约束）。"""
    raw = TestClient(app, headers={"Authorization": f"Bearer {token}"}, client=addr)
    session = _login(app, token, client=raw)
    return TestClient(app, headers={"Authorization": f"Bearer {session}"}, client=addr)


def _totp() -> str:
    """当前 5 分钟 2FA 滚动码（conftest 已把 secret 关进 tmp）。"""
    from agentcore import totp

    return totp.current_code(totp.load_or_create_secret())
