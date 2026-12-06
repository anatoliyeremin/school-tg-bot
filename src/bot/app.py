from __future__ import annotations

import asyncio
import logging
import socket
import time
from typing import Any, Awaitable, Callable

from aiogram import Bot, Dispatcher
from aiogram.__meta__ import __version__
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramNetworkError
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import MenuButtonWebApp, WebAppInfo
from aiohttp import ClientError, ClientSession, web
from aiohttp.hdrs import USER_AGENT
from aiohttp.http import SERVER_SOFTWARE

from src.bot.handlers import admin_data, admin_ops, admin_solver, common, viewer, widgets
from src.bot.middlewares import ContextMiddleware
from src.config import Config
from src.data.school_seed import build_seed_data
from src.db.repository import SchoolRepository
from src.webapp.server import create_webapp
from src.webapp.tunnel import start_auto_tunnel, stop_tunnel


async def ensure_initial_seed(repo: SchoolRepository, config: Config) -> bool:
    """Populate demo school data on first run if AUTO_SEED_DEMO is enabled and DB is empty."""
    if not config.auto_seed_demo:
        return False
    existing_classes = await repo.get_classes()
    if existing_classes:
        return False
    classes, rooms, teachers, curriculum = build_seed_data()
    await repo.replace_school_data(classes, rooms, teachers, curriculum)
    logging.info("Автозагрузка демо-базы: %d классов, %d кабинетов, %d учителей.", len(classes), len(rooms), len(teachers))
    return True


def create_dispatcher(
    repo: SchoolRepository,
    config: Config,
    webapp_url: str | None = None,
    *,
    middleware: ContextMiddleware | None = None,
) -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    dp.update.middleware(middleware or ContextMiddleware(repo, config, webapp_url=webapp_url))

    dp.include_router(common.router)
    dp.include_router(admin_data.router)
    dp.include_router(admin_solver.router)
    dp.include_router(admin_ops.router)
    dp.include_router(viewer.router)
    dp.include_router(widgets.router)
    return dp


