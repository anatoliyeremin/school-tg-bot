from __future__ import annotations

from typing import Any, cast

import aiosqlite
import pytest

from src.bot.app import create_dispatcher, run_polling_with_retry
from src.config import Config
from src.data.school_seed import build_seed_data
from src.db.repository import SchoolRepository, format_feedback_markdown
from src.domain.models import (
    BotUser,
    CurriculumItem,
    DailyOverride,
    FeedbackItem,
    Room,
    ScheduledLesson,
    SchoolClass,
    ShortenedDayConfig,
    SolverSettings,
    Teacher,
)
from src.services.schedule_view import get_effective_day_schedule
from src.solver.scheduler import solve_schedule


@pytest.mark.asyncio
async def test_repository_persistence_and_bot_smoke(tmp_path) -> None:
    db_path = tmp_path / "test_school.db"
    repo = SchoolRepository(db_path)
    await repo.init_db()

    classes, rooms, teachers, curriculum = build_seed_data()
    sub_classes = [c for c in classes if c.name in ("5А", "6А")]
    sub_cur = [i for i in curriculum if i.class_name in ("5А", "6А")]
    used_t = {i.teacher_1 for i in sub_cur} | {i.teacher_2 for i in sub_cur if i.teacher_2}
    sub_teachers = [t for t in teachers if t.name in used_t]

    await repo.replace_school_data(sub_classes, rooms, sub_teachers, sub_cur)
    assert len(await repo.get_classes()) == 2
    assert len(await repo.get_curriculum()) == len(sub_cur)

    res = solve_schedule(sub_classes, rooms, sub_teachers, sub_cur)
    assert res.success
    await repo.save_master_schedule(res.lessons, res.canteen_assignments)
    assert len(await repo.get_master_schedule()) == len(res.lessons)

    # Save override + shortened day for Monday 2026-12-07
    await repo.save_daily_override(
        DailyOverride(
            date_str="2026-12-07",
            class_name="5А",
            day=0,
            global_slot=2,
            action="replace",
            subject="Замена",
            new_teacher_1=sub_teachers[0].name,
            new_room_1="203",
            reason="Тест",
        )
    )
    await repo.set_shortened_day(ShortenedDayConfig(date_str="2026-12-07", lesson_minutes=30, max_lessons=4))

    eff, bells, sh = await get_effective_day_schedule(repo, "2026-12-07")
    assert sh is not None
    assert bells[1].time_range == "08:00–08:30"
    assert len([l for l in eff if l.class_name == "5А"]) <= 4

    # User + settings CRUD
    await repo.upsert_user(BotUser(user_id=12345, role="student", class_name="5А"))
    u = await repo.get_user(12345)
    assert u is not None and u.class_name == "5А"

    await repo.save_settings(SolverSettings(sanpin_enabled=True, canteen_tables=10))
    cfg_loaded = await repo.get_settings()
    assert cfg_loaded.sanpin_enabled is True
    assert cfg_loaded.canteen_tables == 10

    # Smoke-test Dispatcher creation
    dp = create_dispatcher(repo, Config(bot_token="123:test", db_path=db_path))
    assert len(dp.sub_routers) == 6


