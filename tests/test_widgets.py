from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.bot.handlers.widgets import handle_widget_query
from src.bot.widget_sender import send_widget_or_fallback
from src.data.school_seed import build_seed_data
from src.db.repository import SchoolRepository
from src.domain.models import BotUser, DailyOverride, ScheduledLesson, ShortenedDayConfig
from src.services.canteen import build_canteen_schedule
from src.services.widgets import (
    WIDGET_MAX_RAW_BYTES,
    WIDGET_MAX_ZLIB_BYTES,
    build_admin_settings_widget,
    build_bells_and_canteen_widget,
    build_class_schedule_widget,
    build_substitutions_widget,
    build_teacher_schedule_widget,
    widget_compressed_size,
)


def _assert_widget_fits(html_str: str, name: str) -> None:
    raw = len(html_str.encode("utf-8"))
    z = widget_compressed_size(html_str)
    assert raw <= WIDGET_MAX_RAW_BYTES, f"{name}: raw {raw} > {WIDGET_MAX_RAW_BYTES}"
    assert z <= WIDGET_MAX_ZLIB_BYTES, f"{name}: zlib {z} > {WIDGET_MAX_ZLIB_BYTES}"
    assert "<script>" in html_str and "</script>" in html_str
    # Must never contain an unescaped </script> inside JSON payload
    assert html_str.count("</script>") == 1


def test_all_five_widgets_within_telegram_limits_and_xss_safe() -> None:
    classes, _, _, _ = build_seed_data()
    canteen, _ = build_canteen_schedule(classes, tables_count=8)

    # Dense 8-lesson x 5-day schedule with split lessons & malicious </script> string
    week_cls = [
        ScheduledLesson(
            day=d,
            global_slot=s,
            class_name="10А",
            subject="Ин.яз. </script><img onerror=1>" if s == 2 else f"Предмет_{s}",
            teacher_1="Иванова Е.А.",
            room_1="402",
            is_split=(s == 2),
            teacher_2="Петрова О.В." if s == 2 else None,
            room_2="115" if s == 2 else None,
            is_substituted=(d == 0 and s == 1),
            substitution_note="Замена" if (d == 0 and s == 1) else None,
        )
        for d in range(5)
        for s in range(1, 9)
    ]

    w1, cap1, _ = build_class_schedule_widget(
        "10А",
        week_cls,
        initial_day=0,
        date_label="2026-12-07",
        canteen=canteen[0],
        shortened=ShortenedDayConfig(date_str="2026-12-07", lesson_minutes=30, max_lessons=4),
    )
    _assert_widget_fits(w1, "class_schedule")
    assert "10А" in cap1

    w2, cap2, _ = build_teacher_schedule_widget("Иванова Е.А.", week_cls, initial_day=1, home_room="203")
    _assert_widget_fits(w2, "teacher_schedule")
    assert "Иванова" in cap2

    w3, _, _ = build_bells_and_canteen_widget(
        canteen,
        initial_tab="cant",
        shortened=ShortenedDayConfig(date_str="2026-12-07", lesson_minutes=30, max_lessons=4),
    )
    _assert_widget_fits(w3, "bells_and_canteen")

    w4, _, chat_data = build_admin_settings_widget(
        {"classes": 45, "rooms": 33, "teachers": 70, "lessons": 1356},
        sanpin_enabled=True,
        canteen_tables=8,
    )
    _assert_widget_fits(w4, "admin_settings")
    assert chat_data is not None and json.loads(chat_data)["tables"] == 8

    ovs = [
        DailyOverride(
            date_str="2026-12-07",
            class_name=f"5{chr(1040 + i)}",
            day=0,
            global_slot=(i % 5) + 1,
            action="cancel" if i % 2 == 0 else "replace",
            subject="Матем.",
            new_teacher_1="Козлова И.Ю.",
            new_room_1="403",
            reason="Болезнь",
        )
        for i in range(10)
    ]
    w5, _, _ = build_substitutions_widget("2026-12-07", ovs, ["Смирнова Г.В."])
    _assert_widget_fits(w5, "substitutions")


@pytest.mark.asyncio
async def test_send_widget_or_fallback_paths() -> None:
    bot_ok = SimpleNamespace(
        send_widget=AsyncMock(return_value=None),
        send_message=AsyncMock(return_value=None),
    )
    sent = await send_widget_or_fallback(
        bot_ok,
        123456,
        html="<html><body>ok</body></html>",
        caption="Test",
        fallback_text="fallback",
        enable_widget=True,
    )
    assert sent is True
    bot_ok.send_widget.assert_awaited_once()
    bot_ok.send_message.assert_not_awaited()

    # Group chat (negative chat_id) must fall back to send_message
    bot_grp = SimpleNamespace(
        send_widget=AsyncMock(return_value=None),
        send_message=AsyncMock(return_value=None),
    )
    sent_grp = await send_widget_or_fallback(
        bot_grp,
        -100123456,
        html="<html><body>ok</body></html>",
        caption="Test",
        fallback_text="fallback",
        enable_widget=True,
    )
    assert sent_grp is False
    bot_grp.send_widget.assert_not_awaited()
    bot_grp.send_message.assert_awaited_once()

    # Telegram error on send_widget must fall back gracefully
    bot_err = SimpleNamespace(
        send_widget=AsyncMock(side_effect=RuntimeError("Bad Request")),
        send_message=AsyncMock(return_value=None),
    )
    sent_err = await send_widget_or_fallback(
        bot_err,
        123456,
        html="<html><body>ok</body></html>",
        caption="Test",
        fallback_text="fallback",
        enable_widget=True,
    )
    assert sent_err is False
    bot_err.send_message.assert_awaited_once()


@pytest.mark.asyncio
async def test_widget_query_handler_updates_settings_and_widget_data(tmp_path) -> None:
    repo = SchoolRepository(tmp_path / "wq.db")
    await repo.init_db()

    fake_bot = SimpleNamespace(
        edit_message_widget_data=AsyncMock(return_value=True),
        answer_widget_query=AsyncMock(return_value=True),
    )
    admin_user = BotUser(user_id=1, role="admin", is_admin=True)

    q1 = SimpleNamespace(
        id="wq_1",
        data="cfg:sanpin",
        chat=SimpleNamespace(id=1),
        message_id=42,
        inline_message_id=None,
        bot=fake_bot,
    )
    await handle_widget_query(q1, admin_user, repo)
    assert (await repo.get_settings()).sanpin_enabled is True
    fake_bot.edit_message_widget_data.assert_awaited_once()
    fake_bot.answer_widget_query.assert_awaited_once_with(widget_query_id="wq_1", data="ok")

    q2 = SimpleNamespace(
        id="wq_2",
        data="cfg:tbl:+",
        chat=SimpleNamespace(id=1),
        message_id=42,
        inline_message_id=None,
        bot=fake_bot,
    )
    await handle_widget_query(q2, admin_user, repo)
    assert (await repo.get_settings()).canteen_tables == 9
