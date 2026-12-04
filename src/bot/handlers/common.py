from __future__ import annotations

import html
from datetime import date, datetime

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

from src.bot.keyboards import build_main_menu, build_paginated_keyboard, build_role_keyboard
from src.bot.widget_sender import send_widget_or_fallback
from src.config import Config
from src.db.repository import SchoolRepository, format_feedback_markdown
from src.domain.models import BotUser, FeedbackItem
from src.services.schedule_view import format_bells_text, format_canteen_text, split_telegram_text
from src.services.widgets import build_bells_and_canteen_widget

router = Router(name="common")


@router.message(Command("start"))
async def cmd_start(message: Message, bot_user: BotUser, repo: SchoolRepository, webapp_url: str | None = None) -> None:
    classes = await repo.get_classes()
    role_labels = {"admin": "завуч / администратор", "teacher": "учитель", "student": "ученик / родитель"}
    role_ru = role_labels.get(bot_user.role, bot_user.role)
    admin_badge = " <code>Админ</code>" if bot_user.is_admin else ""
    info_lines = [
        f"• Ваша роль: <b>{html.escape(role_ru)}</b>{admin_badge}",
    ]
    if bot_user.class_name:
        info_lines.append(f"• Класс: <code>{html.escape(bot_user.class_name)}</code>")
    if bot_user.teacher_name:
        info_lines.append(f"• Профиль: <i>{html.escape(bot_user.teacher_name)}</i>")
    if not classes:
        info_lines.append("⚠️ База школы пока пуста — загрузите демо-базу или Excel в разделе «📂 Данные (Excel)».")

    await message.answer(
        "👋 <b>Бот школьного расписания</b>\n\n"
        "<blockquote>" + "\n".join(info_lines) + "</blockquote>\n\n"
        "Выберите роль для работы или откройте интерактивное приложение:",
        reply_markup=build_role_keyboard(bot_user.is_admin, webapp_url=webapp_url),
    )
    await message.answer("Главное меню открыто:", reply_markup=build_main_menu(bot_user, webapp_url=webapp_url))


@router.message(Command("app"))
async def cmd_app(message: Message, webapp_url: str | None = None) -> None:
    if not webapp_url:
        await message.answer("⚠️ Mini App URL еще не настроен (установите <code>cloudflared</code> или задайте <code>WEBAPP_URL</code> в <code>.env</code>).")
        return
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="📱 Открыть интерактивное расписание", web_app=WebAppInfo(url=webapp_url))]]
    )
    await message.answer("Нажмите кнопку ниже, чтобы открыть интерактивное приложение:", reply_markup=kb)


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(
        "ℹ️ <b>Возможности бота</b>\n\n"
        "<blockquote>"
        "• <b>Две смены:</b> <code>1 смена</code> (5, 9, 10, 11 кл.) и <code>2 смена</code> (6, 7, 8 кл.).\n"
        "• <b>Умная сетка:</b> 0 «окон» у учеников, спаренные уроки, деление на группы с 2 учителями и 2 кабинетами, пожелания учителей.\n"
        "• <b>Столовая:</b> график питания на 2–4 переменах от младших к старшим.\n"
        "• <b>Оперативные замены:</b> замена, отмена и подъём уроков вверх при болезни учителя.\n"
        "• <b>Сокращенные дни:</b> расписание на дату (например, по 30 мин, макс. 4 урока) без поломки основной сетки.\n"
        "• <b>Excel (.xlsx):</b> загрузка планов и выгрузка готового расписания и листов замен."
        "</blockquote>"
    )


@router.message(F.text == "👤 Сменить роль")
async def msg_change_role(message: Message, bot_user: BotUser, webapp_url: str | None = None) -> None:
    await message.answer("Выберите роль:", reply_markup=build_role_keyboard(bot_user.is_admin, webapp_url=webapp_url))


@router.callback_query(F.data == "noop")
async def cb_noop(call: CallbackQuery) -> None:
    await call.answer()


