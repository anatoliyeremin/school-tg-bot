from __future__ import annotations

from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import Message, TelegramObject

from src.config import Config
from src.db.repository import SchoolRepository
from src.domain.models import BotUser


class ContextMiddleware(BaseMiddleware):
    """Injects repository, config, and current BotUser into handler data."""

    def __init__(self, repo: SchoolRepository, config: Config, webapp_url: str | None = None) -> None:
        self.repo = repo
        self.config = config
        self.webapp_url = webapp_url

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        data["repo"] = self.repo
        data["config"] = self.config
        data["webapp_url"] = self.webapp_url

        tg_user = data.get("event_from_user")
        if tg_user is not None:
            db_user = await self.repo.get_user(tg_user.id)
            is_env_admin = tg_user.id in self.config.admin_ids
            if db_user is None:
                # If ADMIN_IDS is empty (dev mode), first N users (AUTO_DEV_ADMINS) become admins automatically
                first_dev_admin = (
                    (not self.config.admin_ids)
                    and (await self.repo.count_users()) < self.config.auto_dev_admins
                )
                is_admin = is_env_admin or first_dev_admin
                db_user = BotUser(
                    user_id=tg_user.id,
                    username=tg_user.username,
                    full_name=tg_user.full_name,
                    role="admin" if is_admin else "student",
                    is_admin=is_admin,
                )
                await self.repo.upsert_user(db_user)
            elif is_env_admin and not db_user.is_admin:
                db_user.is_admin = True
                db_user.role = "admin"
                await self.repo.upsert_user(db_user)
            data["bot_user"] = db_user

        return await handler(event, data)
