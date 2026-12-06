from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup, WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder

from src.domain.constants import DAY_SHORT_RU
from src.domain.models import BotUser

COP_HMAO_URL = "https://cop.admhmao.ru/"


def build_main_menu(user: BotUser, webapp_url: str | None = None) -> ReplyKeyboardMarkup:
    rows: list[list[KeyboardButton]] = []
    top_row: list[KeyboardButton] = []
    if webapp_url:
        top_row.append(KeyboardButton(text="📱 Открыть приложение", web_app=WebAppInfo(url=webapp_url)))
    top_row.append(KeyboardButton(text="📘 ЦОП ХМАО", web_app=WebAppInfo(url=COP_HMAO_URL)))
    rows.append(top_row)
    rows.extend([
        [KeyboardButton(text="📅 Сегодня"), KeyboardButton(text="📆 Завтра"), KeyboardButton(text="🗓 На неделю")],
        [KeyboardButton(text="🔎 Классы / Учителя / Кабинеты"), KeyboardButton(text="🏫 Вся школа")],
        [KeyboardButton(text="🔔 Звонки"), KeyboardButton(text="🍽 Столовая")],
    ])
    if user.role == "teacher" or user.teacher_name:
        rows.append([KeyboardButton(text="⚙️ Мой метод. день (предпочтения)")])
    if user.is_admin:
        rows.append([KeyboardButton(text="📅 Расписание на день"), KeyboardButton(text="🗓 Годовое расписание")])
        rows.append([KeyboardButton(text="👤 Сменить роль")])
    else:
        rows.append([KeyboardButton(text="🔔 Уведомления"), KeyboardButton(text="👤 Сменить роль")])

    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def build_year_menu_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="📂 Данные и Excel", callback_data="year:data")
    kb.button(text="🎛 Настройки солвера", callback_data="year:settings")
    kb.button(text="🚀 Сгенерировать годовую сетку", callback_data="year:generate")
    kb.adjust(1)
    return kb.as_markup()


def build_role_keyboard(is_admin: bool, webapp_url: str | None = None) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if webapp_url:
        kb.button(text="📱 Открыть интерактивное расписание", web_app=WebAppInfo(url=webapp_url))
    kb.button(text="🎒 Я ученик / родитель", callback_data="role:student")
    kb.button(text="👩‍🏫 Я учитель", callback_data="role:teacher")
    if is_admin:
        kb.button(text="🛠 Я завуч / администратор", callback_data="role:admin")
    kb.adjust(1)
    return kb.as_markup()


def build_paginated_keyboard(
    items: list[tuple[str, str]],
    *,
    prefix: str,
    page: int = 0,
    per_page: int = 16,
    columns: int = 4,
    back_callback: str | None = None,
) -> InlineKeyboardMarkup:
    total_pages = max(1, (len(items) + per_page - 1) // per_page)
    page = max(0, min(page, total_pages - 1))
    chunk = items[page * per_page : (page + 1) * per_page]

    kb = InlineKeyboardBuilder()
    for label, cb_data in chunk:
        kb.button(text=label, callback_data=cb_data)
    kb.adjust(columns)

    nav_row: list[InlineKeyboardButton] = []
    if page > 0:
        nav_row.append(InlineKeyboardButton(text="⬅️", callback_data=f"{prefix}:page:{page - 1}"))
    if total_pages > 1:
        nav_row.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
    if page < total_pages - 1:
        nav_row.append(InlineKeyboardButton(text="➡️", callback_data=f"{prefix}:page:{page + 1}"))
    if nav_row:
        kb.row(*nav_row)

    if back_callback:
        kb.row(InlineKeyboardButton(text="🔙 Назад", callback_data=back_callback))
    return kb.as_markup()


def build_day_selector(prefix: str, include_clear: bool = False) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for idx, short in enumerate(DAY_SHORT_RU):
        kb.button(text=short, callback_data=f"{prefix}:{idx}")
    kb.adjust(5)
    if include_clear:
        kb.row(InlineKeyboardButton(text="❌ Сбросить", callback_data=f"{prefix}:none"))
    return kb.as_markup()


def build_data_menu_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="📥 Скачать пустой шаблон (.xlsx)", callback_data="data:tpl_empty")
    kb.button(text="📥 Скачать заполненный шаблон школы (.xlsx)", callback_data="data:tpl_seed")
    kb.button(text="🏫 Загрузить демо-базу школы (45 классов)", callback_data="data:load_seed")
    kb.button(text="📤 Загрузить свой Excel / ZIP с CSV", callback_data="data:upload")
    kb.button(text="📊 Выгрузить текущее расписание (.xlsx)", callback_data="data:export")
    kb.adjust(1)
    return kb.as_markup()


def build_settings_keyboard(sanpin_enabled: bool, canteen_tables: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    sanpin_label = "🟢 СанПиН (сложные на 2–4 ур.): ВКЛ" if sanpin_enabled else "⚪ СанПиН (сложные на 2–4 ур.): ВЫКЛ"
    kb.button(text=sanpin_label, callback_data="cfg:toggle_sanpin")
    kb.button(text=f"🍽 Столов в столовой: {canteen_tables} (изменить)", callback_data="cfg:canteen_tables")
    kb.adjust(1)
    return kb.as_markup()