@router.callback_query(F.data.startswith("role:"))
async def cb_pick_role(
    call: CallbackQuery,
    bot_user: BotUser,
    repo: SchoolRepository,
    webapp_url: str | None = None,
) -> None:
    role = call.data.split(":", 1)[1]
    if role == "admin" and bot_user.is_admin:
        bot_user.role = "admin"
        await repo.upsert_user(bot_user)
        await call.message.edit_text("✅ Вы переключены в режим <b>завуча / администратора</b>.")
        await call.message.answer("Меню администратора:", reply_markup=build_main_menu(bot_user, webapp_url=webapp_url))
        await call.answer()
        return

    if role == "student":
        classes = await repo.get_classes()
        if not classes:
            bot_user.role = "student"
            await repo.upsert_user(bot_user)
            await call.message.edit_text("🎒 Роль: <b>ученик</b>. Классы еще не загружены завучем.")
            await call.message.answer("Меню обновлено:", reply_markup=build_main_menu(bot_user, webapp_url=webapp_url))
            await call.answer()
            return
        items = [(c.name, f"reg_cls:{idx}") for idx, c in enumerate(classes)]
        await call.message.edit_text(
            "🎒 Выберите ваш класс:",
            reply_markup=build_paginated_keyboard(items, prefix="reg_cls_pg", columns=4),
        )
        await call.answer()
        return

    if role == "teacher":
        teachers = await repo.get_teachers()
        if not teachers:
            bot_user.role = "teacher"
            await repo.upsert_user(bot_user)
            await call.message.edit_text("👩‍🏫 Роль: <b>учитель</b>. Список учителей еще не загружен завучем.")
            await call.message.answer("Меню обновлено:", reply_markup=build_main_menu(bot_user, webapp_url=webapp_url))
            await call.answer()
            return
        items = [(t.name, f"reg_tch:{idx}") for idx, t in enumerate(teachers)]
        await call.message.edit_text(
            "👩‍🏫 Выберите себя из списка учителей:",
            reply_markup=build_paginated_keyboard(items, prefix="reg_tch_pg", per_page=12, columns=2),
        )
        await call.answer()


@router.callback_query(F.data.startswith("reg_cls_pg:page:"))
async def cb_reg_cls_page(call: CallbackQuery, repo: SchoolRepository) -> None:
    page = int(call.data.split(":")[-1])
    classes = await repo.get_classes()
    items = [(c.name, f"reg_cls:{idx}") for idx, c in enumerate(classes)]
    await call.message.edit_reply_markup(reply_markup=build_paginated_keyboard(items, prefix="reg_cls_pg", page=page, columns=4))
    await call.answer()


@router.callback_query(F.data.startswith("reg_cls:"))
async def cb_reg_cls_select(
    call: CallbackQuery,
    bot_user: BotUser,
    repo: SchoolRepository,
    webapp_url: str | None = None,
) -> None:
    idx = int(call.data.split(":", 1)[1])
    classes = await repo.get_classes()
    if idx < 0 or idx >= len(classes):
        await call.answer("Класс не найден", show_alert=True)
        return
    cls = classes[idx]
    bot_user.role = "student"
    bot_user.class_name = cls.name
    bot_user.teacher_name = None
    await repo.upsert_user(bot_user)
    await call.message.edit_text(f"✅ Вы выбрали класс <b>{cls.name}</b> ({cls.shift} смена). Уведомления о заменах включены.")
    await call.message.answer("Главное меню:", reply_markup=build_main_menu(bot_user, webapp_url=webapp_url))
    await call.answer()


@router.callback_query(F.data.startswith("reg_tch_pg:page:"))
async def cb_reg_tch_page(call: CallbackQuery, repo: SchoolRepository) -> None:
    page = int(call.data.split(":")[-1])
    teachers = await repo.get_teachers()
    items = [(t.name, f"reg_tch:{idx}") for idx, t in enumerate(teachers)]
    await call.message.edit_reply_markup(
        reply_markup=build_paginated_keyboard(items, prefix="reg_tch_pg", page=page, per_page=12, columns=2)
    )
    await call.answer()


@router.callback_query(F.data.startswith("reg_tch:"))
async def cb_reg_tch_select(
    call: CallbackQuery,
    bot_user: BotUser,
    repo: SchoolRepository,
    webapp_url: str | None = None,
) -> None:
    idx = int(call.data.split(":", 1)[1])
    teachers = await repo.get_teachers()
    if idx < 0 or idx >= len(teachers):
        await call.answer("Учитель не найден", show_alert=True)
        return
    teacher = teachers[idx]
    bot_user.role = "teacher"
    bot_user.teacher_name = teacher.name
    bot_user.class_name = None
    await repo.upsert_user(bot_user)
    await call.message.edit_text(f"✅ Вы выбрали профиль учителя <b>{teacher.name}</b>.")
    await call.message.answer("Главное меню:", reply_markup=build_main_menu(bot_user, webapp_url=webapp_url))
    await call.answer()


