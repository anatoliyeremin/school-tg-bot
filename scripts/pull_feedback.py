from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.db.repository import SchoolRepository, format_feedback_markdown


def _read_bot_token_from_env(env_path: Path) -> str:
    if not env_path.exists():
        return ""
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() == "BOT_TOKEN":
            return v.strip().strip('"').strip("'")
    return ""


def _compute_export_token(bot_token: str) -> str:
    return hmac.new(bot_token.encode("utf-8"), b"feedback-export", hashlib.sha256).hexdigest()


async def _pull_local(db_path: Path, status: str | None, out_format: str) -> str:
    repo = SchoolRepository(db_path)
    await repo.init_db()
    items = await repo.list_feedback(status=status)
    if out_format == "json":
        return json.dumps([it.model_dump() for it in items], ensure_ascii=False, indent=2)
    return format_feedback_markdown(items)


def _pull_remote(base_url: str, token: str, status: str | None, out_format: str) -> str:
    url = base_url.rstrip("/") + f"/api/admin/feedback?format={out_format}"
    if status:
        url += f"&status={status}"
    req = urllib.request.Request(url, headers={"X-Admin-Export-Token": token})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.read().decode("utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Выгрузка идей и обратной связи из school-tg-bot")
    parser.add_argument("--db", default="data/school_schedule.db", help="Путь к локальной SQLite БД")
    parser.add_argument("--url", default="", help="URL удалённого сервера (вместо локальной БД)")
    parser.add_argument("--status", default="all", choices=["all", "new", "planned", "done", "rejected"])
    parser.add_argument("--format", default="md", choices=["md", "json"])
    parser.add_argument("--out", default="", help="Сохранить результат в файл")
    args = parser.parse_args()

    st_filter = None if args.status == "all" else args.status
    if args.url:
        bot_token = _read_bot_token_from_env(ROOT / ".env")
        if not bot_token:
            print("BOT_TOKEN не найден в .env — не удаётся вычислить X-Admin-Export-Token.", file=sys.stderr)
            return 1
        out_text = _pull_remote(args.url, _compute_export_token(bot_token), st_filter, args.format)
    else:
        db_path = Path(args.db)
        if not db_path.is_absolute():
            db_path = ROOT / db_path
        out_text = asyncio.run(_pull_local(db_path, st_filter, args.format))

    if args.out:
        out_path = Path(args.out)
        out_path.write_text(out_text, encoding="utf-8")
        print(f"Сохранено в {out_path}")
    else:
        print(out_text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
