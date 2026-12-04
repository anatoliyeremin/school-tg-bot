# AGENTS.md — Инструкция для Codex и ИИ-агентов

Этот репозиторий — готовый «под ключ» Telegram-бот для составления школьного расписания (`school-tg-bot`) со встроенным Telegram Mini App.

---

## Быстрая установка и запуск для нового пользователя

Если пользователь просит «установить», «настроить» или «запустить» этого бота:

1. **НЕ меняйте код**, если пользователь просит только установку/запуск.
2. **Проверьте правила безопасности**:
   - Никогда не коммитьте `.env` и `data/*.db` (они уже в `.gitignore`).
   - Никогда не выводите значение `BOT_TOKEN` в логи, команды с открытым выводом или чат.

### Вариант А (рекомендуемый — токен вводится пользователем только в терминале)

Используйте этот сценарий, если пользователь хочет, чтобы вы подготовили всё окружение, а сам он ввёл только токен бота в терминале (без передачи секрета в чат):

1. Создайте `.venv`, установите зависимости и проверьте готовность окружения (без требования `.env`):
   - macOS / Linux:
     ```bash
     ./start.sh --check
     ```
   - Windows:
     ```bat
     start.bat --check
     ```
2. *(Опционально, для Mini App без промежуточного экрана Pinggy)* установите локальный бинарник `cloudflared` в `.venv/bin/`:
   ```bash
   .venv/bin/python scripts/install_cloudflared.py
   ```
3. Прогоните тесты:
   ```bash
   .venv/bin/pytest -v
   ```
4. Передайте пользователю одну финальную команду для терминала:
   - macOS / Linux: `./start.sh`
   - Windows: `start.bat`
   При запуске мастер `scripts/setup_wizard.py` сам попросит ввести `BOT_TOKEN` (и при желании `ADMIN_IDS`), создаст `.env`, проверит базу через `scripts/doctor.py` и сразу запустит бота.

### Вариант Б (пользователь передал `BOT_TOKEN` агенту)

1. Запишите `.env` из `.env.example` без интерактивного ввода:
   ```bash
   python3 scripts/setup_wizard.py --non-interactive --bot-token "<BOT_TOKEN>" --admin-ids "<ADMIN_IDS>"
   ```
   *(Если `ADMIN_IDS` не указаны — передайте `""`; первый пользователь, нажавший `/start`, получит права администратора.)*
2. Проверьте окружение и тесты:
   ```bash
   ./start.sh --check
   .venv/bin/pytest -v
   ```
3. Запустите бота:
   - Локально (macOS/Linux): `./start.sh` (или `.venv/bin/python run.py`)
   - Windows: `start.bat`
   - В Docker: `docker compose up -d --build`

При `AUTO_SEED_DEMO=true` (по умолчанию в `.env.example`) при первом запуске бот автоматически загрузит в SQLite (`data/school_schedule.db`) готовую демо-базу на 45 классов и кабинеты, чтобы сразу можно было нажать **«🚀 Сгенерировать сетку»** в Telegram.

---

## Архитектура проекта

- `run.py` — единая точка входа (запускает бота, встроенный `aiohttp` веб-сервер Mini App и авто-HTTPS туннель при необходимости).
- `src/config.py` — загрузка `.env` (`BOT_TOKEN`, `ADMIN_IDS`, `DB_PATH`, `SOLVER_TIME_LIMIT`, `CANTEEN_TABLES`, `AUTO_SEED_DEMO`, `WEBAPP_PORT`, `WEBAPP_URL`, `ENABLE_INLINE_WIDGETS`).
- `src/domain/` — неизменяемые правила смен, звонки 2026–2027, модели (`constants.py`, `bells.py`, `models.py`).
- `src/data/school_seed.py` — предзаполненная школа (45 классов 5–11, 33 кабинета по этажам, учебный план).
- `src/db/repository.py` — асинхронный SQLite (`aiosqlite`).
- `src/solver/` — валидатор (`validator.py`) и двухэтапный CP-SAT солвер на Google OR-Tools (`scheduler.py`).
- `src/services/` — столовая (`canteen.py`), оперативные замены и сдвиг окон (`substitutions.py`), просмотр с учётом замен и сокращённых дней (`schedule_view.py`), Excel/ZIP-CSV импорт и экспорт (`excel_io.py`), опциональные виджеты (`widgets.py`).
- `src/webapp/` — встроенный Telegram Mini App:
  - `auth.py` — проверка `Telegram.WebApp.initData` (HMAC-SHA256);
  - `server.py` — `aiohttp` REST API и статика;
  - `tunnel.py` — автоподнятие HTTPS-туннеля (`cloudflared` -> fallback `free.pinggy.io` -> `localhost.run`) при пустом `WEBAPP_URL`;
  - `static/index.html` — минималистичный интерфейс в стиле Telegram / iOS HIG (расписание классов/учителей/кабинетов/всей школы, звонки и столовая, админ-вкладки «День» и «Уч. год»).
- `src/bot/` — `aiogram 3` роутеры (`common.py`, `viewer.py`, `admin_data.py`, `admin_solver.py`, `admin_ops.py` с `/day`, `widgets.py`), `app.py` (автопереподключение к Telegram API), клавиатуры (`keyboards.py`) и middlewares (`middlewares.py`).
- `scripts/` — `setup_wizard.py`, `doctor.py`, `export_templates.py`, `install_cloudflared.py`.
- `data/` — готовые шаблоны `shablon_empty.xlsx` и `shablon_school_45_classes.xlsx` (рабочая SQLite БД создаётся локально и игнорируется Git).

## Неизменяемые правила домена (если пользователь просит доработки)

- **Аксиома смен**: `5, 9, 10, 11` классы — всегда 1-я смена (слоты `1..8`); `6, 7, 8` классы — всегда 2-я смена (слоты `7..13`, приоритетный старт со слота `8`).
- **Макс. уроков в день**: 5–6 классы ≤ 6; 7–9 классы ≤ 7; 10–11 классы ≤ 8.
- **Окна у учеников**: 0 (жёсткое ограничение).
- **Специализированные кабинеты**: `Ф/К`, `Химия`, `Физика`, `Информ.`/`Программ.`, `Труд(техн)`.
- Оперативные замены и сокращённый день работают слоем поверх `master_schedule` через `daily_overrides` и `shortened_days` без поломки основной сетки.
