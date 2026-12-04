from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import ssl
import sys
import tempfile
from pathlib import Path

import aiohttp
import certifi

logger = logging.getLogger(__name__)
_CF_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
_LHR_URL_RE = re.compile(r"https://[a-z0-9-]+\.lhr\.life")
_PINGGY_URL_RE = re.compile(
    r"https://[a-z0-9-]+\.(?:run\.pinggy-free\.link|free\.pinggy\.net|a\.free\.pinggy\.link)"
)


def find_cloudflared() -> str | None:
    exe_name = "cloudflared.exe" if sys.platform == "win32" else "cloudflared"
    venv_candidate = Path(sys.executable).parent / exe_name
    if venv_candidate.exists():
        return str(venv_candidate)
    found = shutil.which("cloudflared")
    if found:
        return found
    for candidate in ("/opt/homebrew/bin/cloudflared", "/usr/local/bin/cloudflared"):
        if Path(candidate).exists():
            return candidate
    return None


async def verify_tunnel_url(url: str, *, retries: int = 4, delay: float = 1.2) -> bool:
    """Confirm that the public HTTPS tunnel actually proxies GET /api/health -> 200."""
    health_url = f"{url.rstrip('/')}/api/health"
    cafile = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE") or certifi.where()
    ssl_ctx = ssl.create_default_context(cafile=cafile)

    for attempt in range(1, retries + 1):
        try:
            timeout = aiohttp.ClientTimeout(total=6)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(health_url, ssl=ssl_ctx) as resp:
                    if resp.status == 200:
                        return True
                    logger.warning("Проверка %s (попытка %d): HTTP %s", health_url, attempt, resp.status)
        except Exception as exc:
            logger.warning("Проверка %s (попытка %d): %s", health_url, attempt, exc)
        if attempt < retries:
            await asyncio.sleep(delay)
    return False


async def _read_url_from_proc(
    proc: asyncio.subprocess.Process,
    pattern: re.Pattern[str],
    timeout: float,
    label: str,
    *,
    require_substring: str | None = None,
) -> str | None:
    found_url: str | None = None
    registered = require_substring is None
    last_line = ""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    try:
        while loop.time() < deadline and proc.stdout is not None:
            remaining = max(0.1, deadline - loop.time())
            try:
                line_bytes = await asyncio.wait_for(proc.stdout.readline(), timeout=remaining)
            except asyncio.TimeoutError:
                break
            if not line_bytes:
                break
            line = line_bytes.decode("utf-8", errors="replace").strip()
            if line:
                last_line = line
            if not found_url:
                match = pattern.search(line)
                if match:
                    found_url = match.group(0)
            if require_substring and require_substring in line:
                registered = True
            if found_url and registered:
                return found_url
    except Exception as exc:
        logger.warning("Ошибка чтения вывода %s: %s", label, exc)
    if (not found_url or not registered) and last_line:
        logger.warning("%s завершился без активного туннеля (%s)", label, last_line)
    return None


async def start_cloudflared_tunnel(
    port: int,
    *,
    timeout: float = 18.0,
) -> tuple[asyncio.subprocess.Process | None, str | None]:
    """
    Launch a free Cloudflare Quick Tunnel over HTTP/2 (TCP/443, avoids QUIC UDP blocks)
    and wait for both the URL and Registered tunnel connection confirmation.
    """
    binary = find_cloudflared()
    if not binary:
        logger.info("cloudflared не найден; авто-туннель cloudflared пропущен.")
        return None, None

    proc = await asyncio.create_subprocess_exec(
        binary,
        "tunnel",
        "--no-autoupdate",
        "--protocol",
        "http2",
        "--url",
        f"http://127.0.0.1:{port}",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )

    found_url = await _read_url_from_proc(
        proc,
        _CF_URL_RE,
        timeout,
        "cloudflared",
        require_substring="Registered tunnel connection",
    )
    if not found_url:
        logger.warning("Не удалось зарегистрировать туннель cloudflared за %.1f сек.", timeout)
        await stop_tunnel(proc)
        return None, None

    asyncio.create_task(_drain_stream(proc.stdout))
    return proc, found_url


