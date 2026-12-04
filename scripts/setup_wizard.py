from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

_TOKEN_RE = re.compile(r"^\d{6,15}:[A-Za-z0-9_-]{20,}$")
_PLACEHOLDER = "your_telegram_bot_token_here"


def validate_bot_token(token: str | None) -> bool:
    """Validate Telegram Bot API token format (digits:secret) and reject placeholders."""
    if not token:
        return False
    cleaned = token.strip()
    if cleaned == _PLACEHOLDER:
        return False
    return bool(_TOKEN_RE.match(cleaned))


def parse_env_lines(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, val = stripped.split("=", 1)
        values[key.strip()] = val.strip()
    return values


def _render_env(base_text: str, updates: dict[str, str]) -> str:
    seen: set[str] = set()
    out_lines: list[str] = []
    for line in base_text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in updates:
                out_lines.append(f"{key}={updates[key]}")
                seen.add(key)
                continue
        out_lines.append(line)

    for key, val in updates.items():
        if key not in seen:
            out_lines.append(f"{key}={val}")

    return "\n".join(out_lines).rstrip() + "\n"


def ensure_env_file(
    env_path: Path,
    example_path: Path,
    *,
    non_interactive: bool = False,
    bot_token: str | None = None,
    admin_ids: str | None = None,
) -> bool:
    """
    Ensure `.env` exists and contains a valid BOT_TOKEN.
    Returns True when `.env` is ready; False if token is missing/invalid in non-interactive mode.
    """
    base_text = ""
    if env_path.exists():
        base_text = env_path.read_text(encoding="utf-8")
    elif example_path.exists():
        base_text = example_path.read_text(encoding="utf-8")
    else:
        base_text = (
            f"BOT_TOKEN={_PLACEHOLDER}\n"
            "ADMIN_IDS=\n"
            "DB_PATH=data/school_schedule.db\n"
            "SOLVER_TIME_LIMIT=25\n"
            "CANTEEN_TABLES=8\n"
            "AUTO_SEED_DEMO=true\n"
        )

    existing = parse_env_lines(base_text)
    current_token = bot_token if bot_token is not None else existing.get("BOT_TOKEN", "")

    if validate_bot_token(current_token) and bot_token is None and admin_ids is None:
        if not env_path.exists():
            env_path.write_text(base_text, encoding="utf-8")
        return True

    updates: dict[str, str] = {}
    if validate_bot_token(current_token):
        updates["BOT_TOKEN"] = current_token.strip()
        if admin_ids is not None:
            updates["ADMIN_IDS"] = admin_ids.strip()
        env_path.write_text(_render_env(base_text, updates), encoding="utf-8")
        return True

    if non_interactive:
        return False

    print("\n=== Первичная настройка school-tg-bot ===")
    print("Получите токен у @BotFather в Telegram (/newbot) и вставьте его ниже.")
    while True:
        entered = input("BOT_TOKEN: ").strip()
        if validate_bot_token(entered):
            updates["BOT_TOKEN"] = entered
            break
        print("❌ Похоже, токен неверный. Ожидается формат вида 123456789:AAH...")

    if admin_ids is None:
        raw_admins = input(
            "ADMIN_IDS через запятую (Enter — пропустить, тогда админом станет первый /start): "
        ).strip()
        updates["ADMIN_IDS"] = raw_admins
    else:
        updates["ADMIN_IDS"] = admin_ids.strip()

    env_path.write_text(_render_env(base_text, updates), encoding="utf-8")
    print(f"✅ Файл {env_path} успешно создан.\n")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Мастер настройки .env для school-tg-bot")
    parser.add_argument("--env", default=".env", help="Путь к .env")
    parser.add_argument("--example", default=".env.example", help="Путь к .env.example")
    parser.add_argument("--bot-token", default=None, help="Токен Telegram-бота")
    parser.add_argument("--admin-ids", default=None, help="Telegram ID админов через запятую")
    parser.add_argument("--non-interactive", action="store_true", help="Не спрашивать ввод в консоли")
    args = parser.parse_args()

    ok = ensure_env_file(
        Path(args.env),
        Path(args.example),
        non_interactive=args.non_interactive,
        bot_token=args.bot_token,
        admin_ids=args.admin_ids,
    )
    if not ok:
        print("❌ BOT_TOKEN не задан или некорректен.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
