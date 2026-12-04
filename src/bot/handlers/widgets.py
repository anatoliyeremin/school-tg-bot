from __future__ import annotations

import json

from aiogram import Router
from aiogram.types import WidgetQuery

from src.db.repository import SchoolRepository
from src.domain.models import BotUser
from src.services.canteen import build_canteen_schedule

router = Router(name="widgets")


@router.widget_query()
async def handle_widget_query(
    query: WidgetQuery,
    bot_user: BotUser,
    repo: SchoolRepository,
) -> None:
    cmd = (query.data or "").strip()
    if not cmd.startswith("cfg:"):
        await query.bot.answer_widget_query(widget_query_id=query.id, data="unknown")
        return

    if not bot_user.is_admin:
        await query.bot.answer_widget_query(widget_query_id=query.id, data="forbidden")
        return

    settings = await repo.get_settings()
    classes = await repo.get_classes()
    rooms = await repo.get_rooms()
    teachers = await repo.get_teachers()
    lessons = await repo.get_master_schedule()

    if cmd == "cfg:sanpin":
        settings.sanpin_enabled = not settings.sanpin_enabled
        await repo.save_settings(settings)
    elif cmd == "cfg:tbl:+":
        settings.canteen_tables = min(30, settings.canteen_tables + 1)
        await repo.save_settings(settings)
        if classes and lessons:
            canteen, _ = build_canteen_schedule(classes, settings.canteen_tables)
            await repo.save_master_schedule(lessons, canteen)
    elif cmd == "cfg:tbl:-":
        settings.canteen_tables = max(1, settings.canteen_tables - 1)
        await repo.save_settings(settings)
        if classes and lessons:
            canteen, _ = build_canteen_schedule(classes, settings.canteen_tables)
            await repo.save_master_schedule(lessons, canteen)

    new_state = json.dumps(
        {
            "sanpin": settings.sanpin_enabled,
            "tables": settings.canteen_tables,
            "cls": len(classes),
            "rm": len(rooms),
            "tch": len(teachers),
            "les": len(lessons),
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )

    if query.chat is not None and query.message_id is not None:
        await query.bot.edit_message_widget_data(
            chat_id=query.chat.id,
            message_id=query.message_id,
            chat_data=new_state,
        )
    elif query.inline_message_id is not None:
        await query.bot.edit_message_widget_data(
            inline_message_id=query.inline_message_id,
            chat_data=new_state,
        )

    await query.bot.answer_widget_query(widget_query_id=query.id, data="ok")
