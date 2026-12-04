from __future__ import annotations

import argparse
import asyncio
import importlib
import sys
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.setup_wizard import parse_env_lines, validate_bot_token  # noqa: E402


def _check_python() -> tuple[bool, str]:
    ok = sys.version_info >= (3, 11)
    ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    return ok, f"Python {ver}" + ("" if ok else " (нужен 3.11+)")


def _check_imports() -> tuple[bool, str]:
    required = ("aiogram", "aiohttp", "ortools.sat.python.cp_model", "openpyxl", "aiosqlite", "pydantic", "dotenv")
    missing: list[str] = []
    for mod in required:
        try:
            importlib.import_module(mod)
        except Exception:
            missing.append(mod)
    if missing:
        return False, f"Не найдены модули: {', '.join(missing)}"
    return True, "Зависимости (aiogram, aiohttp, ortools, openpyxl, aiosqlite, pydantic) установлены"


def _check_env(allow_missing_token: bool) -> tuple[bool, str]:
    env_path = ROOT_DIR / ".env"
    if not env_path.exists():
        if allow_missing_token:
            return True, ".env еще не создан (будет создан при первом запуске ./start.sh)"
        return False, "Файл .env не найден"

    vals = parse_env_lines(env_path.read_text(encoding="utf-8"))
    token = vals.get("BOT_TOKEN", "")
    if validate_bot_token(token):
        return True, ".env найден, формат BOT_TOKEN корректен"
    if allow_missing_token:
        return True, ".env найден, но BOT_TOKEN пока не заполнен (запросится при запуске)"
    return False, "В .env отсутствует или некорректен BOT_TOKEN"


async def _check_db_init() -> tuple[bool, str]:
    from src.db.repository import SchoolRepository

    with tempfile.TemporaryDirectory() as tmpdir:
        repo = SchoolRepository(Path(tmpdir) / "doctor_check.db")
        await repo.init_db()
    return True, "SQLite база данных инициализируется корректно"


def main() -> int:
    parser = argparse.ArgumentParser(description="Проверка готовности school-tg-bot")
    parser.add_argument("--allow-missing-token", action="store_true", help="Не считать пустой BOT_TOKEN ошибкой")
    args = parser.parse_args()

    checks: list[tuple[bool, str]] = [
        _check_python(),
        _check_imports(),
        _check_env(args.allow_missing_token),
    ]
    try:
        checks.append(asyncio.run(_check_db_init()))
    except Exception as exc:
        checks.append((False, f"Ошибка проверки SQLite: {exc}"))

    all_ok = True
    print("\n=== Проверка окружения school-tg-bot ===")
    for ok, msg in checks:
        mark = "✅" if ok else "❌"
        print(f"  {mark} {msg}")
        if not ok:
            all_ok = False
    print("")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
