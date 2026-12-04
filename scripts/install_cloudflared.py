from __future__ import annotations

import io
import os
import platform
import ssl
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

import certifi


def _asset_name() -> tuple[str, bool]:
    system = platform.system()
    machine = platform.machine().lower()
    if system == "Darwin":
        if machine in ("arm64", "aarch64"):
            return "cloudflared-darwin-arm64.tgz", True
        return "cloudflared-darwin-amd64.tgz", True
    if system == "Linux":
        if machine in ("arm64", "aarch64"):
            return "cloudflared-linux-arm64", False
        return "cloudflared-linux-amd64", False
    raise RuntimeError(f"Автоустановка cloudflared не поддерживается для {system}/{machine}.")


def main() -> int:
    asset, is_tgz = _asset_name()
    url = f"https://github.com/cloudflare/cloudflared/releases/latest/download/{asset}"
    target = Path(sys.executable).parent / "cloudflared"

    print(f"⬇️ Скачиваю {url}...")
    cafile = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE") or certifi.where()
    ctx = ssl.create_default_context(cafile=cafile)
    req = urllib.request.Request(url, headers={"User-Agent": "school-tg-bot-installer"})
    with urllib.request.urlopen(req, context=ctx, timeout=60) as resp:
        data = resp.read()

    if is_tgz:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
            member = next((m for m in tf.getmembers() if m.isfile() and Path(m.name).name == "cloudflared"), None)
            if member is None:
                raise RuntimeError("В архиве не найден бинарник cloudflared.")
            extracted = tf.extractfile(member)
            if extracted is None:
                raise RuntimeError("Не удалось извлечь cloudflared.")
            target.write_bytes(extracted.read())
    else:
        target.write_bytes(data)

    os.chmod(target, 0o755)
    ver = subprocess.check_output([str(target), "--version"], text=True).strip()
    print(f"✅ Установлен: {target} ({ver})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
