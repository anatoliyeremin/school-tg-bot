from __future__ import annotations

import html

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder

from src.bot.states import ShortenedDayStates
from src.bot.widget_sender import send_widget_or_fallback
from src.db.repository import SchoolRepository
from src.domain.constants import DAY_NAMES_RU, DAY_SHORT_RU, get_shift_for_grade, parse_grade_from_class_name
from src.domain.models import BotUser, ShortenedDayConfig
from src.services.excel_io import export_day_schedule_workbook
from src.services.schedule_view import (
    date_to_weekday,
    format_bells_text,
    format_substitutions_text,
    get_effective_day_schedule,
    get_next_school_dates,
    parse_date_str,
    split_telegram_text,
)
from src.services.substitutions import (
    auto_resolve_absences,
    build_cancel_override,
    build_replace_override,
    compact_class_day,
    find_affected_lessons,
    rank_substitute_candidates,
)
from src.services.widgets import build_substitutions_widget
from src.solver.day_planner import build_day_schedule

router = Router(name="admin_ops")


def _date_picker_kb(prefix: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for d_str in get_next_school_dates(5):
        wd = parse_date_str(d_str).weekday()
        day_lbl = DAY_SHORT_RU[wd] if wd < 5 else ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"][wd]
        kb.button(text=f"{d_str} ({day_lbl})", callback_data=f"{prefix}:{d_str}")
    kb.adjust(1)
    return kb.as_markup()


async def _sorted_classes(repo: SchoolRepository):
    return sorted(await repo.get_classes(), key=lambda c: (c.grade, c.name))


async def _build_ops_panel(
    repo: SchoolRepository,
    date_str: str,
    *,
    webapp_url: str | None = None,
) -> tuple[str, InlineKeyboardMarkup]:
    absent = await repo.get_absent_teachers(date_str)
    absent_set = set(absent)
    lessons, _, shortened = await get_effective_day_schedule(repo, date_str)
    overrides = await repo.get_daily_overrides(date_str)
    affected = find_affected_lessons(lessons, absent_set) if absent_set else []

    try:
        wd = date_to_weekday(date_str)
        real_wd = parse_date_str(date_str).weekday()
        weekday_lbl = (
            DAY_NAMES_RU[real_wd]
            if real_wd <= 4
            else f"{['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'][real_wd]} → {DAY_NAMES_RU[wd]}"
        )
    except ValueError:
        weekday_lbl = ""

    header = (
        f"📅 <b>Расписание на день <code>{html.escape(date_str)}</code> ({html.escape(weekday_lbl)})</b>"
        if weekday_lbl
        else f"📅 <b>Расписание на день <code>{html.escape(date_str)}</code></b>"
    )
    card: list[str] = []
    if shortened:
        card.append(
            f"⏱ <b>Сокращённый день:</b> {shortened.lesson_minutes} мин, до {shortened.max_lessons} ур."
        )
    else:
        card.append("⏱ <b>Сокращённый день:</b> нет (обычные звонки)")
    absent_txt = ", ".join(html.escape(a) for a in absent) if absent else "никто не выбран"
    card.append(f"🤒 <b>Отсутствуют:</b> {absent_txt}")
    card.append(f"📌 <b>Нерешённых уроков:</b> {len(affected)}")
    card.append(f"📝 <b>Записано правок:</b> {len(overrides)}")

    kb = InlineKeyboardBuilder()
    if webapp_url:
        day_url = f"{webapp_url.rstrip('/')}/?tab=subs&date={date_str}"
        kb.row(InlineKeyboardButton(text="📱 Открыть день в Mini App", web_app=WebAppInfo(url=day_url)))
    kb.row(InlineKeyboardButton(text="🤒 Отметить заболевших", callback_data=f"ops_tmenu:{date_str}:0"))
    kb.row(InlineKeyboardButton(text="✨ Сделать расписание на день", callback_data=f"ops_build:{date_str}"))
    if affected:
        kb.row(InlineKeyboardButton(text="⚡ Авто-подбор замен и сдвиг окон", callback_data=f"ops_auto:{date_str}"))
        # Individual lesson buttons (top 8 to avoid hitting message limits)
        classes = await _sorted_classes(repo)
        cls_idx_map = {c.name: idx for idx, c in enumerate(classes)}
        for les in affected[:8]:
            c_idx = cls_idx_map.get(les.class_name, 0)
            shift = get_shift_for_grade(parse_grade_from_class_name(les.class_name))
            loc = les.global_slot if shift == 1 else (les.global_slot - 7)
            kb.row(
                InlineKeyboardButton(
                    text=f"✏️ {les.class_name} {loc} ур. ({les.subject})",
                    callback_data=f"ops_les:{date_str}:{c_idx}:{les.global_slot}",
                )
            )
    kb.row(InlineKeyboardButton(text="📥 Расписание на день (.xlsx)", callback_data=f"ops_xlsx:{date_str}"))
    kb.row(InlineKeyboardButton(text="↩️ Отменить правки по одной", callback_data=f"ops_ovr:{date_str}:0"))
    kb.row(InlineKeyboardButton(text="⏱ Сокращённый день", callback_data=f"ops_short:{date_str}"))
    if shortened:
        kb.row(InlineKeyboardButton(text="⏱ Отменить сокращённый день", callback_data=f"ops_unshort:{date_str}"))
    kb.row(
        InlineKeyboardButton(text="📋 Просмотр замен", callback_data=f"ops_view:{date_str}"),
        InlineKeyboardButton(text="⬆️ Убрать окна", callback_data=f"ops_cmp:{date_str}"),
    )
    kb.row(InlineKeyboardButton(text="📅 Другая дата", callback_data="ops_dates"))
    kb.row(
        InlineKeyboardButton(text="📢 Разослать", callback_data=f"ops_pub:{date_str}"),
        InlineKeyboardButton(text="🗑 Сбросить всё за день", callback_data=f"ops_rst:{date_str}"),
    )
    return f"{header}\n\n<blockquote>" + "\n".join(card) + "</blockquote>", kb.as_markup()


async def _build_overrides_menu(
    repo: SchoolRepository,
    date_str: str,
    page: int = 0,
) -> tuple[str, InlineKeyboardMarkup]:
    overrides = await repo.get_daily_overrides(date_str)
    kb = InlineKeyboardBuilder()
    if not overrides:
        kb.row(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"ops_d:{date_str}"))
        return (
            f"↩️ <b>Правки на <code>{html.escape(date_str)}</code></b>\n\n"
            "<blockquote>Записанных правок на этот день нет.</blockquote>",
            kb.as_markup(),
        )

    per_page = 8
    total_pages = max(1, (len(overrides) + per_page - 1) // per_page)
    page = max(0, min(page, total_pages - 1))
    chunk = overrides[page * per_page : (page + 1) * per_page]

    classes = await _sorted_classes(repo)
    cls_idx_map = {c.name: idx for idx, c in enumerate(classes)}
    action_labels = {
        "replace": "замена",
        "cancel": "отмена",
        "move_in": "перенос сюда",
        "move_out": "перенос отсюда",
    }

    info_lines: list[str] = []
    for ov in chunk:
        try:
            shift = get_shift_for_grade(parse_grade_from_class_name(ov.class_name))
            loc = ov.global_slot if shift == 1 else (ov.global_slot - 7)
        except ValueError:
            loc = ov.global_slot

        c_ref = str(cls_idx_map[ov.class_name]) if ov.class_name in cls_idx_map else ov.class_name
        kb.row(
            InlineKeyboardButton(
                text=f"↩️ {ov.class_name} {loc} ур. ({ov.action})",
                callback_data=f"ops_delov:{date_str}:{c_ref}:{ov.global_slot}",
            )
        )
        subj = html.escape(ov.subject or "урок")
        act_ru = html.escape(action_labels.get(ov.action, ov.action))
        reason = f" — <i>{html.escape(ov.reason)}</i>" if ov.reason else ""
        info_lines.append(f"• <code>{html.escape(ov.class_name)}</code> · <b>{loc} ур.</b> ({act_ru}: {subj}){reason}")

    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"ops_ovr:{date_str}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="➡️", callback_data=f"ops_ovr:{date_str}:{page + 1}"))
        kb.row(*nav)

    kb.row(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"ops_d:{date_str}"))
    text = (
        f"↩️ <b>Отмена правок на <code>{html.escape(date_str)}</code></b> (всего: <b>{len(overrides)}</b>)\n\n"
        "<blockquote>" + "\n".join(info_lines) + "</blockquote>\n\n"
        "Нажмите на правку, чтобы удалить её:"
    )
    return text, kb.as_markup()


