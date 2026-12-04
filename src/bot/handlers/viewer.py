from __future__ import annotations

from datetime import date, timedelta

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton, Message, WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder

from src.bot.keyboards import build_day_selector, build_paginated_keyboard
from src.bot.states import SearchStates
from src.bot.widget_sender import send_widget_or_fallback
from src.db.repository import SchoolRepository
from src.domain.constants import DAY_NAMES_RU, DAY_SHORT_RU
from src.domain.models import BotUser
from src.services.excel_io import export_schedule_workbook
from src.services.schedule_view import (
    date_to_weekday,
    format_class_day,
    format_class_week,
    format_parallel_day,
    format_room_day,
    format_teacher_day,
    format_teacher_week,
    get_effective_day_schedule,
    get_next_school_dates,
    split_telegram_text,
)
from src.services.widgets import build_class_schedule_widget, build_teacher_schedule_widget

router = Router(name="viewer")


async def _send_long(message: Message, text: str) -> None:
    for chunk in split_telegram_text(text):
        await message.answer(chunk)


async def _show_user_day(message: Message, bot_user: BotUser, repo: SchoolRepository, target_date: date) -> None:
    date_str = target_date.strftime("%Y-%m-%d")
    if target_date.weekday() > 4:
        # Advance to Monday automatically with a note
        days_ahead = 7 - target_date.weekday()
        mon_date = target_date + timedelta(days=days_ahead)
        date_str = mon_date.strftime("%Y-%m-%d")
        note = f"<i>({target_date.strftime('%Y-%m-%d')} — выходной, показываем ближайший учебный день {date_str})</i>\n\n"
    else:
        note = ""

    wd = date_to_weekday(date_str)
    lessons, bells, shortened = await get_effective_day_schedule(repo, date_str)
    if not lessons:
        await message.answer(
            "Расписание еще не составлено. Завуч может запустить генерацию в разделе «🚀 Сгенерировать сетку»."
        )
        return

    if bot_user.role == "teacher" and bot_user.teacher_name:
        week_lessons = await repo.get_master_schedule(teacher_name=bot_user.teacher_name)
        teacher_obj = await repo.get_teacher(bot_user.teacher_name)
        w_html, w_cap, _ = build_teacher_schedule_widget(
            bot_user.teacher_name,
            week_lessons,
            initial_day=wd,
            date_label=date_str,
            home_room=teacher_obj.home_room if teacher_obj else None,
            day_override_lessons=lessons,
            day_bells_override=bells,
        )
        txt = note + format_teacher_day(bot_user.teacher_name, wd, lessons, bells, date_label=date_str)
        await send_widget_or_fallback(message.bot, message.chat.id, html=w_html, caption=w_cap, fallback_text=txt)
        return

    if bot_user.class_name:
        canteen = next((c for c in await repo.get_canteen_schedule() if c.class_name == bot_user.class_name), None)
        week_lessons = await repo.get_master_schedule(class_name=bot_user.class_name)
        w_html, w_cap, _ = build_class_schedule_widget(
            bot_user.class_name,
            week_lessons,
            initial_day=wd,
            date_label=date_str,
            canteen=canteen,
            shortened=shortened,
            day_override_lessons=lessons,
            day_bells_override=bells,
        )
        txt = note + format_class_day(
            bot_user.class_name, wd, lessons, bells, date_label=date_str, canteen=canteen, shortened=shortened
        )
        await send_widget_or_fallback(message.bot, message.chat.id, html=w_html, caption=w_cap, fallback_text=txt)
        return

    await message.answer(
        "Сначала выберите свой класс или профиль через «👤 Сменить роль», или используйте «🔎 Классы / Учителя / Кабинеты»."
    )


@router.message(F.text == "📅 Сегодня")
async def msg_today(message: Message, bot_user: BotUser, repo: SchoolRepository) -> None:
    await _show_user_day(message, bot_user, repo, date.today())


@router.message(F.text == "📆 Завтра")
async def msg_tomorrow(message: Message, bot_user: BotUser, repo: SchoolRepository) -> None:
    await _show_user_day(message, bot_user, repo, date.today() + timedelta(days=1))