@router.message(F.text == "🔔 Уведомления")
async def msg_toggle_notif(message: Message, bot_user: BotUser, repo: SchoolRepository) -> None:
    bot_user.notifications_enabled = not bot_user.notifications_enabled
    await repo.upsert_user(bot_user)
    status = "включены 🔔" if bot_user.notifications_enabled else "отключены 🔕"
    await message.answer(f"Уведомления об изменениях и заменах теперь <b>{status}</b>.")


@router.message(F.text == "🔔 Звонки")
async def msg_bells(message: Message, repo: SchoolRepository) -> None:
    today_str = date.today().strftime("%Y-%m-%d")
    shortened = await repo.get_shortened_day(today_str)
    assignments = await repo.get_canteen_schedule()
    w_html, w_cap, _ = build_bells_and_canteen_widget(
        assignments,
        initial_tab="short" if shortened else "s1",
        shortened=shortened,
    )
    fallback = (
        format_bells_text(date.today().weekday(), shortened)
        if shortened
        else (format_bells_text(0) + "\n\n" + format_bells_text(1))
    )
    await send_widget_or_fallback(
        message.bot,
        message.chat.id,
        html=w_html,
        caption=w_cap,
        fallback_text=fallback,
    )


@router.message(F.text == "🍽 Столовая")
async def msg_canteen(message: Message, repo: SchoolRepository) -> None:
    assignments = await repo.get_canteen_schedule()
    w_html, w_cap, _ = build_bells_and_canteen_widget(assignments, initial_tab="cant")
    await send_widget_or_fallback(
        message.bot,
        message.chat.id,
        html=w_html,
        caption=w_cap,
        fallback_text=format_canteen_text(assignments),
    )


@router.message(Command("idea", "feedback"))
async def cmd_idea(message: Message, bot_user: BotUser, repo: SchoolRepository) -> None:
    raw = (message.text or "").strip()
    parts = raw.split(maxsplit=1)
    body = parts[1].strip() if len(parts) > 1 else ""
    if not body:
        await message.answer(
            "💡 <b>Идея или замечание по боту</b>\n\n"
            "Напишите после команды текст, например:\n"
            "<code>/idea добавить фильтр по этажам</code>\n\n"
            "Или откройте Mini App и нажмите кнопку <b>💡</b> в правом верхнем углу (либо <code>••• → Настройки</code>) — там сразу подставится текущий экран."
        )
        return
    saved = await repo.add_feedback(
        FeedbackItem(
            created_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
            user_id=bot_user.user_id,
            username=bot_user.username,
            user_name=bot_user.full_name or "",
            user_role=bot_user.role,
            category="feature",
            priority="normal",
            screen_context="Чат бота (/idea)",
            title=body[:140],
            details="" if len(body) <= 140 else body,
        )
    )
    await message.answer(
        f"✅ Заметка <b>#{saved.id}</b> сохранена!\n"
        f"<blockquote>{html.escape(saved.title)}</blockquote>"
    )


