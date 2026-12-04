from __future__ import annotations

import logging

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup

from src.services.schedule_view import split_telegram_text
from src.services.widgets import WIDGET_MAX_RAW_BYTES, WIDGET_MAX_ZLIB_BYTES, widget_compressed_size

logger = logging.getLogger(__name__)


async def send_widget_or_fallback(
    bot: Bot,
    chat_id: int,
    *,
    html: str,
    caption: str,
    fallback_text: str,
    chat_data: str | None = None,
    allow_queries: bool = False,
    reply_markup: InlineKeyboardMarkup | None = None,
    enable_widget: bool = False,
) -> bool:
    """
    Send an interactive Telegram HTML widget (Bot API 10.4) in private chats when enabled,
    automatically falling back to formatted HTML text if disabled, size limits are exceeded,
    the chat is not private, or the Telegram API rejects sendWidget.
    Returns True if send_widget succeeded, False if fallback text was sent.
    """
    raw_bytes = len(html.encode("utf-8"))
    z_bytes = widget_compressed_size(html) if raw_bytes <= WIDGET_MAX_RAW_BYTES else WIDGET_MAX_ZLIB_BYTES + 1

    if enable_widget and chat_id > 0 and raw_bytes <= WIDGET_MAX_RAW_BYTES and z_bytes <= WIDGET_MAX_ZLIB_BYTES:
        try:
            await bot.send_widget(
                chat_id=chat_id,
                html=html,
                width=0,
                height=0,
                chat_data=chat_data,
                caption=caption[:1024],
                allow_queries=allow_queries,
                reply_markup=reply_markup,
            )
            return True
        except Exception as exc:
            logger.warning("send_widget fallback triggered for chat_id=%s: %s", chat_id, exc)
    else:
        logger.info(
            "Skipping send_widget (chat_id=%s, raw=%d, zlib=%d); using HTML fallback",
            chat_id,
            raw_bytes,
            z_bytes,
        )

    chunks = split_telegram_text(fallback_text)
    for idx, chunk in enumerate(chunks):
        kb = reply_markup if idx == len(chunks) - 1 else None
        await bot.send_message(chat_id=chat_id, text=chunk, reply_markup=kb)
    return False