async def start_pinggy_tunnel(
    port: int,
    *,
    timeout: float = 18.0,
) -> tuple[asyncio.subprocess.Process | None, str | None]:
    """
    Launch a zero-install free Pinggy HTTPS tunnel over SSH (port 443).
    Uses a temporary SSH_ASKPASS script so OpenSSH never hangs on password prompt.
    """
    ssh_bin = shutil.which("ssh")
    if not ssh_bin:
        return None, None

    askpass_fd, askpass_path = tempfile.mkstemp(prefix="pinggy_askpass_", suffix=".sh")
    try:
        os.write(askpass_fd, b"#!/bin/sh\necho \"\"\n")
    finally:
        os.close(askpass_fd)
    os.chmod(askpass_path, 0o700)

    env = dict(os.environ)
    env["SSH_ASKPASS"] = askpass_path
    env["SSH_ASKPASS_REQUIRE"] = "force"
    env.setdefault("DISPLAY", ":0")

    try:
        proc = await asyncio.create_subprocess_exec(
            ssh_bin,
            "-p",
            "443",
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            "UserKnownHostsFile=/dev/null",
            "-o",
            "ServerAliveInterval=30",
            "-o",
            "ConnectTimeout=8",
            "-T",
            "-R",
            f"0:127.0.0.1:{port}",
            "free.pinggy.io",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
        )

        found_url = await _read_url_from_proc(proc, _PINGGY_URL_RE, timeout, "pinggy")
        if not found_url:
            logger.warning("Не удалось получить URL от pinggy за %.1f сек.", timeout)
            await stop_tunnel(proc)
            return None, None

        asyncio.create_task(_drain_stream(proc.stdout))
        return proc, found_url
    finally:
        try:
            os.unlink(askpass_path)
        except OSError:
            pass


async def start_localhost_run_tunnel(
    port: int,
    *,
    timeout: float = 15.0,
) -> tuple[asyncio.subprocess.Process | None, str | None]:
    ssh_bin = shutil.which("ssh")
    if not ssh_bin:
        return None, None

    proc = await asyncio.create_subprocess_exec(
        ssh_bin,
        "-o",
        "StrictHostKeyChecking=no",
        "-o",
        "UserKnownHostsFile=/dev/null",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "ServerAliveInterval=30",
        "-T",
        "-R",
        f"80:127.0.0.1:{port}",
        "nokey@localhost.run",
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )

    found_url = await _read_url_from_proc(proc, _LHR_URL_RE, timeout, "localhost.run")
    if not found_url:
        await stop_tunnel(proc)
        return None, None

    asyncio.create_task(_drain_stream(proc.stdout))
    return proc, found_url


async def start_auto_tunnel(port: int) -> tuple[asyncio.subprocess.Process | None, str | None]:
    """
    Try cloudflared (HTTP/2), then Pinggy SSH, then localhost.run SSH.
    Verifies GET /api/health returns 200 before accepting a tunnel URL.
    """
    for starter in (start_cloudflared_tunnel, start_pinggy_tunnel, start_localhost_run_tunnel):
        proc, url = await starter(port)
        if url:
            if await verify_tunnel_url(url):
                logger.info("✅ Туннель проверен (HTTP 200): %s", url)
                return proc, url
            logger.warning("Туннель %s не прошел проверку /api/health; пробую следующий вариант...", url)
            await stop_tunnel(proc)
    return None, None


async def _drain_stream(stream: asyncio.StreamReader | None) -> None:
    if stream is None:
        return
    try:
        while await stream.readline():
            pass
    except Exception:
        pass


async def stop_tunnel(proc: asyncio.subprocess.Process | None) -> None:
    if proc is None or proc.returncode is not None:
        return
    proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), timeout=5.0)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