@router.message(Command("ideas"))
async def cmd_ideas(message: Message, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await message.answer("⛔️ Список всех заметок доступен только администратору.")
        return
    items = await repo.list_feedback(limit=200)
    if not items:
        await message.answer("💡 Пока нет ни одной сохранённой идеи или замечания.")
        return
    counts: dict[str, int] = {"new": 0, "planned": 0, "done": 0, "rejected": 0}
    for it in items:
        counts[it.status] = counts.get(it.status, 0) + 1
    top_lines = [
        f"• <b>#{it.id}</b> [{html.escape(it.status)}] {html.escape(it.title)} "
        f"<i>({html.escape(it.screen_context or '—')})</i>"
        for it in items[:10]
    ]
    await message.answer(
        "💡 <b>Идеи и заметки из бота</b>\n"
        f"Всего: <b>{len(items)}</b> · новых: <b>{counts['new']}</b> · в работе: <b>{counts['planned']}</b> · сделано: <b>{counts['done']}</b>\n\n"
        "<blockquote>" + "\n".join(top_lines) + "</blockquote>"
    )
    md_bytes = format_feedback_markdown(items).encode("utf-8")
    await message.answer_document(
        BufferedInputFile(md_bytes, filename="feedback_inbox.md"),
        caption="📥 Полная выгрузка заметок (Markdown).",
    )


def _find_user_by_arg(users: list[BotUser], arg: str) -> BotUser | None:
    clean = arg.strip().lstrip("@").lower()
    if not clean:
        return None
    if clean.isdigit():
        uid = int(clean)
        for u in users:
            if u.user_id == uid:
                return u
        return None
    for u in users:
        if u.username and u.username.lower() == clean:
            return u
    return None


@router.message(Command("admins"))
async def cmd_admins(message: Message, bot_user: BotUser, repo: SchoolRepository, config: Config) -> None:
    if not bot_user.is_admin:
        await message.answer("⛔️ Список администраторов доступен только администратору.")
        return
    users = await repo.get_all_users()
    admins = [u for u in users if u.is_admin or u.user_id in config.admin_ids]
    lines = []
    for a in admins:
        un = f"@{html.escape(a.username)}" if a.username else "без @username"
        nm = html.escape(a.full_name or "—")
        lines.append(f"• <code>{a.user_id}</code> · {nm} ({un})")
    auto_note = ""
    if not config.admin_ids:
        left = max(0, config.auto_dev_admins - len(users))
        auto_note = f"\n<i>Авто-доступ разработчика (без ADMIN_IDS): первых {config.auto_dev_admins} чел., осталось мест: {left}.</i>"
    await message.answer(
        "🛡 <b>Администраторы и разработчики бота</b>\n\n"
        "<blockquote>" + ("\n".join(lines) if lines else "Нет") + "</blockquote>"
        + auto_note
        + "\n\nУправление: <code>/add_admin @username</code> или <code>/add_admin ID</code>, <code>/del_admin @username</code>."
    )


@router.message(Command("add_admin"))
async def cmd_add_admin(message: Message, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await message.answer("⛔️ Команда доступна только администратору.")
        return
    parts = (message.text or "").strip().split(maxsplit=1)
    arg = parts[1].strip() if len(parts) > 1 else ""
    if not arg:
        await message.answer("Укажите Telegram ID или @username: <code>/add_admin @username</code> или <code>/add_admin 123456789</code>")
        return
    users = await repo.get_all_users()
    target = _find_user_by_arg(users, arg)
    if target is None:
        clean = arg.strip().lstrip("@")
        if clean.isdigit():
            target = BotUser(user_id=int(clean), role="admin", is_admin=True)
        else:
            await message.answer(
                f"❌ Пользователь <code>{html.escape(arg)}</code> ещё не заходил в бот. Пусть сначала нажмёт /start, либо укажите его числовой Telegram ID."
            )
            return
    target.is_admin = True
    target.role = "admin"
    await repo.upsert_user(target)
    await message.answer(f"✅ Пользователю <code>{target.user_id}</code> выдан полный доступ администратора/разработчика.")


@router.message(Command("del_admin"))
async def cmd_del_admin(message: Message, bot_user: BotUser, repo: SchoolRepository) -> None:
    if not bot_user.is_admin:
        await message.answer("⛔️ Команда доступна только администратору.")
        return
    parts = (message.text or "").strip().split(maxsplit=1)
    arg = parts[1].strip() if len(parts) > 1 else ""
    if not arg:
        await message.answer("Укажите Telegram ID или @username: <code>/del_admin @username</code>")
        return
    users = await repo.get_all_users()
    target = _find_user_by_arg(users, arg)
    if target is None:
        await message.answer("❌ Пользователь не найден.")
        return
    admins_count = sum(1 for u in users if u.is_admin)
    if target.is_admin and admins_count <= 1:
        await message.answer("⚠️ Нельзя снять права с последнего администратора.")
        return
    target.is_admin = False
    if target.role == "admin":
        target.role = "student"
    await repo.upsert_user(target)
    await message.answer(f"✅ Права администратора сняты с <code>{target.user_id}</code>.")