async def _build_shortened_menu(repo: SchoolRepository, date_str: str) -> tuple[str, InlineKeyboardMarkup]:
    cur = await repo.get_shortened_day(date_str)
    status = (
        f"Активен: <b>{cur.lesson_minutes} мин, макс. {cur.max_lessons} ур.</b>"
        if cur
        else "Обычный учебный день"
    )
    kb = InlineKeyboardBuilder()
    kb.button(text="⚡ 30 мин, не более 4 уроков", callback_data=f"sh_30:{date_str}")
    kb.button(text="✏️ Свои параметры (мин / уроков)", callback_data=f"sh_cust:{date_str}")
    kb.button(text="🔄 Вернуть обычные звонки", callback_data=f"sh_clr:{date_str}")
    kb.button(text="⬅️ Назад", callback_data=f"ops_d:{date_str}")
    kb.adjust(1)
    text = (
        f"⏱ <b>Сокращённый день (<code>{html.escape(date_str)}</code>)</b>\n\n"
        f"<blockquote>Текущий режим: {status}</blockquote>"
    )
    return text, kb.as_markup()


@router.message(Command("day"))
async def cmd_day(
    message: Message,
    bot_user: BotUser,
    repo: SchoolRepository,
    webapp_url: str | None = None,
) -> None:
    if not bot_user.is_admin:
        await message.answer("⛔ Команда /day доступна администратору / завучу.")
        return
    if not await repo.get_master_schedule():
        await message.answer("❌ Основное расписание пустое. Сначала сгенерируйте сетку.")
        return
    parts = (message.text or "").split(maxsplit=1)
    raw_date = parts[1].strip() if len(parts) > 1 else get_next_school_dates(1)[0]
    try:
        date_to_weekday(raw_date)
        date_str = parse_date_str(raw_date).isoformat()
    except ValueError as exc:
        await message.answer(f"❌ {html.escape(str(exc))}\nИспользуйте формат <code>/day YYYY-MM-DD</code>.")
        return
    txt, kb = await _build_ops_panel(repo, date_str, webapp_url=webapp_url)
    await message.answer(txt, reply_markup=kb)