@pytest.mark.asyncio
async def test_sqlite_migration_crud_and_retry_polling(tmp_path) -> None:
    db_path = tmp_path / "legacy.db"
    # Simulate an older DB schema without max_hours_per_week / homeroom_class / required_room_1..2 / cancelled_group
    async with aiosqlite.connect(db_path) as db:
        await db.executescript(
            """
            CREATE TABLE teachers (name TEXT PRIMARY KEY, subjects TEXT DEFAULT '[]', home_room TEXT,
              max_hours_per_day INTEGER DEFAULT 7, preferred_day_off INTEGER,
              preferred_light_days TEXT DEFAULT '[]', unavailable_days TEXT DEFAULT '[]', preferred_shift INTEGER);
            CREATE TABLE curriculum (id INTEGER PRIMARY KEY AUTOINCREMENT, class_name TEXT, subject TEXT,
              hours_per_week INTEGER, teacher_1 TEXT, is_split INTEGER DEFAULT 0, teacher_2 TEXT,
              subject_2 TEXT, is_paired INTEGER DEFAULT 0, max_per_day INTEGER DEFAULT 2, fixed_day INTEGER, fixed_slot INTEGER);
            CREATE TABLE daily_overrides (id INTEGER PRIMARY KEY AUTOINCREMENT, date_str TEXT, class_name TEXT,
              day INTEGER, global_slot INTEGER, action TEXT, subject TEXT, subject_2 TEXT, is_split INTEGER DEFAULT 0,
              new_teacher_1 TEXT, new_teacher_2 TEXT, new_room_1 TEXT, new_room_2 TEXT, original_slot INTEGER, reason TEXT DEFAULT '');
            """
        )
        await db.commit()

    repo = SchoolRepository(db_path)
    await repo.init_db()

    # Verify CRUD operations with new fields
    await repo.upsert_class(SchoolClass(name="5А", student_count=24))
    await repo.upsert_room(Room(number="203", floor=2, room_type="general"))
    await repo.upsert_teacher(Teacher(name="Иванова", subjects=["Рус.яз."], max_hours_per_week=20, homeroom_class="5А"))
    cid = await repo.upsert_curriculum_item(CurriculumItem(class_name="5А", subject="Рус.яз.", hours_per_week=5, teacher_1="Иванова", required_room_1="203"))
    assert cid > 0
    assert (await repo.get_teacher("Иванова")).homeroom_class == "5А"
    assert (await repo.get_curriculum())[0].required_room_1 == "203"

    # Verify run_polling_with_retry recovers from transient network failure
    class _FlakyDP:
        def __init__(self) -> None:
            self.calls = 0

        async def start_polling(self, bot) -> None:
            self.calls += 1
            if self.calls == 1:
                raise OSError("temporary disconnect")

    class _DummyBot:
        async def set_chat_menu_button(self, **kwargs) -> None:
            return None

    dp = _FlakyDP()
    await run_polling_with_retry(dp, _DummyBot(), webapp_url=None, retry_delays=(0.01,))
    assert dp.calls == 2

    # Verify feedback inbox SQLite + JSONL persistence
    saved_fb = await repo.add_feedback(
        FeedbackItem(
            created_at="2026-12-05 01:05",
            user_id=42,
            username="tester",
            user_name="Тестер",
            user_role="admin",
            category="feature",
            priority="high",
            screen_context="Расписание → Вся школа",
            title="Добавить фильтр по этажам",
            details="Очень удобно искать кабинеты по этажу",
        )
    )
    assert saved_fb.id == 1
    assert len(await repo.list_feedback()) == 1
    updated_fb = await repo.update_feedback_status(1, "planned", admin_note="В работе")
    assert updated_fb is not None and updated_fb.status == "planned"
    inbox_file = tmp_path / "feedback_inbox.jsonl"
    assert inbox_file.exists()
    assert "Добавить фильтр по этажам" in inbox_file.read_text(encoding="utf-8")
    md_out = format_feedback_markdown(await repo.list_feedback())
    assert "Добавить фильтр по этажам" in md_out


@pytest.mark.asyncio
async def test_auto_dev_admins_grants_first_two_users_only(tmp_path) -> None:
    from types import SimpleNamespace

    from src.bot.middlewares import ContextMiddleware

    db_path = tmp_path / "admins.db"
    repo = SchoolRepository(db_path)
    await repo.init_db()
    cfg = Config(bot_token="123:test", admin_ids=set(), db_path=db_path, auto_dev_admins=2)
    mw = ContextMiddleware(repo, cfg)

    async def _noop_handler(event, data):
        return data["bot_user"]

    u1 = await mw(_noop_handler, object(), {"event_from_user": SimpleNamespace(id=101, username="dev1", full_name="Dev 1")})
    u2 = await mw(_noop_handler, object(), {"event_from_user": SimpleNamespace(id=102, username="dev2", full_name="Dev 2")})
    u3 = await mw(_noop_handler, object(), {"event_from_user": SimpleNamespace(id=103, username="stu3", full_name="Stu 3")})

    assert u1.is_admin is True and u1.role == "admin"
    assert u2.is_admin is True and u2.role == "admin"
    assert u3.is_admin is False and u3.role == "student"