@router.message(F.text == "🗓 На неделю")
async def msg_week(message: Message, bot_user: BotUser, repo: SchoolRepository) -> None:
    lessons = await repo.get_master_schedule()
    if not lessons:
        await message.answer("Недельное расписание еще не составлено.")
        return

    if bot_user.role == "teacher" and bot_user.teacher_name:
        t_lessons = [l for l in lessons if l.teacher_1 == bot_user.teacher_name or l.teacher_2 == bot_user.teacher_name]
        teacher_obj = await repo.get_teacher(bot_user.teacher_name)
        w_html, w_cap, _ = build_teacher_schedule_widget(
            bot_user.teacher_name,
            t_lessons,
            initial_day=min(4, date.today().weekday()),
            home_room=teacher_obj.home_room if teacher_obj else None,
        )
        await send_widget_or_fallback(
            message.bot,
            message.chat.id,
            html=w_html,
            caption=w_cap,
            fallback_text=format_teacher_week(bot_user.teacher_name, lessons),
        )
        return

    if bot_user.class_name:
        canteen = next((c for c in await repo.get_canteen_schedule() if c.class_name == bot_user.class_name), None)
        c_lessons = [l for l in lessons if l.class_name == bot_user.class_name]
        w_html, w_cap, _ = build_class_schedule_widget(
            bot_user.class_name,
            c_lessons,
            initial_day=min(4, date.today().weekday()),
            canteen=canteen,
        )
        await send_widget_or_fallback(
            message.bot,
            message.chat.id,
            html=w_html,
            caption=w_cap,
            fallback_text=format_class_week(bot_user.class_name, lessons, canteen=canteen),
        )
        return

    await message.answer("Выберите свой класс или учителя через «👤 Сменить роль» или используйте «🔎 Классы / Учителя / Кабинеты».")


@router.message(F.text == "🔎 Классы / Учителя / Кабинеты")
async def msg_browse_menu(message: Message) -> None:
    kb = InlineKeyboardBuilder()
    kb.button(text="🏫 Общее расписание всей школы", callback_data="sch:menu")
    kb.button(text="🎒 По классу", callback_data="br:classes:0")
    kb.button(text="👩‍🏫 По учителю", callback_data="br:teachers:0")
    kb.button(text="🔎 Поиск учителя по имени", callback_data="br:search_teacher")
    kb.button(text="🚪 По кабинету", callback_data="br:rooms:0")
    kb.adjust(1)
    await message.answer("Что вы хотите посмотреть?", reply_markup=kb.as_markup())


@router.callback_query(F.data.startswith("br:classes:"))
async def cb_browse_classes(call: CallbackQuery, repo: SchoolRepository) -> None:
    page = int(call.data.split(":")[-1])
    classes = await repo.get_classes()
    if not classes:
        await call.answer("Список классов пуст", show_alert=True)
        return
    items = [(c.name, f"v_cls:{idx}") for idx, c in enumerate(classes)]
    kb = build_paginated_keyboard(items, prefix="br_c", page=page, columns=4, back_callback="br:menu")
    await call.message.edit_text("Выберите класс:", reply_markup=kb)
    await call.answer()


@router.callback_query(F.data.startswith("br_c:page:"))
async def cb_browse_classes_pg(call: CallbackQuery, repo: SchoolRepository) -> None:
    page = int(call.data.split(":")[-1])
    classes = await repo.get_classes()
    items = [(c.name, f"v_cls:{idx}") for idx, c in enumerate(classes)]
    await call.message.edit_reply_markup(
        reply_markup=build_paginated_keyboard(items, prefix="br_c", page=page, columns=4, back_callback="br:menu")
    )
    await call.answer()


@router.callback_query(F.data.startswith("v_cls:"))
async def cb_view_class(call: CallbackQuery, repo: SchoolRepository) -> None:
    idx = int(call.data.split(":")[1])
    classes = await repo.get_classes()
    if idx < 0 or idx >= len(classes):
        await call.answer("Класс не найден", show_alert=True)
        return
    cls = classes[idx]
    lessons = await repo.get_master_schedule(class_name=cls.name)
    if not lessons:
        await call.answer("Расписание еще не составлено", show_alert=True)
        return
    canteen = next((c for c in await repo.get_canteen_schedule() if c.class_name == cls.name), None)
    w_html, w_cap, _ = build_class_schedule_widget(
        cls.name,
        lessons,
        initial_day=min(4, date.today().weekday()),
        canteen=canteen,
    )
    await send_widget_or_fallback(
        call.bot,
        call.message.chat.id,
        html=w_html,
        caption=w_cap,
        fallback_text=format_class_week(cls.name, lessons, canteen=canteen),
    )
    await call.answer()