async def maintain_auto_tunnel(
    bot: Bot,
    middleware: ContextMiddleware,
    port: int,
    *,
    initial_proc: Any = None,
    initial_url: str | None = None,
    initial_delay: float | None = None,
    retry_delay: float = 20.0,
    check_interval: float = 5.0,
    starter: Callable[[int], Awaitable[tuple[Any, str | None]]] = start_auto_tunnel,
) -> None:
    """Keep the Mini App HTTPS tunnel alive and refresh Telegram MenuButtonWebApp on recovery."""
    proc = initial_proc
    url = initial_url
    next_delay = retry_delay if initial_delay is None else initial_delay
    try:
        while True:
            if proc is not None and proc.returncode is None:
                next_delay = retry_delay
                await asyncio.sleep(check_interval)
                continue

            if proc is not None:
                logging.warning("Туннель Mini App завершился (код %s), перезапуск...", proc.returncode)
                await stop_tunnel(proc)
                proc = None
                url = None
                next_delay = retry_delay

            if next_delay > 0:
                await asyncio.sleep(next_delay)
            next_delay = retry_delay
            try:
                new_proc, new_url = await starter(port)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logging.warning("Ошибка перезапуска туннеля Mini App: %s", exc)
                continue

            if new_url:
                proc, url = new_proc, new_url
                middleware.webapp_url = new_url
                try:
                    await bot.set_chat_menu_button(
                        menu_button=MenuButtonWebApp(text="📱 Расписание", web_app=WebAppInfo(url=new_url))
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logging.warning("Туннель восстановлен, но не удалось обновить MenuButtonWebApp: %s", exc)
                logging.info("✅ Туннель Mini App восстановлен: %s", new_url)
            else:
                if new_proc is not None:
                    await stop_tunnel(new_proc)
                middleware.webapp_url = url
    finally:
        await stop_tunnel(proc)


class ResilientAiohttpSession(AiohttpSession):
    """AiohttpSession tuned for macOS/VPN networks (IPv4, short DNS TTL, env/HTTP proxy)."""

    def __init__(
        self,
        proxy: str | None = None,
        *,
        force_ipv4: bool = True,
        ttl_dns_cache: int = 30,
        trust_env: bool = True,
        **kwargs: Any,
    ) -> None:
        raw_proxy = (proxy or "").strip() or None
        if raw_proxy and raw_proxy.lower().startswith(("http://", "https://")):
            super().__init__(proxy=None, **kwargs)
            self._http_proxy: str | None = raw_proxy
        else:
            super().__init__(proxy=raw_proxy, **kwargs)
            self._http_proxy = None

        self._trust_env = trust_env and (self._http_proxy is None)
        self._connector_init["ttl_dns_cache"] = ttl_dns_cache
        if force_ipv4 and raw_proxy is None:
            self._connector_init["family"] = socket.AF_INET

    async def create_session(self) -> ClientSession:
        if self._should_reset_connector:
            await self.close()

        if self._session is None or self._session.closed:
            self._session = ClientSession(
                connector=self._connector_type(**self._connector_init),
                headers={
                    USER_AGENT: f"{SERVER_SOFTWARE} aiogram/{__version__}",
                },
                proxy=self._http_proxy,
                trust_env=self._trust_env,
            )
            self._should_reset_connector = False

        return self._session


async def run_polling_with_retry(
    dp: Dispatcher,
    bot: Bot,
    webapp_url: str | None = None,
    retry_delays: tuple[float, ...] = (3.0, 5.0, 10.0, 20.0, 30.0),
) -> None:
    """Keep Telegram polling alive across transient Telegram/network disconnects."""
    attempt = 0
    menu_configured = False
    while True:
        started_at = time.monotonic()
        try:
            if webapp_url and not menu_configured:
                try:
                    await bot.set_chat_menu_button(
                        menu_button=MenuButtonWebApp(text="📱 Расписание", web_app=WebAppInfo(url=webapp_url))
                    )
                    menu_configured = True
                except (TelegramNetworkError, ClientError, OSError, TimeoutError) as exc:
                    logging.warning("Не удалось обновить MenuButtonWebApp (повтор при переподключении): %s", exc)
                except Exception as exc:
                    logging.warning("Не удалось обновить MenuButtonWebApp: %s", exc)
                    menu_configured = True

            logging.info("Запуск school-tg-bot (polling)...")
            started_at = time.monotonic()
            await dp.start_polling(bot)
            return
        except (asyncio.CancelledError, KeyboardInterrupt):
            raise
        except (TelegramNetworkError, ClientError, OSError, TimeoutError) as exc:
            if time.monotonic() - started_at >= 30.0:
                attempt = 0
            session = getattr(bot, "session", None)
            if session is not None and hasattr(session, "close"):
                try:
                    await session.close()
                except Exception as close_exc:
                    logging.debug("Failed to close bot session during retry: %s", close_exc)
            delay = retry_delays[min(attempt, len(retry_delays) - 1)]
            attempt += 1
            logging.warning("Потеряна связь с Telegram API (%s). Повтор через %.0f сек...", exc, delay)
            await asyncio.sleep(delay)


async def run_bot(config: Config | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    cfg = config or Config.from_env()
    if not cfg.bot_token or cfg.bot_token == "your_telegram_bot_token_here":
        raise RuntimeError("Укажите действительный BOT_TOKEN в файле .env (см. .env.example).")

    repo = SchoolRepository(cfg.db_path)
    tunnel_task: asyncio.Task[None] | None = None
    runner: web.AppRunner | None = None
    bot: Bot | None = None
    try:
        await repo.init_db()
        await ensure_initial_seed(repo, cfg)

        session = ResilientAiohttpSession(proxy=cfg.bot_proxy, force_ipv4=cfg.bot_force_ipv4)
        bot = Bot(
            token=cfg.bot_token,
            session=session,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )

        # Start embedded Mini App web server
        webapp = create_webapp(repo, cfg, bot=bot)
        runner = web.AppRunner(webapp)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", cfg.webapp_port)
        await site.start()
        logging.info("Локальный сервер Mini App запущен на http://127.0.0.1:%d", cfg.webapp_port)

        webapp_url = cfg.webapp_url
        middleware = ContextMiddleware(repo, cfg, webapp_url=webapp_url)
        dp = create_dispatcher(repo, cfg, webapp_url=webapp_url, middleware=middleware)

        if not cfg.webapp_url:
            tunnel_task = asyncio.create_task(
                maintain_auto_tunnel(
                    bot,
                    middleware,
                    cfg.webapp_port,
                    initial_proc=None,
                    initial_url=None,
                    initial_delay=0.0,
                )
            )

        if webapp_url:
            logging.info("Telegram Mini App URL активен: %s", webapp_url)
        else:
            logging.info("Туннель Mini App запускается в фоне...")

        await run_polling_with_retry(dp, bot, webapp_url=webapp_url)
    finally:
        if tunnel_task is not None:
            tunnel_task.cancel()
            await asyncio.gather(tunnel_task, return_exceptions=True)
        if runner is not None:
            await runner.cleanup()
        if bot is not None:
            await bot.session.close()
        await repo.close()
