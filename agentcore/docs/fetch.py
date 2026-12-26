"""文档下载：允许公网 http/https，逐跳 SSRF 校验，流式大小上限。

为什么单独一份而不复用 ``plugins/qq_agent_adapter/media.py``：
- 图片链路有**域名白名单**（只允许 QQ 图床），而文档下载的 URL 来自协议端
  文件通道（ftn.qq.com 等），域名会变，不能把图片白名单套过来；
- 但 SSRF 防线必须同口径：每跳解析域名、任一地址落在内网/保留段即拒绝，
  实际 TCP 连接固定到该校验过的 IP（保留 Host/SNI），重定向逐跳复查，
  禁止 ``file://``/``data:``。

与图片链路的已知差异：这里不限制 content-type（协议端常给
``application/octet-stream``），改由调用方按扩展名 + PDF 魔数校验。
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import re
import socket
from pathlib import Path

import httpcore
import httpx

from agentcore.safety import ip_in_forbidden_range

logger = logging.getLogger(__name__)

_TIMEOUT = 30.0
_TOTAL_DEADLINE = 120.0
_MAX_REDIRECTS = 3


class DocFetchError(Exception):
    """下载失败（URL 非法 / HTTP 错误 / 超时 / 无数据）。"""


class DocTooLarge(Exception):
    """超过单个文件下载上限（可区分信号，调用方给明确回执）。"""


def _is_forbidden_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return True
    return ip_in_forbidden_range(addr)


async def _public_ips(host: str) -> list[str]:
    if not host:
        raise DocFetchError("空 host")
    try:
        infos = await asyncio.to_thread(
            socket.getaddrinfo, host, None, proto=socket.IPPROTO_TCP
        )
    except OSError as e:
        raise DocFetchError(f"域名无法解析：{e.strerror or e}") from e
    ips = sorted({str(info[4][0]) for info in infos if info[4]})
    if not ips:
        raise DocFetchError("域名无解析结果")
    for ip in ips:
        if _is_forbidden_ip(ip):
            raise DocFetchError(f"目标解析到内网/保留地址：{ip}")
    return ips


async def host_ips_are_safe(host: str) -> tuple[bool, str]:
    """解析 host 的全部地址，任一落在内网/保留段即拒绝（防 SSRF）。"""
    try:
        await _public_ips(host)
    except DocFetchError as e:
        return False, str(e)
    return True, ""


def _pin_key(host: str) -> str:
    """pin 与 connect_tcp 共用的 host 归一。

    httpcore 交给 ``connect_tcp`` 的 host 已是 IDNA（punycode）形态，而 ``pin``
    收到的是 URL 里的原始 host；两者不归一会让 IDN 域名必然撞「未固定 DNS」。
    """
    key = str(host).lower().rstrip(".")
    try:
        return key.encode("idna").decode("ascii")
    except (UnicodeError, ValueError):
        return key


class _PinnedNetworkBackend(httpcore.AsyncNetworkBackend):
    """把每个 host 的实际 TCP 连接固定到本轮校验过的 IP。

    httpcore 仍用原始 host 生成 Host 头与 TLS SNI/证书校验；本层只替换网络连接
    的 destination，避免“校验一次 DNS、httpx 再解析一次”的 rebinding 窗口。
    """

    def __init__(self, inner: httpcore.AsyncNetworkBackend) -> None:
        self._inner = inner
        self._pins: dict[str, str] = {}

    def pin(self, host: str, ip: str) -> None:
        self._pins[_pin_key(host)] = ip

    async def connect_tcp(
        self, host, port, timeout=None, local_address=None, socket_options=None
    ):
        key = _pin_key(host)
        ip = self._pins.get(key)
        if ip is None:
            raise DocFetchError(f"连接 host 未固定 DNS：{key}")
        try:
            return await self._inner.connect_tcp(
                ip,
                port,
                timeout=timeout,
                local_address=local_address,
                socket_options=socket_options,
            )
        except Exception as e:
            raise DocFetchError(
                f"连接固定 IP {ip} 失败：{type(e).__name__}（不尝试其他解析地址）"
            ) from e


class _PinnedHTTPTransport(httpx.AsyncHTTPTransport):
    def __init__(self) -> None:
        # 禁用环境代理：代理会让目标 DNS 在代理侧再次解析，绕过 pinning。
        try:
            super().__init__(trust_env=False)
        except Exception as e:
            raise DocFetchError(
                "当前 httpx/httpcore 不支持 DNS pinning，拒绝文档下载"
            ) from e
        pool = getattr(self, "_pool", None)
        backend = getattr(pool, "_network_backend", None)
        if (
            pool is None
            or backend is None
            or not callable(getattr(backend, "connect_tcp", None))
        ):
            raise DocFetchError("当前 httpx/httpcore 不支持 DNS pinning，拒绝文档下载")
        try:
            pool._network_backend = _PinnedNetworkBackend(backend)
        except Exception as e:
            raise DocFetchError(
                "当前 httpx/httpcore 不支持 DNS pinning，拒绝文档下载"
            ) from e

    def pin(self, host: str, ip: str) -> None:
        backend = getattr(getattr(self, "_pool", None), "_network_backend", None)
        pin = getattr(backend, "pin", None)
        if not callable(pin):
            raise DocFetchError("当前 httpx/httpcore 不支持 DNS pinning，拒绝文档下载")
        pin(host, ip)


def normalize_doc_url(url: str) -> str:
    """只做去空白，**不改 scheme**。

    协议端私聊文件通道实测会给 ``http://<公网IP>:port/...``（2026-12-07
    生产日志 host=122.97.71.47）；把 http 强升 https 会因 IP 证书不匹配
    直接 ConnectError。明文链路的暴露面由「签名 URL + 公网 IP 校验」兜底，
    不再为了升级而牺牲可用性。
    """
    return (url or "").strip()


async def _safe_url(url: str) -> tuple[bool, str]:
    try:
        parsed = httpx.URL(url)
    except Exception:
        return False, "URL 无法解析"
    if parsed.scheme not in ("http", "https"):
        return False, f"只允许 http/https（实际 {parsed.scheme or '空'}）"
    return await host_ips_are_safe(parsed.host or "")


async def download_document(
    url: str,
    dest_dir: Path,
    filename: str,
    max_bytes: int,
    client: httpx.AsyncClient | None = None,
) -> tuple[Path, int]:
    """下载到 ``dest_dir/filename``，返回 (路径, 字节数)。

    失败抛 :class:`DocFetchError`，超限抛 :class:`DocTooLarge`；
    中途失败不残留 ``.part``。临时文件创建即 0600（与图片落盘同一纪律）。
    """
    current = normalize_doc_url(url)
    dest_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(dest_dir, 0o700)
    dest = dest_dir / filename
    tmp = dest.with_name(dest.name + ".part")
    # 即使调用方传入 client，也不能复用其未固定 DNS 的 transport；这里只沿用
    # timeout，传输层始终由本模块创建并在关闭时释放。
    timeout = client.timeout if client is not None else _TIMEOUT
    transport = _PinnedHTTPTransport()
    client = httpx.AsyncClient(
        transport=transport,
        timeout=timeout,
        follow_redirects=False,
        headers={"User-Agent": "Mozilla/5.0 (yunbot)"},
    )
    pinned_ip = ""
    try:
        async with asyncio.timeout(_TOTAL_DEADLINE):
            for _hop in range(_MAX_REDIRECTS + 1):
                try:
                    parsed = httpx.URL(current)
                except Exception as e:
                    raise DocFetchError("URL 无法解析") from e
                if parsed.scheme not in ("http", "https"):
                    raise DocFetchError("只允许 http/https 文档地址")
                host = parsed.host or ""
                ips = await _public_ips(host)
                pinned_ip = ips[0]
                if len(ips) > 1:
                    logger.warning(
                        "document fetch: host=%s resolved=%d addresses; pinning first=%s "
                        "without cross-IP retry",
                        host,
                        len(ips),
                        pinned_ip,
                    )
                transport.pin(host, pinned_ip)
                async with client.stream("GET", current) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        loc = resp.headers.get("location") or ""
                        current = str(httpx.URL(current).join(loc))
                        continue
                    if resp.status_code >= 400:
                        raise DocFetchError(f"HTTP {resp.status_code}")
                    total = 0
                    # O_NOFOLLOW：``.part`` 若被预先放成符号链接，裸 O_TRUNC 会
                    # 顺着链接把目标文件写穿（与 store._atomic_write 同口径）。
                    fd = os.open(
                        tmp,
                        os.O_WRONLY
                        | os.O_CREAT
                        | os.O_TRUNC
                        | getattr(os, "O_NOFOLLOW", 0),
                        0o600,
                    )
                    try:
                        fchmod = getattr(os, "fchmod", None)
                        if fchmod is not None:
                            fchmod(fd, 0o600)
                        with os.fdopen(fd, "wb") as f:
                            async for chunk in resp.aiter_bytes(65536):
                                total += len(chunk)
                                if total > max_bytes:
                                    raise DocTooLarge(
                                        f"文件超过 {max_bytes // (1024 * 1024)}MB"
                                    )
                                f.write(chunk)
                    except Exception:
                        tmp.unlink(missing_ok=True)
                        raise
                    if total == 0:
                        tmp.unlink(missing_ok=True)
                        raise DocFetchError("下载内容为空")
                    os.replace(tmp, dest)
                    return dest, total
            raise DocFetchError("重定向次数过多")
    except DocTooLarge:
        tmp.unlink(missing_ok=True)
        raise
    except TimeoutError as e:
        tmp.unlink(missing_ok=True)
        raise DocFetchError("下载超时") from e
    except httpx.HTTPError as e:
        tmp.unlink(missing_ok=True)
        host = ""
        try:
            host = httpx.URL(current).host or ""
        except Exception:
            pass
        detail = re.sub(r"https?://\S+", "<url>", str(e))[:200]
        logger.warning(
            "document fetch failed: host=%s pinned_ip=%s err=%s detail=%s",
            host,
            pinned_ip,
            type(e).__name__,
            detail,
        )
        if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)):
            raise DocFetchError(
                f"网络错误：{type(e).__name__}（已固定 IP {pinned_ip}，"
                "不尝试其他解析地址）"
            ) from e
        raise DocFetchError(f"网络错误：{type(e).__name__}") from e
    except DocFetchError:
        tmp.unlink(missing_ok=True)
        raise
    except Exception as e:  # noqa: BLE001 - 统一折成可回执的错误
        tmp.unlink(missing_ok=True)
        try:
            host = httpx.URL(current).host or ""
        except Exception:
            host = ""
        logger.warning(
            "document download failed: host=%s err=%s", host, type(e).__name__
        )
        raise DocFetchError(f"下载失败：{type(e).__name__}") from e
    finally:
        await client.aclose()