@router.callback_query(F.data.startswith("br:teachers:"))
async def cb_browse_teachers(call: CallbackQuery, repo: SchoolRepository) -> None:
    page = int(call.data.split(":")[-1])
    teachers = await repo.get_teachers()
    if not teachers:
        await call.answer("Список учителей пуст", show_alert=True)
        return
    items = [(t.name, f"v_tch:{idx}") for idx, t in enumerate(teachers)]
    kb = build_paginated_keyboard(items, prefix="br_t", page=page, per_page=12, columns=2, back_callback="br:menu")
    await call.message.edit_text("Выберите учителя:", reply_markup=kb)
    await call.answer()


@router.callback_query(F.data.startswith("br_t:page:"))
async def cb_browse_teachers_pg(call: CallbackQuery, repo: SchoolRepository) -> None:
    page = int(call.data.split(":")[-1])
    teachers = await repo.get_teachers()
    items = [(t.name, f"v_tch:{idx}") for idx, t in enumerate(teachers)]
    await call.message.edit_reply_markup(
        reply_markup=build_paginated_keyboard(items, prefix="br_t", page=page, per_page=12, columns=2, back_callback="br:menu")
    )
    await call.answer()


@router.callback_query(F.data.startswith("v_tch:"))
async def cb_view_teacher(call: CallbackQuery, repo: SchoolRepository) -> None:
    idx = int(call.data.split(":")[1])
    teachers = await repo.get_teachers()
    if idx < 0 or idx >= len(teachers):
        await call.answer("Учитель не найден", show_alert=True)
        return
    teacher = teachers[idx]
    lessons = await repo.get_master_schedule(teacher_name=teacher.name)
    if not lessons:
        await call.answer("У учителя нет уроков в текущем расписании", show_alert=True)
        return
    w_html, w_cap, _ = build_teacher_schedule_widget(
        teacher.name,
        lessons,
        initial_day=min(4, date.today().weekday()),
        home_room=teacher.home_room,
    )
    await send_widget_or_fallback(
        call.bot,
        call.message.chat.id,
        html=w_html,
        caption=w_cap,
        fallback_text=format_teacher_week(teacher.name, lessons),
    )
    await call.answer()


@router.callback_query(F.data.startswith("br:rooms:"))
async def cb_browse_rooms(call: CallbackQuery, repo: SchoolRepository) -> None:
    page = int(call.data.split(":")[-1])
    rooms = await repo.get_rooms()
    if not rooms:
        await call.answer("Список кабинетов пуст", show_alert=True)
        return
    items = [(f"каб. {r.number}", f"v_rm:{idx}") for idx, r in enumerate(rooms)]
    kb = build_paginated_keyboard(items, prefix="br_r", page=page, per_page=16, columns=4, back_callback="br:menu")
    await call.message.edit_text("Выберите кабинет:", reply_markup=kb)
    await call.answer()


@router.callback_query(F.data.startswith("br_r:page:"))
async def cb_browse_rooms_pg(call: CallbackQuery, repo: SchoolRepository) -> None:
    page = int(call.data.split(":")[-1])
    rooms = await repo.get_rooms()
    items = [(f"каб. {r.number}", f"v_rm:{idx}") for idx, r in enumerate(rooms)]
    await call.message.edit_reply_markup(
        reply_markup=build_paginated_keyboard(items, prefix="br_r", page=page, per_page=16, columns=4, back_callback="br:menu")
    )
    await call.answer()


@router.callback_query(F.data.startswith("v_rm:"))
async def cb_view_room(call: CallbackQuery, repo: SchoolRepository) -> None:
    idx = int(call.data.split(":")[1])
    rooms = await repo.get_rooms()
    if idx < 0 or idx >= len(rooms):
        await call.answer("Кабинет не найден", show_alert=True)
        return
    room = rooms[idx]
    next_date = get_next_school_dates(1)[0]
    lessons, bells, _ = await get_effective_day_schedule(repo, next_date)
    wd = date_to_weekday(next_date)
    await _send_long(call.message, format_room_day(room.number, wd, lessons, bells))
    await call.answer()


