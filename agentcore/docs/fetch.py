"""文档下载：只接受公网 https，逐跳 SSRF 校验，流式大小上限。

为什么单独一份而不复用 ``plugins/qq_agent_adapter/media.py``：
- 图片链路有**域名白名单**（只允许 QQ 图床），而文档下载的 URL 来自协议端
  文件通道（ftn.qq.com 等），域名会变，不能把图片白名单套过来；
- 但 SSRF 防线必须同口径：每跳解析域名、任一地址落在内网/保留段即拒绝，
  重定向逐跳复查，禁止 ``file://``/``data:``。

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


async def host_ips_are_safe(host: str) -> tuple[bool, str]:
    """解析 host 的全部地址，任一落在内网/保留段即拒绝（防 SSRF）。"""
    if not host:
        return False, "空 host"
    try:
        infos = await asyncio.to_thread(
            socket.getaddrinfo, host, None, proto=socket.IPPROTO_TCP
        )
    except OSError as e:
        return False, f"域名无法解析：{e.strerror or e}"
    ips = {str(info[4][0]) for info in infos if info[4]}
    if not ips:
        return False, "域名无解析结果"
    for ip in sorted(ips):
        if _is_forbidden_ip(ip):
            return False, f"目标解析到内网/保留地址：{ip}"
    return True, ""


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
    ok, why = await _safe_url(current)
    if not ok:
        raise DocFetchError(why)
    dest_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(dest_dir, 0o700)
    dest = dest_dir / filename
    tmp = dest.with_name(dest.name + ".part")
    own_client = client is None
    if client is None:
        client = httpx.AsyncClient(
            timeout=_TIMEOUT,
            follow_redirects=False,
            headers={"User-Agent": "Mozilla/5.0 (yunbot)"},
        )
    try:
        async with asyncio.timeout(_TOTAL_DEADLINE):
            for _hop in range(_MAX_REDIRECTS + 1):
                ok, why = await _safe_url(current)
                if not ok:
                    raise DocFetchError(why)
                async with client.stream("GET", current) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        loc = resp.headers.get("location") or ""
                        current = str(httpx.URL(current).join(loc))
                        continue
                    if resp.status_code >= 400:
                        raise DocFetchError(f"HTTP {resp.status_code}")
                    total = 0
                    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                    try:
                        os.fchmod(fd, 0o600)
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
            "document fetch failed: host=%s err=%s detail=%s",
            host,
            type(e).__name__,
            detail,
        )
        raise DocFetchError(f"网络错误：{type(e).__name__}") from e
    except DocFetchError:
        tmp.unlink(missing_ok=True)
        raise
    except Exception as e:  # noqa: BLE001 - 统一折成可回执的错误
        tmp.unlink(missing_ok=True)
        logger.exception("document download failed: %s", current[:80])
        raise DocFetchError(f"下载失败：{type(e).__name__}") from e
    finally:
        if own_client:
            await client.aclose()