@router.message(F.text.in_({"📅 Расписание на день", "🩺 Оперативные замены"}))
async def msg_ops_start(message: Message, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await message.answer("⛔ Доступно только администратору / завучу.")
        return
    if not await repo.get_master_schedule():
        await message.answer("❌ Основное расписание пустое. Сначала сгенерируйте сетку.")
        return
    await message.answer("Выберите дату для расписания на день:", reply_markup=_date_picker_kb("ops_d"))


@router.callback_query(F.data == "ops_dates")
async def cb_ops_dates(call: CallbackQuery, bot_user: BotUser) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    await call.message.edit_text("Выберите дату для расписания на день:", reply_markup=_date_picker_kb("ops_d"))
    await call.answer()


@router.callback_query(F.data.startswith("ops_d:"))
async def cb_ops_date(
    call: CallbackQuery,
    bot_user: BotUser,
    repo: SchoolRepository,
    webapp_url: str | None = None,
) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    date_str = call.data.split(":", 1)[1]
    txt, kb = await _build_ops_panel(repo, date_str, webapp_url=webapp_url)
    await call.message.edit_text(txt, reply_markup=kb)
    await call.answer()


async def _render_teacher_menu(
    call: CallbackQuery,
    repo: SchoolRepository,
    date_str: str,
    page: int,
) -> None:
    teachers = await repo.get_teachers()
    absent = set(await repo.get_absent_teachers(date_str))

    per_page = 12
    total_pages = max(1, (len(teachers) + per_page - 1) // per_page)
    page = max(0, min(page, total_pages - 1))
    chunk = teachers[page * per_page : (page + 1) * per_page]

    kb = InlineKeyboardBuilder()
    for offset, t in enumerate(chunk):
        idx = page * per_page + offset
        mark = "🤒 " if t.name in absent else ""
        kb.button(text=f"{mark}{t.name}", callback_data=f"ops_tog:{date_str}:{idx}:{page}")
    kb.adjust(2)

    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"ops_tmenu:{date_str}:{page - 1}"))
    nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
    if page < total_pages - 1:
        nav.append(InlineKeyboardButton(text="➡️", callback_data=f"ops_tmenu:{date_str}:{page + 1}"))
    kb.row(*nav)
    kb.row(InlineKeyboardButton(text="✅ Готово — к заменам", callback_data=f"ops_d:{date_str}"))

    await call.message.edit_text(
        f"Отметьте отсутствующих (заболевших) учителей на <b>{html.escape(date_str)}</b>:",
        reply_markup=kb.as_markup(),
    )
    await call.answer()