@router.callback_query(F.data == "br:menu")
async def cb_back_browse(call: CallbackQuery) -> None:
    kb = InlineKeyboardBuilder()
    kb.button(text="🏫 Общее расписание всей школы", callback_data="sch:menu")
    kb.button(text="🎒 По классу", callback_data="br:classes:0")
    kb.button(text="👩‍🏫 По учителю", callback_data="br:teachers:0")
    kb.button(text="🔎 Поиск учителя по имени", callback_data="br:search_teacher")
    kb.button(text="🚪 По кабинету", callback_data="br:rooms:0")
    kb.adjust(1)
    await call.message.edit_text("Что вы хотите посмотреть?", reply_markup=kb.as_markup())
    await call.answer()


def _build_school_hub_markup(grades: list[int], default_day: int, webapp_url: str | None) -> InlineKeyboardBuilder:
    kb = InlineKeyboardBuilder()
    if webapp_url:
        school_url = f"{webapp_url.rstrip('/')}/?mode=school"
        kb.row(InlineKeyboardButton(text="📱 Открыть общую таблицу (Mini App)", web_app=WebAppInfo(url=school_url)))
    kb.row(InlineKeyboardButton(text="📊 Скачать Excel всей школы (.xlsx)", callback_data="sch:xlsx"))
    grade_btns = [
        InlineKeyboardButton(text=f"{g} кл", callback_data=f"sch:grade:{g}:{default_day}")
        for g in grades
    ]
    if grade_btns:
        for i in range(0, len(grade_btns), 4):
            kb.row(*grade_btns[i : i + 4])
    return kb


@router.message(F.text == "🏫 Вся школа")
@router.message(Command("school"))
async def msg_school_schedule(message: Message, repo: SchoolRepository, webapp_url: str | None = None) -> None:
    classes = await repo.get_classes()
    lessons = await repo.get_master_schedule()
    if not classes or not lessons:
        await message.answer(
            "Общее расписание еще не составлено. Завуч может запустить генерацию в разделе «🚀 Сгенерировать сетку»."
        )
        return
    grades = sorted({c.grade for c in classes})
    default_day = min(4, date.today().weekday())
    kb = _build_school_hub_markup(grades, default_day, webapp_url)
    await message.answer(
        "🏫 <b>Общее расписание всей школы</b>\n\n"
        "<blockquote>"
        "• Интерактивная матрица всех классов в Mini App\n"
        "• Красивая таблица Excel (листы <code>1 смена</code>, <code>2 смена</code> и <code>По параллелям</code>)\n"
        "• Быстрый просмотр любой параллели прямо в чате"
        "</blockquote>\n\n"
        "Выберите формат или параллель:",
        reply_markup=kb.as_markup(),
    )


@router.callback_query(F.data == "sch:menu")
async def cb_school_hub(call: CallbackQuery, repo: SchoolRepository, webapp_url: str | None = None) -> None:
    classes = await repo.get_classes()
    lessons = await repo.get_master_schedule()
    if not classes or not lessons:
        await call.answer("Расписание еще не составлено", show_alert=True)
        return
    grades = sorted({c.grade for c in classes})
    default_day = min(4, date.today().weekday())
    kb = _build_school_hub_markup(grades, default_day, webapp_url)
    kb.row(InlineKeyboardButton(text="🔙 Назад", callback_data="br:menu"))
    await call.message.edit_text(
        "🏫 <b>Общее расписание всей школы</b>\n\nВыберите таблицу, параллель или скачайте Excel:",
        reply_markup=kb.as_markup(),
    )
    await call.answer()


@router.callback_query(F.data == "sch:xlsx")
async def cb_school_xlsx(call: CallbackQuery, repo: SchoolRepository) -> None:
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
        BufferedInputFile(xlsx_bytes, filename="raspisanie_vsey_shkoly.xlsx"),
        caption="📊 Общее расписание всей школы (1 смена, 2 смена, по параллелям, учителя, кабинеты, столовая, звонки).",
    )
    await call.answer("Файл сформирован")


