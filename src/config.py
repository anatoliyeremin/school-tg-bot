from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "da", "on"}


@dataclass(frozen=True)
class Config:
    bot_token: str
    admin_ids: set[int] = field(default_factory=set)
    db_path: Path = Path("data/school_schedule.db")
    solver_time_limit: int = 25
    canteen_tables: int = 8
    auto_seed_demo: bool = True
    webapp_port: int = 8080
    webapp_url: str | None = None
    enable_inline_widgets: bool = False
    auto_dev_admins: int = 2
    bot_proxy: str | None = None
    bot_force_ipv4: bool = True

    @classmethod
    def from_env(cls) -> "Config":
        raw_admins = os.getenv("ADMIN_IDS", "").strip()
        admin_ids: set[int] = set()
        for part in raw_admins.split(","):
            part = part.strip()
            if part.isdigit():
                admin_ids.add(int(part))

        raw_webapp_url = os.getenv("WEBAPP_URL", "").strip() or None
        raw_bot_proxy = (os.getenv("BOT_PROXY") or os.getenv("TELEGRAM_PROXY") or "").strip() or None
        return cls(
            bot_token=os.getenv("BOT_TOKEN", "").strip(),
            admin_ids=admin_ids,
            db_path=Path(os.getenv("DB_PATH", "data/school_schedule.db")),
            solver_time_limit=int(os.getenv("SOLVER_TIME_LIMIT", "25")),
            canteen_tables=int(os.getenv("CANTEEN_TABLES", "8")),
            auto_seed_demo=_parse_bool_env("AUTO_SEED_DEMO", True),
            webapp_port=int(os.getenv("WEBAPP_PORT", "8080")),
            webapp_url=raw_webapp_url,
            enable_inline_widgets=_parse_bool_env("ENABLE_INLINE_WIDGETS", False),
            auto_dev_admins=max(1, int(os.getenv("AUTO_DEV_ADMINS", "2"))),
            bot_proxy=raw_bot_proxy,
            bot_force_ipv4=_parse_bool_env("BOT_FORCE_IPV4", True),
        )