@pytest.mark.asyncio
async def test_maintain_auto_tunnel_recovers_url_and_menu_button(tmp_path) -> None:
    import asyncio

    from src.bot.app import maintain_auto_tunnel
    from src.bot.middlewares import ContextMiddleware

    db_path = tmp_path / "tunnel.db"
    repo = SchoolRepository(db_path)
    await repo.init_db()
    cfg = Config(bot_token="123:test", admin_ids=set(), db_path=db_path)
    mw = ContextMiddleware(repo, cfg, webapp_url=None)

    menu_calls = []

    class _FakeBot:
        async def set_chat_menu_button(self, *, menu_button):
            menu_calls.append(menu_button.web_app.url)

    class _FakeProc:
        def __init__(self):
            self.returncode = None
            self.terminated = False

        def terminate(self):
            self.terminated = True
            self.returncode = 0

        async def wait(self):
            return 0

    attempts = 0
    fake_proc = _FakeProc()

    async def _fake_starter(port: int):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return None, None
        return fake_proc, "https://recovered.trycloudflare.com"

    task = asyncio.create_task(
        maintain_auto_tunnel(
            _FakeBot(),  # type: ignore[arg-type]
            mw,
            8080,
            initial_proc=None,
            initial_url=None,
            retry_delay=0.01,
            check_interval=0.01,
            starter=_fake_starter,
        )
    )
    for _ in range(40):
        if mw.webapp_url == "https://recovered.trycloudflare.com":
            break
        await asyncio.sleep(0.01)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert mw.webapp_url == "https://recovered.trycloudflare.com"
    assert menu_calls == ["https://recovered.trycloudflare.com"]
    assert fake_proc.terminated is True


@pytest.mark.asyncio
async def test_resilient_session_and_retry_backoff_closes_session(monkeypatch) -> None:
    import asyncio
    import socket

    from src.bot.app import ResilientAiohttpSession, run_polling_with_retry

    session = ResilientAiohttpSession(force_ipv4=True)
    assert session._connector_init["family"] == socket.AF_INET
    assert session._connector_init["ttl_dns_cache"] == 30
    assert session._trust_env is True
    client = await session.create_session()
    assert client.trust_env is True
    await session.close()
    assert client.closed is True

    http_proxy_session = ResilientAiohttpSession(proxy="http://127.0.0.1:8888")
    assert http_proxy_session._http_proxy == "http://127.0.0.1:8888"
    assert http_proxy_session._trust_env is False
    await http_proxy_session.close()

    class _FlakyDP:
        def __init__(self) -> None:
            self.calls = 0

        async def start_polling(self, bot) -> None:
            self.calls += 1
            if self.calls <= 2:
                raise OSError("temporary disconnect")

    class _SessionStub:
        def __init__(self) -> None:
            self.close_calls = 0

        async def close(self) -> None:
            self.close_calls += 1

    class _BotWithSession:
        def __init__(self) -> None:
            self.session = _SessionStub()

        async def set_chat_menu_button(self, **kwargs) -> None:
            return None

    recorded_delays: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        recorded_delays.append(delay)

    monkeypatch.setattr(asyncio, "sleep", _fake_sleep)
    dp = _FlakyDP()
    bot = _BotWithSession()
    await run_polling_with_retry(cast(Any, dp), cast(Any, bot), webapp_url=None, retry_delays=(0.01, 0.02, 0.05))

    assert dp.calls == 3
    assert bot.session.close_calls == 2
    assert recorded_delays == [0.01, 0.02]


@pytest.mark.asyncio
async def test_repository_wal_indexes_counts_and_close_reopen(tmp_path) -> None:
    db_path = tmp_path / "perf.db"
    repo = SchoolRepository(db_path)
    await repo.init_db()
    try:
        async with repo._conn() as db:
            async with db.execute("PRAGMA journal_mode") as cur:
                mode_row = await cur.fetchone()
            assert mode_row is not None and str(mode_row[0]).lower() == "wal"

            async with db.execute("SELECT name FROM sqlite_master WHERE type = 'index'") as cur:
                idx_names = {str(r[0]) for r in await cur.fetchall()}

        expected_indexes = {
            "idx_curriculum_class",
            "idx_master_teacher1",
            "idx_master_teacher2",
            "idx_master_room1",
            "idx_master_room2",
        }
        assert expected_indexes <= idx_names

        async with aiosqlite.connect(db_path) as check_db:
            async with check_db.execute("PRAGMA journal_mode") as cur:
                persisted_mode = await cur.fetchone()
            assert persisted_mode is not None and str(persisted_mode[0]).lower() == "wal"

        c_lessons_0 = await repo.count_master_lessons()
        c_users_0 = await repo.count_users()
        assert type(c_lessons_0) is int and c_lessons_0 == 0
        assert type(c_users_0) is int and c_users_0 == 0

        await repo.replace_school_data(
            [SchoolClass(name="5А")],
            [Room(number="201", floor=2, room_type="general")],
            [Teacher(name="Иванова", subjects=["Матем."], home_room="201")],
            [],
        )
        await repo.save_master_schedule(
            [
                ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Матем.", teacher_1="Иванова", room_1="201"),
                ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Матем.", teacher_1="Иванова", room_1="201"),
            ],
            [],
        )
        await repo.upsert_user(BotUser(user_id=10, role="admin", is_admin=True))
        await repo.upsert_user(BotUser(user_id=20, role="student", class_name="5А", is_admin=False))
        await repo.upsert_user(BotUser(user_id=20, role="student", class_name="5А", is_admin=False))

        assert await repo.count_master_lessons() == 2
        assert await repo.count_users() == 2
        assert repo._db is not None

        await repo.close()
        assert repo._db is None
        assert repo._db_loop is None

        # Idempotent second close
        await repo.close()
        assert repo._db is None

        # Subsequent operations lazily reopen the persistent connection cleanly
        assert await repo.count_master_lessons() == 2
        assert repo._db is not None
        assert await repo.count_users() == 2
        assert [c.name for c in await repo.get_classes()] == ["5А"]
    finally:
        await repo.close()