@router.callback_query(F.data.startswith("sch:grade:"))
async def cb_school_parallel_day(call: CallbackQuery, repo: SchoolRepository) -> None:
    parts = call.data.split(":")
    grade = int(parts[2])
    day = int(parts[3])
    classes = await repo.get_classes()
    lessons = await repo.get_master_schedule()
    if not lessons:
        await call.answer("Расписание еще не составлено", show_alert=True)
        return
    from src.domain.bells import get_day_bells

    text = format_parallel_day(grade, day, lessons, get_day_bells(day), classes)
    kb = InlineKeyboardBuilder()
    for d_idx, d_short in enumerate(DAY_SHORT_RU):
        lbl = f"• {d_short} •" if d_idx == day else d_short
        kb.button(text=lbl, callback_data=f"sch:grade:{grade}:{d_idx}")
    kb.adjust(5)
    kb.row(
        InlineKeyboardButton(text="📊 Excel", callback_data="sch:xlsx"),
        InlineKeyboardButton(text="🔙 Все параллели", callback_data="sch:menu"),
    )
    chunks = split_telegram_text(text)
    if len(chunks) == 1:
        await call.message.edit_text(chunks[0], reply_markup=kb.as_markup())
    else:
        for ch in chunks[:-1]:
            await call.message.answer(ch)
        await call.message.answer(chunks[-1], reply_markup=kb.as_markup())
    await call.answer()


@router.callback_query(F.data == "br:search_teacher")
async def cb_search_teacher_prompt(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(SearchStates.waiting_teacher_query)
    await call.message.answer(
        "🔎 Введите фамилию, имя или предмет учителя (например: <code>Иванов</code> или <code>Физика</code>).\n"
        "Для отмены отправьте /cancel."
    )
    await call.answer()


@router.message(SearchStates.waiting_teacher_query, F.text == "/cancel")
async def msg_search_teacher_cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Поиск отменён.")


@router.message(SearchStates.waiting_teacher_query, F.text)
async def msg_search_teacher_query(message: Message, state: FSMContext, repo: SchoolRepository) -> None:
    query = (message.text or "").strip().lower()
    if not query:
        await message.answer("Введите часть фамилии или имени учителя:")
        return

    teachers = await repo.get_teachers()
    matches = [
        (idx, t)
        for idx, t in enumerate(teachers)
        if query in t.name.lower() or any(query in s.lower() for s in t.subjects)
    ]
    if not matches:
        await message.answer("Учителя с таким именем не найдены. Попробуйте другой запрос или /cancel.")
        return

    await state.clear()
    if len(matches) == 1:
        _, teacher = matches[0]
        lessons = await repo.get_master_schedule(teacher_name=teacher.name)
        if not lessons:
            await message.answer(f"У учителя <b>{teacher.name}</b> пока нет уроков в сетке.")
            return
        await _send_long(message, format_teacher_week(teacher.name, lessons))
        return

    kb = InlineKeyboardBuilder()
    for idx, t in matches[:16]:
        kb.button(text=f"👩‍🏫 {t.name}", callback_data=f"v_tch:{idx}")
    kb.adjust(2)
    await message.answer(f"Найдено учителей: <b>{len(matches)}</b>. Выберите:", reply_markup=kb.as_markup())


@router.message(F.text == "⚙️ Мой метод. день (предпочтения)")
async def msg_teacher_prefs(message: Message, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.teacher_name:
        await message.answer("Привяжите свой профиль учителя через «👤 Сменить роль».")
        return
    t = await repo.get_teacher(bot_user.teacher_name)
    cur_off = DAY_NAMES_RU[t.preferred_day_off] if (t and t.preferred_day_off is not None) else "не задан"
    await message.answer(
        f"👩‍🏫 <b>{bot_user.teacher_name}</b>\n"
        f"Текущий желаемый методический день (выходной): <b>{cur_off}</b>\n\n"
        f"Выберите желаемый свободный день (учитывается при следующей генерации расписания):",
        reply_markup=build_day_selector("t_pref_off", include_clear=True),
    )


@router.callback_query(F.data.startswith("t_pref_off:"))
async def cb_teacher_pref_off(call: CallbackQuery, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.teacher_name:
        await call.answer("Профиль учителя не выбран", show_alert=True)
        return
    val = call.data.split(":")[1]
    day_off = None if val == "none" else int(val)
    await repo.update_teacher_preferences(bot_user.teacher_name, preferred_day_off=day_off)
    lbl = DAY_NAMES_RU[day_off] if day_off is not None else "сброшен"
    await call.message.edit_text(f"✅ Пожелание сохранено: желаемый выходной — <b>{lbl}</b>.")
    await call.answer()