@router.callback_query(F.data.startswith("ops_tmenu:"))
async def cb_ops_teacher_menu(call: CallbackQuery, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    _, date_str, page_s = call.data.split(":")
    page = int(page_s) if page_s.lstrip("-").isdigit() else 0
    await _render_teacher_menu(call, repo, date_str, page)


@router.callback_query(F.data.startswith("ops_tog:"))
async def cb_ops_toggle_teacher(call: CallbackQuery, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    _, date_str, idx_s, page_s = call.data.split(":")
    idx = int(idx_s)
    page = int(page_s) if page_s.lstrip("-").isdigit() else 0
    teachers = await repo.get_teachers()
    if idx < 0 or idx >= len(teachers):
        await call.answer("Учитель не найден", show_alert=True)
        return
    t_name = teachers[idx].name
    absent = set(await repo.get_absent_teachers(date_str))
    if t_name in absent:
        await repo.remove_teacher_absence(date_str, t_name)
    else:
        await repo.add_teacher_absence(date_str, t_name)
    await _render_teacher_menu(call, repo, date_str, page)


@router.callback_query(F.data.startswith("ops_les:"))
async def cb_ops_lesson_detail(
    call: CallbackQuery,
    bot_user: BotUser,
    repo: SchoolRepository,
    webapp_url: str | None = None,
) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    _, date_str, c_idx_s, slot_s = call.data.split(":")
    c_idx, slot = int(c_idx_s), int(slot_s)
    classes = await _sorted_classes(repo)
    if not (0 <= c_idx < len(classes)):
        await call.answer("Класс не найден", show_alert=True)
        return
    cls = classes[c_idx]
    lessons, _, _ = await get_effective_day_schedule(repo, date_str)
    les = next((l for l in lessons if l.class_name == cls.name and l.global_slot == slot), None)
    if not les:
        await call.answer("Урок уже изменен или отменен", show_alert=True)
        txt, kb = await _build_ops_panel(repo, date_str, webapp_url=webapp_url)
        await call.message.edit_text(txt, reply_markup=kb)
        return

    absent = set(await repo.get_absent_teachers(date_str))
    teachers = await repo.get_teachers()
    rooms = await repo.get_rooms()
    for_grp = 2 if (les.is_split and les.teacher_2 in absent and les.teacher_1 not in absent) else 1
    cands = rank_substitute_candidates(les, lessons, teachers, rooms, absent, for_group=for_grp)[:6]

    kb = InlineKeyboardBuilder()
    for cand_idx, cand in enumerate(cands):
        kb.button(
            text=f"🔄 {cand.teacher_name} (каб. {cand.room_number}) — {cand.reason}",
            callback_data=f"ops_pick:{date_str}:{c_idx}:{slot}:{for_grp}:{cand_idx}",
        )
    kb.button(text="❌ Отменить урок", callback_data=f"ops_can:{date_str}:{c_idx}:{slot}")
    kb.button(text="🔙 Назад к списку", callback_data=f"ops_d:{date_str}")
    kb.adjust(1)

    teachers_txt = html.escape(les.teacher_1) + (f" / {html.escape(les.teacher_2)}" if les.teacher_2 else "")
    await call.message.edit_text(
        f"✏️ <b>Замена урока</b>\n\n"
        f"<blockquote>"
        f"• Класс: <code>{html.escape(les.class_name)}</code> · слот <b>{slot}</b>\n"
        f"• Предмет: <b>{html.escape(les.subject)}</b>\n"
        f"• Текущие учителя: <i>{teachers_txt}</i>"
        f"</blockquote>\n\n"
        f"Выберите замену или отмену:",
        reply_markup=kb.as_markup(),
    )
    await call.answer()


@router.callback_query(F.data.startswith("ops_pick:"))
async def cb_ops_pick_sub(
    call: CallbackQuery,
    bot_user: BotUser,
    repo: SchoolRepository,
    webapp_url: str | None = None,
) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    _, date_str, c_idx_s, slot_s, grp_s, cand_idx_s = call.data.split(":")
    c_idx, slot, for_grp, cand_idx = int(c_idx_s), int(slot_s), int(grp_s), int(cand_idx_s)
    classes = await _sorted_classes(repo)
    if not (0 <= c_idx < len(classes)):
        await call.answer("Класс не найден", show_alert=True)
        return
    cls = classes[c_idx]
    lessons, _, _ = await get_effective_day_schedule(repo, date_str)
    les = next((l for l in lessons if l.class_name == cls.name and l.global_slot == slot), None)
    if not les:
        await call.answer("Урок не найден", show_alert=True)
        return

    absent = set(await repo.get_absent_teachers(date_str))
    teachers = await repo.get_teachers()
    rooms = await repo.get_rooms()
    cands = rank_substitute_candidates(les, lessons, teachers, rooms, absent, for_group=for_grp)[:6]
    if not (0 <= cand_idx < len(cands)):
        await call.answer("Кандидат устарел", show_alert=True)
        return
    cand = cands[cand_idx]

    if for_grp == 1:
        ov = build_replace_override(
            date_str, les, sub_teacher_1=cand.teacher_name, sub_room_1=cand.room_number,
            sub_teacher_2=les.teacher_2, sub_room_2=les.room_2, reason="Ручная замена",
        )
    else:
        ov = build_replace_override(
            date_str, les, sub_teacher_1=les.teacher_1, sub_room_1=les.room_1,
            sub_teacher_2=cand.teacher_name, sub_room_2=cand.room_number, reason="Ручная замена (2 гр.)",
        )
    await repo.save_daily_override(ov)
    await call.answer(f"Назначена замена: {cand.teacher_name}"[:195])
    txt, kb = await _build_ops_panel(repo, date_str, webapp_url=webapp_url)
    await call.message.edit_text(txt, reply_markup=kb)


@router.callback_query(F.data.startswith("ops_can:"))
async def cb_ops_cancel_lesson(
    call: CallbackQuery,
    bot_user: BotUser,
    repo: SchoolRepository,
    webapp_url: str | None = None,
) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    _, date_str, c_idx_s, slot_s = call.data.split(":")
    c_idx, slot = int(c_idx_s), int(slot_s)
    classes = await _sorted_classes(repo)
    if not (0 <= c_idx < len(classes)):
        await call.answer("Класс не найден", show_alert=True)
        return
    cls = classes[c_idx]
    lessons, _, _ = await get_effective_day_schedule(repo, date_str)
    les = next((l for l in lessons if l.class_name == cls.name and l.global_slot == slot), None)
    if les:
        await repo.save_daily_override(build_cancel_override(date_str, les))
        await call.answer("Урок отменен")
    else:
        await call.answer("Урок уже изменен или отменен", show_alert=True)
    txt, kb = await _build_ops_panel(repo, date_str, webapp_url=webapp_url)
    await call.message.edit_text(txt, reply_markup=kb)


@router.callback_query(F.data.startswith("ops_build:"))
async def cb_ops_build_day(
    call: CallbackQuery,
    bot_user: BotUser,
    repo: SchoolRepository,
    webapp_url: str | None = None,
) -> None:
    if not bot_user.is_admin:
        await call.answer("⛔ Доступно только администратору", show_alert=True)
        return
    date_str = call.data.split(":", 1)[1]
    try:
        wd = date_to_weekday(date_str)
    except ValueError as exc:
        await call.answer(str(exc)[:195], show_alert=True)
        return
    master_day = await repo.get_master_schedule(day=wd)
    if not master_day:
        await call.answer("Основное расписание на этот день пустое", show_alert=True)
        return
    absent = set(await repo.get_absent_teachers(date_str))
    classes = await repo.get_classes()
    rooms = await repo.get_rooms()
    teachers = await repo.get_teachers()

    plan = build_day_schedule(date_str, master_day, absent, classes, rooms, teachers)
    if not plan.success:
        err_msg = ("; ".join(plan.errors) or "Не удалось собрать расписание дня")[:195]
        await call.answer(err_msg, show_alert=True)
        return

    await repo.clear_daily_overrides_only(date_str)
    if plan.overrides:
        await repo.save_daily_overrides_batch(plan.overrides)

    st = plan.stats
    await call.answer(f"Готово: замен {st.get('replaced', 0)}, переносов {st.get('moved', 0)}")
    txt, kb = await _build_ops_panel(repo, date_str, webapp_url=webapp_url)
    summary_head = (
        f"Замен: <b>{st.get('replaced', 0)}</b> · Переносов: <b>{st.get('moved', 0)}</b> · "
        f"Снятий: <b>{int(st.get('cancelled', 0)) + int(st.get('partial_cancelled', 0))}</b>"
    )
    notes_html = "\n".join(html.escape(n) for n in plan.notes[:12]) if plan.notes else "Изменений не потребовалось."
    await call.message.edit_text(f"{txt}\n\n<b>Собрано расписание дня:</b>\n{summary_head}\n{notes_html}", reply_markup=kb)


@router.callback_query(F.data.startswith("ops_auto:"))
async def cb_ops_auto_resolve(
    call: CallbackQuery,
    bot_user: BotUser,
    repo: SchoolRepository,
    webapp_url: str | None = None,
) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    date_str = call.data.split(":", 1)[1]
    absent = set(await repo.get_absent_teachers(date_str))
    if not absent:
        await call.answer("Сначала выберите отсутствующих учителей", show_alert=True)
        return
    lessons, _, _ = await get_effective_day_schedule(repo, date_str)
    teachers = await repo.get_teachers()
    rooms = await repo.get_rooms()
    ovs, logs = auto_resolve_absences(date_str, absent, lessons, teachers, rooms)
    if ovs:
        await repo.save_daily_overrides_batch(ovs)
    await call.answer(f"Применено изменений: {len(ovs)}")
    txt, kb = await _build_ops_panel(repo, date_str, webapp_url=webapp_url)
    summary = "\n".join(html.escape(line) for line in logs[:12]) if logs else "Изменений не потребовалось."
    await call.message.edit_text(f"{txt}\n\n<b>Итог авто-подбора:</b>\n{summary}", reply_markup=kb)


@router.callback_query(F.data.startswith("ops_cmp:"))
async def cb_ops_compact_all(
    call: CallbackQuery,
    bot_user: BotUser,
    repo: SchoolRepository,
    webapp_url: str | None = None,
) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    date_str = call.data.split(":", 1)[1]
    lessons, _, _ = await get_effective_day_schedule(repo, date_str)
    rooms = await repo.get_rooms()
    classes = sorted({l.class_name for l in lessons})

    all_ovs = []
    all_notes = []
    sim = [l.model_copy(deep=True) for l in lessons]
    for cls_name in classes:
        ovs, notes = compact_class_day(date_str, cls_name, sim, rooms)
        if ovs:
            all_ovs.extend(ovs)
            all_notes.extend(notes)
            # Reflect moves in sim
            for ov in ovs:
                if ov.action == "move_out":
                    sim = [x for x in sim if not (x.class_name == ov.class_name and x.global_slot == ov.global_slot)]
                elif ov.action == "move_in":
                    l_copy = sim[0].model_copy(deep=True)
                    l_copy.day = ov.day
                    l_copy.global_slot = ov.global_slot
                    l_copy.class_name = ov.class_name
                    l_copy.subject = ov.subject or ""
                    l_copy.subject_2 = ov.subject_2
                    l_copy.is_split = ov.is_split
                    l_copy.teacher_1 = ov.new_teacher_1 or ""
                    l_copy.room_1 = ov.new_room_1 or ""
                    l_copy.teacher_2 = ov.new_teacher_2
                    l_copy.room_2 = ov.new_room_2
                    sim.append(l_copy)

    if all_ovs:
        await repo.save_daily_overrides_batch(all_ovs)
    await call.answer(f"Перенесено уроков: {len(all_notes)}")
    txt, kb = await _build_ops_panel(repo, date_str, webapp_url=webapp_url)
    note_txt = "\n".join(html.escape(n) for n in all_notes[:10]) if all_notes else "Окон у классов не обнаружено."
    await call.message.edit_text(f"{txt}\n\n<b>Сдвиг / уплотнение:</b>\n{note_txt}", reply_markup=kb)


@router.callback_query(F.data.startswith("ops_view:"))
async def cb_ops_view_sheet(call: CallbackQuery, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    date_str = call.data.split(":", 1)[1]
    overrides = await repo.get_daily_overrides(date_str)
    absent = await repo.get_absent_teachers(date_str)
    shortened = await repo.get_shortened_day(date_str)
    w_html, w_cap, _ = build_substitutions_widget(date_str, overrides, absent, shortened=shortened)
    await send_widget_or_fallback(
        call.bot,
        call.message.chat.id,
        html=w_html,
        caption=w_cap,
        fallback_text=format_substitutions_text(date_str, overrides, absent),
    )
    await call.answer()


@router.callback_query(F.data.startswith("ops_xlsx:"))
async def cb_ops_export_xlsx(call: CallbackQuery, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    date_str = call.data.split(":", 1)[1]
    try:
        lessons, bells, shortened = await get_effective_day_schedule(repo, date_str)
    except ValueError as exc:
        await call.answer(str(exc)[:195], show_alert=True)
        return
    classes = await repo.get_classes()
    overrides = await repo.get_daily_overrides(date_str)
    absent = await repo.get_absent_teachers(date_str)
    xlsx_bytes = export_day_schedule_workbook(
        date_str, lessons, bells, classes, overrides, absent, shortened
    )
    await call.message.answer_document(
        BufferedInputFile(xlsx_bytes, filename=f"raspisanie_na_{date_str}.xlsx"),
        caption=f"📥 Расписание на день {date_str} (1 смена, 2 смена, изменения)",
    )
    await call.answer()


@router.callback_query(F.data.startswith("ops_ovr:"))
async def cb_ops_overrides_list(call: CallbackQuery, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    _, date_str, page_s = call.data.split(":", 2)
    page = int(page_s) if page_s.isdigit() else 0
    txt, kb = await _build_overrides_menu(repo, date_str, page)
    await call.message.edit_text(txt, reply_markup=kb)
    await call.answer()


@router.callback_query(F.data.startswith("ops_delov:"))
async def cb_ops_delete_override(
    call: CallbackQuery,
    bot_user: BotUser,
    repo: SchoolRepository,
    webapp_url: str | None = None,
) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    _, date_str, c_ref, slot_s = call.data.split(":", 3)
    global_slot = int(slot_s)
    classes = await _sorted_classes(repo)
    if c_ref.isdigit() and 0 <= int(c_ref) < len(classes):
        class_name = classes[int(c_ref)].name
    else:
        class_name = c_ref

    await repo.delete_daily_override(date_str, class_name, global_slot)
    await call.answer("Правка удалена")

    remaining = await repo.get_daily_overrides(date_str)
    if not remaining:
        txt, kb = await _build_ops_panel(repo, date_str, webapp_url=webapp_url)
        await call.message.edit_text(txt, reply_markup=kb)
        return
    txt, kb = await _build_overrides_menu(repo, date_str, page=0)
    await call.message.edit_text(txt, reply_markup=kb)


async def broadcast_day_substitutions(bot, repo: SchoolRepository, date_str: str) -> int:
    """Send daily substitution sheet to affected classes & teachers who enabled notifications."""
    overrides = await repo.get_daily_overrides(date_str)
    absent = await repo.get_absent_teachers(date_str)
    if not overrides:
        return 0

    affected_classes = {ov.class_name for ov in overrides}
    affected_teachers = set(absent)
    for ov in overrides:
        if ov.new_teacher_1:
            affected_teachers.add(ov.new_teacher_1)
        if ov.new_teacher_2:
            affected_teachers.add(ov.new_teacher_2)

    users = await repo.get_all_users()
    sent_count = 0
    sheet_text = format_substitutions_text(date_str, overrides, absent)

    for u in users:
        if not u.notifications_enabled:
            continue
        is_target = (u.class_name in affected_classes) or (u.teacher_name in affected_teachers)
        if not is_target:
            continue
        try:
            for chunk in split_telegram_text(f"📢 <b>Обновление расписания на <code>{html.escape(date_str)}</code>!</b>\n\n{sheet_text}"):
                await bot.send_message(u.user_id, chunk)
            sent_count += 1
        except Exception:
            pass
    return sent_count


@router.callback_query(F.data.startswith("ops_pub:"))
async def cb_ops_publish(call: CallbackQuery, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    date_str = call.data.split(":", 1)[1]
    overrides = await repo.get_daily_overrides(date_str)
    if not overrides:
        await call.answer("Нет изменений для рассылки", show_alert=True)
        return
    sent_count = await broadcast_day_substitutions(call.bot, repo, date_str)
    await call.answer(f"Разослано: {sent_count} польз."[:195], show_alert=True)


@router.callback_query(F.data.startswith("ops_rst:"))
async def cb_ops_reset(
    call: CallbackQuery,
    bot_user: BotUser,
    repo: SchoolRepository,
    webapp_url: str | None = None,
) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    date_str = call.data.split(":", 1)[1]
    await repo.clear_day_all(date_str)
    await call.answer("Всё за день сброшено")
    txt, kb = await _build_ops_panel(repo, date_str, webapp_url=webapp_url)
    await call.message.edit_text(txt, reply_markup=kb)


# ------------------------------------------------------------------
# Shortened Day Management (e.g. 30 min lessons, max 4 lessons)
# ------------------------------------------------------------------
@router.message(F.text == "⏱ Сокращенный день")
async def msg_shortened_start(message: Message, bot_user: BotUser) -> None:
    if not bot_user.is_admin:
        await message.answer("⛔ Доступно только администратору / завучу.")
        return
    await message.answer("Выберите дату для настройки сокращенного дня:", reply_markup=_date_picker_kb("sh_d"))


@router.callback_query(F.data.startswith("ops_short:"))
async def cb_ops_short(call: CallbackQuery, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    date_str = call.data.split(":", 1)[1]
    text, markup = await _build_shortened_menu(repo, date_str)
    await call.message.edit_text(text, reply_markup=markup)
    await call.answer()


@router.callback_query(F.data.startswith("ops_unshort:"))
async def cb_ops_unshort(
    call: CallbackQuery,
    bot_user: BotUser,
    repo: SchoolRepository,
    webapp_url: str | None = None,
) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    date_str = call.data.split(":", 1)[1]
    await repo.clear_shortened_day(date_str)
    await call.answer("Сокращённый день отменён")
    txt, kb = await _build_ops_panel(repo, date_str, webapp_url=webapp_url)
    await call.message.edit_text(txt, reply_markup=kb)


@router.callback_query(F.data.startswith("sh_d:"))
async def cb_shortened_date(call: CallbackQuery, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    date_str = call.data.split(":", 1)[1]
    text, markup = await _build_shortened_menu(repo, date_str)
    await call.message.edit_text(text, reply_markup=markup)
    await call.answer()


@router.callback_query(F.data.startswith("sh_30:"))
async def cb_shortened_preset(call: CallbackQuery, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    date_str = call.data.split(":", 1)[1]
    cfg = ShortenedDayConfig(date_str=date_str, lesson_minutes=30, max_lessons=4, break_minutes=10)
    await repo.set_shortened_day(cfg)
    wd = date_to_weekday(date_str)
    bells_txt = format_bells_text(wd, cfg)
    back_kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад к дню", callback_data=f"ops_d:{date_str}")]]
    )
    await call.message.edit_text(f"✅ Режим сокращенного дня установлен!\n\n{bells_txt}", reply_markup=back_kb)
    await call.answer("Сокращенный день включен")


@router.callback_query(F.data.startswith("sh_clr:"))
async def cb_shortened_clear(call: CallbackQuery, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    date_str = call.data.split(":", 1)[1]
    await repo.clear_shortened_day(date_str)
    back_kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад к дню", callback_data=f"ops_d:{date_str}")]]
    )
    await call.message.edit_text(
        f"✅ Для <b>{html.escape(date_str)}</b> восстановлено обычное расписание звонков и уроков.",
        reply_markup=back_kb,
    )
    await call.answer("Восстановлено")


@router.callback_query(F.data.startswith("sh_cust:"))
async def cb_shortened_custom_prompt(call: CallbackQuery, bot_user: BotUser, state: FSMContext) -> None:
    if not bot_user.is_admin:
        await call.answer("Нет прав", show_alert=True)
        return
    date_str = call.data.split(":", 1)[1]
    await state.set_state(ShortenedDayStates.waiting_custom_params)
    await state.update_data(date_str=date_str)
    await call.message.answer(
        f"Введите длительность урока и максимум уроков через пробел для <b>{html.escape(date_str)}</b> (например: <code>35 5</code>):"
    )
    await call.answer()


@router.message(ShortenedDayStates.waiting_custom_params)
async def msg_shortened_custom_save(
    message: Message,
    bot_user: BotUser,
    state: FSMContext,
    repo: SchoolRepository,
) -> None:
    if not bot_user.is_admin:
        await state.clear()
        return
    parts = (message.text or "").strip().split()
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        await message.answer("Формат: два числа через пробел, например <code>30 4</code>.")
        return
    mins, max_les = int(parts[0]), int(parts[1])
    if not (15 <= mins <= 45) or not (1 <= max_les <= 8):
        await message.answer("Допустимо: 15–45 минут, 1–8 уроков.")
        return
    data = await state.get_data()
    date_str = data["date_str"]
    cfg = ShortenedDayConfig(date_str=date_str, lesson_minutes=mins, max_lessons=max_les, break_minutes=10)
    await repo.set_shortened_day(cfg)
    await state.clear()
    wd = date_to_weekday(date_str)
    back_kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад к дню", callback_data=f"ops_d:{date_str}")]]
    )
    await message.answer(f"✅ Сохранено!\n\n{format_bells_text(wd, cfg)}", reply_markup=back_kb)
