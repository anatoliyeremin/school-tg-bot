from __future__ import annotations

import asyncio
import html

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from src.bot.keyboards import build_settings_keyboard
from src.bot.states import SettingsStates
from src.bot.widget_sender import send_widget_or_fallback
from src.config import Config
from src.db.repository import SchoolRepository
from src.domain.models import BotUser
from src.services.canteen import build_canteen_schedule
from src.services.widgets import build_admin_settings_widget
from src.solver.scheduler import solve_schedule

router = Router(name="admin_solver")


@router.message(F.text == "🚀 Сгенерировать сетку")
async def msg_generate_schedule(
    message: Message,
    bot_user: BotUser,
    repo: SchoolRepository,
    config: Config,
) -> None:
    if not bot_user.is_admin:
        await message.answer("⛔ Доступно только администратору / завучу.")
        return

    classes = await repo.get_classes()
    rooms = await repo.get_rooms()
    teachers = await repo.get_teachers()
    curriculum = await repo.get_curriculum()
    if not (classes and rooms and teachers and curriculum):
        await message.answer("❌ База данных пуста. Сначала загрузите Excel или демо-базу в разделе «📂 Данные (Excel)».")
        return

    settings = await repo.get_settings()
    if settings.solver_time_limit <= 0:
        settings.solver_time_limit = config.solver_time_limit

    status_msg = await message.answer(
        f"⏳ Запускаю CP-SAT оптимизатор для {len(classes)} классов и {len(curriculum)} позиций плана "
        f"(лимит до {settings.solver_time_limit} сек.)..."
    )

    result = await asyncio.to_thread(solve_schedule, classes, rooms, teachers, curriculum, settings)

    if not result.success:
        err_txt = "\n".join(f"• {html.escape(e)}" for e in result.errors[:10])
        await status_msg.edit_text(f"❌ <b>Не удалось составить расписание:</b>\n<blockquote>{err_txt}</blockquote>")
        return

    await repo.save_master_schedule(result.lessons, result.canteen_assignments)
    m = result.metrics
    warn_txt = ""
    if result.warnings:
        warn_txt = "\n\n⚠️ <b>Замечания:</b>\n<blockquote>" + "\n".join(f"• {html.escape(w)}" for w in result.warnings[:6]) + "</blockquote>"

    await status_msg.edit_text(
        "✅ <b>Расписание успешно составлено и сохранено!</b>\n\n"
        "📊 <b>Показатели качества:</b>\n"
        "<blockquote>"
        f"• Статус решателя: <code>{html.escape(m.status)}</code> (<code>{m.solve_time_sec} сек.</code>)\n"
        f"• Всего уроков в сетке: <b>{m.total_lessons}</b>\n"
        f"• Жестких нарушений (окна/накладки): <b>{m.hard_violations}</b>\n"
        f"• Попаданий в свой кабинет: <b>{m.home_room_match_pct}%</b>\n"
        f"• Разрывов между сменами у учителей: <b>{m.cross_shift_days}</b>\n"
        f"• Суммарно «окон» у учителей: <b>{m.teacher_gaps}</b>\n"
        f"• Нулевых уроков (13:00) во 2-й смене: <b>{m.shift2_zero_lessons}</b>"
        f"</blockquote>{warn_txt}"
    )


@router.message(F.text == "🎛 Настройки солвера")
async def msg_solver_settings(message: Message, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await message.answer("⛔ Доступно только администратору / завучу.")
        return
    settings = await repo.get_settings()
    stats = {
        "classes": len(await repo.get_classes()),
        "rooms": len(await repo.get_rooms()),
        "teachers": len(await repo.get_teachers()),
        "lessons": len(await repo.get_master_schedule()),
    }
    w_html, w_cap, chat_data = build_admin_settings_widget(stats, settings.sanpin_enabled, settings.canteen_tables)
    await send_widget_or_fallback(
        message.bot,
        message.chat.id,
        html=w_html,
        caption=w_cap,
        fallback_text="🎛 <b>Настройки генерации и столовой</b>",
        chat_data=chat_data,
        allow_queries=True,
        reply_markup=build_settings_keyboard(settings.sanpin_enabled, settings.canteen_tables),
    )


@router.callback_query(F.data == "cfg:toggle_sanpin")
async def cb_toggle_sanpin(call: CallbackQuery, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    settings = await repo.get_settings()
    settings.sanpin_enabled = not settings.sanpin_enabled
    await repo.save_settings(settings)
    await call.message.edit_reply_markup(
        reply_markup=build_settings_keyboard(settings.sanpin_enabled, settings.canteen_tables)
    )
    await call.answer("Настройка СанПиН обновлена")


@router.callback_query(F.data == "cfg:canteen_tables")
async def cb_canteen_tables_prompt(call: CallbackQuery, bot_user: BotUser, state: FSMContext) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    await state.set_state(SettingsStates.waiting_canteen_tables)
    await call.message.answer("Введите количество столов в столовой (целое число, например 8):")
    await call.answer()


@router.message(SettingsStates.waiting_canteen_tables)
async def msg_canteen_tables_value(message: Message, state: FSMContext, repo: SchoolRepository) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit() or int(raw) < 1 or int(raw) > 50:
        await message.answer("Введите число от 1 до 50 (или /cancel):")
        return
    tables = int(raw)
    settings = await repo.get_settings()
    settings.canteen_tables = tables
    await repo.save_settings(settings)

    # Recompute canteen schedule immediately if classes exist
    classes = await repo.get_classes()
    lessons = await repo.get_master_schedule()
    if classes and lessons:
        canteen, _ = build_canteen_schedule(classes, tables)
        await repo.save_master_schedule(lessons, canteen)

    await state.clear()
    await message.answer(
        f"✅ Число столов в столовой обновлено: <b>{tables}</b>.",
        reply_markup=build_settings_keyboard(settings.sanpin_enabled, settings.canteen_tables),
    )