@pytest.mark.asyncio
async def test_get_effective_day_schedule_reuses_preloaded_kwargs(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "preloaded_effective.db"
    repo = SchoolRepository(db_path)
    await repo.init_db()
    try:
        cls_list = [SchoolClass(name="5А")]
        await repo.replace_school_data(
            cls_list,
            [Room(number="201", floor=2, room_type="general"), Room(number="202", floor=2, room_type="general")],
            [
                Teacher(name="Иванова", subjects=["Матем."], home_room="201"),
                Teacher(name="Петрова", subjects=["Рус.яз."], home_room="202"),
            ],
            [],
        )
        await repo.save_master_schedule(
            [
                ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Матем.", teacher_1="Иванова", room_1="201"),
                ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Рус.яз.", teacher_1="Петрова", room_1="202"),
            ],
            [],
        )
        # Store different data in DB so we verify preloaded kwargs bypass DB reads and win
        date_str = "2026-12-07"
        await repo.save_daily_override(
            DailyOverride(date_str=date_str, class_name="5А", day=0, global_slot=1, action="cancel", subject="Матем.")
        )
        await repo.set_shortened_day(ShortenedDayConfig(date_str=date_str, lesson_minutes=25, max_lessons=1))

        calls: list[str] = []

        async def _unexpected_overrides(d: str):
            calls.append(f"overrides:{d}")
            return []

        async def _unexpected_shortened(d: str):
            calls.append(f"shortened:{d}")
            return None

        async def _unexpected_classes():
            calls.append("classes")
            return []

        monkeypatch.setattr(repo, "get_daily_overrides", _unexpected_overrides)
        monkeypatch.setattr(repo, "get_shortened_day", _unexpected_shortened)
        monkeypatch.setattr(repo, "get_classes", _unexpected_classes)

        # Explicit shortened=None must NOT fall back to DB shortened row
        eff_plain, bells_plain, sh_plain = await get_effective_day_schedule(
            repo,
            date_str,
            overrides=[],
            shortened=None,
            classes=cls_list,
        )
        assert calls == []
        assert sh_plain is None
        assert bells_plain[1].time_range == "08:00–08:40"
        assert [(l.global_slot, l.subject) for l in eff_plain] == [(1, "Матем."), (2, "Рус.яз.")]

        # Preloaded override + shortened config are reused directly
        custom_ov = DailyOverride(
            date_str=date_str,
            class_name="5А",
            day=0,
            global_slot=1,
            action="replace",
            subject="История",
            new_teacher_1="Петрова",
            new_room_1="202",
        )
        custom_sh = ShortenedDayConfig(date_str=date_str, lesson_minutes=30, max_lessons=1)
        eff_custom, bells_custom, sh_custom = await get_effective_day_schedule(
            repo,
            date_str,
            overrides=[custom_ov],
            shortened=custom_sh,
            classes={"5А": cls_list[0]},
        )
        assert calls == []
        assert sh_custom == custom_sh
        assert bells_custom[1].time_range == "08:00–08:30"
        assert [(l.global_slot, l.subject) for l in eff_custom] == [(1, "История")]
        assert eff_custom[0].is_substituted is True
    finally:
        await repo.close()
