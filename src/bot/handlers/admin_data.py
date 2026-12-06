from __future__ import annotations

import html
import io

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from src.bot.keyboards import build_data_menu_keyboard
from src.bot.states import UploadStates
from src.data.school_seed import build_seed_data
from src.db.repository import SchoolRepository
from src.domain.models import BotUser
from src.services.excel_io import (
    export_schedule_workbook,
    generate_template_workbook,
    parse_csv_or_zip_upload,
    parse_excel_upload,
)
from src.solver.validator import validate_school_data

router = Router(name="admin_data")


async def _send_data_menu(message: Message, repo: SchoolRepository) -> None:
    classes = await repo.get_classes()
    rooms = await repo.get_rooms()
    teachers = await repo.get_teachers()
    cur = await repo.get_curriculum()
    await message.answer(
        "📂 <b>Управление базой школы</b>\n\n"
        "<blockquote>"
        f"• Классов: <b>{len(classes)}</b>\n"
        f"• Кабинетов: <b>{len(rooms)}</b>\n"
        f"• Учителей: <b>{len(teachers)}</b>\n"
        f"• Строк учебного плана: <b>{len(cur)}</b>"
        "</blockquote>",
        reply_markup=build_data_menu_keyboard(),
    )


@router.message(F.text == "📂 Данные (Excel)")
async def msg_data_menu(message: Message, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await message.answer("⛔ Доступно только администратору / завучу.")
        return
    await _send_data_menu(message, repo)


@router.callback_query(F.data == "year:data")
async def cb_year_data(call: CallbackQuery, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    await _send_data_menu(call.message, repo)
    await call.answer()


@router.callback_query(F.data == "data:tpl_empty")
async def cb_tpl_empty(call: CallbackQuery, bot_user: BotUser) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    data = generate_template_workbook(prefilled=False)
    await call.message.answer_document(
        BufferedInputFile(data, filename="shablon_raspisanie_empty.xlsx"),
        caption="📄 Пустой шаблон для заполнения. После заполнения отправьте его обратно через «📤 Загрузить свой Excel».",
    )
    await call.answer()


@router.callback_query(F.data == "data:tpl_seed")
async def cb_tpl_seed(call: CallbackQuery, bot_user: BotUser) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    data = generate_template_workbook(prefilled=True)
    await call.message.answer_document(
        BufferedInputFile(data, filename="shablon_school_45_classes.xlsx"),
        caption="📄 Предзаполненный шаблон с реальными кабинетами с фото этажей и 45 классами.",
    )
    await call.answer()


@router.callback_query(F.data == "data:load_seed")
async def cb_load_seed(call: CallbackQuery, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    classes, rooms, teachers, curriculum = build_seed_data()
    await repo.replace_school_data(classes, rooms, teachers, curriculum)
    await call.message.answer(
        "✅ <b>Демо-база школы загружена!</b>\n\n"
        "<blockquote>"
        f"• Классов: <b>{len(classes)}</b> (5–11 классы, две смены)\n"
        f"• Кабинетов: <b>{len(rooms)}</b>\n"
        f"• Учителей: <b>{len(teachers)}</b>\n"
        f"• Позиций учебного плана: <b>{len(curriculum)}</b>"
        "</blockquote>\n\n"
        "Теперь откройте «🗓 Годовое расписание» → «🚀 Сгенерировать годовую сетку»."
    )
    await call.answer("База загружена")


@router.callback_query(F.data == "data:upload")
async def cb_upload_prompt(call: CallbackQuery, bot_user: BotUser, state: FSMContext) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    await state.set_state(UploadStates.waiting_excel_file)
    await call.message.answer(
        "📤 Отправьте сюда заполненный файл <b>.xlsx</b> (или <b>.zip</b> архив с CSV-таблицами).\n"
        "Для отмены отправьте /cancel."
    )
    await call.answer()


@router.message(UploadStates.waiting_excel_file, F.text == "/cancel")
async def msg_upload_cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Загрузка отменена.")


@router.message(UploadStates.waiting_excel_file, F.document)
async def msg_receive_upload(message: Message, bot_user: BotUser, state: FSMContext, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await state.clear()
        return

    doc = message.document
    filename = doc.file_name or "upload.xlsx"
    buf = io.BytesIO()
    await message.bot.download(doc, destination=buf)
    raw = buf.getvalue()

    if filename.lower().endswith(".xlsx"):
        parsed = parse_excel_upload(raw)
    elif filename.lower().endswith(".zip") or filename.lower().endswith(".csv"):
        parsed = parse_csv_or_zip_upload(filename, raw)
    else:
        await message.answer("❌ Поддерживаются только файлы `.xlsx` или `.zip` (с CSV).")
        return

    if parsed.errors:
        preview = "\n".join(f"• {html.escape(e)}" for e in parsed.errors[:12])
        await message.answer(f"❌ <b>Ошибки разбора файла:</b>\n<blockquote>{preview}</blockquote>")
        return

    val = validate_school_data(parsed.classes, parsed.rooms, parsed.teachers, parsed.curriculum)
    if not val.is_valid:
        preview = "\n".join(f"• {html.escape(e)}" for e in val.errors[:12])
        await message.answer(f"❌ <b>Данные не прошли проверку:</b>\n<blockquote>{preview}</blockquote>")
        return

    await repo.replace_school_data(parsed.classes, parsed.rooms, parsed.teachers, parsed.curriculum)
    if parsed.settings is not None:
        await repo.save_settings(parsed.settings)
    await state.clear()

    warn_txt = ""
    if val.warnings:
        warn_txt = "\n\n⚠️ <b>Предупреждения:</b>\n<blockquote>" + "\n".join(f"• {html.escape(w)}" for w in val.warnings[:8]) + "</blockquote>"

    await message.answer(
        f"✅ <b>База обновлена</b> из <code>{html.escape(filename)}</code>\n\n"
        "<blockquote>"
        f"• Классов: <b>{len(parsed.classes)}</b>\n"
        f"• Кабинетов: <b>{len(parsed.rooms)}</b>\n"
        f"• Учителей: <b>{len(parsed.teachers)}</b>\n"
        f"• Строк учебного плана: <b>{len(parsed.curriculum)}</b>"
        f"</blockquote>{warn_txt}\n\n"
        "Откройте «🗓 Годовое расписание» → «🚀 Сгенерировать годовую сетку» для составления расписания."
    )


@router.callback_query(F.data == "data:export")
async def cb_export_schedule(call: CallbackQuery, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    lessons = await repo.get_master_schedule()
    if not lessons:
        await call.answer("Расписание еще не составлено", show_alert=True)
        return
    classes = await repo.get_classes()
    teachers = await repo.get_teachers()
    rooms = await repo.get_rooms()
    canteen = await repo.get_canteen_schedule()
    xlsx_bytes = export_schedule_workbook(lessons, classes, teachers, rooms, canteen)
    await call.message.answer_document(
        BufferedInputFile(xlsx_bytes, filename="raspisanie_shkoly.xlsx"),
        caption="📊 Готовое расписание школы (1 смена, 2 смена, учителя, кабинеты, столовая, звонки).",
    )
    await call.answer()
