from __future__ import annotations

import pytest

from src.bot.app import create_dispatcher
from src.config import Config
from src.data.school_seed import build_seed_data
from src.db.repository import SchoolRepository
from src.domain.models import BotUser, DailyOverride, ShortenedDayConfig, SolverSettings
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
