from __future__ import annotations

import asyncio
from datetime import date, timedelta
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
from urllib.parse import quote

import aiohttp
from aiohttp import web
from aiohttp.base_protocol import BaseProtocol
from aiohttp.streams import StreamReader
from aiohttp.test_utils import TestClient, TestServer, make_mocked_request
from openpyxl import Workbook, load_workbook
import pytest

from src.config import Config
from src.db.repository import SchoolRepository
from src.domain.bells import (
    BellSlot,
    build_custom_bells,
    get_builtin_bell_presets,
    get_day_bells,
    preset_slots_to_bells_map,
)
from src.domain.models import (
    BellPreset,
    BellPresetSlot,
    BotUser,
    DailyOverride,
    KtpTopic,
    Room,
    ScheduledLesson,
    SchoolClass,
    ShortenedDayConfig,
    Teacher,
)
from src.services.ktp_io import (
    distribute_ktp_topics,
    export_ktp_workbook,
    generate_ktp_template_workbook,
    parse_ktp_text,
    parse_ktp_upload,
)
from src.services.schedule_edit import (
    compute_valid_swap_targets,
    find_free_rooms_for_slot,
    validate_and_prepare_master_swap,
)
from src.services.substitutions import validate_and_build_swap
from src.webapp.auth import build_test_init_data
from src.webapp.server import create_webapp


_TEST_TOKEN = "123456:ABCdefGHIjklMNOpqrsTUVwxyz"


async def _dispatch(app, method: str, path: str, *, headers: dict | None = None, json_body: dict | None = None):
    payload = b""
    hdrs = dict(headers or {})
    if json_body is not None:
        payload = json.dumps(json_body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    loop = asyncio.get_running_loop()
    reader = StreamReader(BaseProtocol(loop), 2**16, loop=loop)
    reader.feed_data(payload)
    reader.feed_eof()
    req = make_mocked_request(method, path, headers=hdrs, payload=reader, app=app)
    return await app._handle(req)


def _admin_headers(user_id: int = 999) -> dict[str, str]:
    return {"X-Telegram-Init-Data": build_test_init_data({"id": user_id, "first_name": "Admin"}, _TEST_TOKEN)}


def _student_headers(user_id: int = 111) -> dict[str, str]:
    return {"X-Telegram-Init-Data": build_test_init_data({"id": user_id, "first_name": "Student"}, _TEST_TOKEN)}


async def _init_stage08_app(
    tmp_path: Path,
    *,
    classes: list[SchoolClass] | None = None,
    rooms: list[Room] | None = None,
    teachers: list[Teacher] | None = None,
    lessons: list[ScheduledLesson] | None = None,
):
    db_path = tmp_path / "stage08.db"
    repo = SchoolRepository(db_path)
    await repo.init_db()

    cls_list = classes or [
        SchoolClass(name="5А"),
        SchoolClass(name="5Б"),
    ]
    room_list = rooms or [
        Room(number="101", floor=1, room_type="general"),
        Room(number="102", floor=1, room_type="general"),
        Room(number="103", floor=1, room_type="general"),
        Room(number="104", floor=1, room_type="general"),
        Room(number="201", floor=2, room_type="chemistry"),
        Room(number="301", floor=3, room_type="informatics"),
        Room(number="302", floor=3, room_type="informatics"),
        Room(number="СЗ1", floor=1, room_type="gym", capacity=2),
    ]
    teacher_list = teachers or [
        Teacher(name="Иванова А.А.", subjects=["Математика"], home_room="101"),
        Teacher(name="Петрова Б.Б.", subjects=["Русский язык"], home_room="102"),
        Teacher(name="Сидорова В.В.", subjects=["Химия"], home_room="201"),
        Teacher(name="Козлов Г.Г.", subjects=["Ф/К"], home_room="СЗ1"),
        Teacher(name="Смирнов Д.Д.", subjects=["Информ."], home_room="301"),
        Teacher(name="Волкова Е.Е.", subjects=["Информ."], home_room="302"),
        Teacher(name="Орлов Ж.Ж.", subjects=["История"], home_room="103"),
    ]
    await repo.replace_school_data(cls_list, room_list, teacher_list, [])
    if lessons:
        await repo.save_master_schedule(lessons, [])

    await repo.upsert_user(BotUser(user_id=999, role="admin", is_admin=True))
    await repo.upsert_user(BotUser(user_id=111, role="student", class_name=cls_list[0].name, is_admin=False))

    cfg = Config(bot_token=_TEST_TOKEN, admin_ids={999}, db_path=db_path)
    app = create_webapp(repo, cfg)
    return repo, app


def _next_weekday_iso(target_wd: int, *, start: date = date(2026, 9, 7)) -> str:
    cur = start
    while cur.weekday() != target_wd:
        cur += timedelta(days=1)
    return cur.isoformat()


# ---------------------------------------------------------------------------
# #16 / #20: Free Rooms & Room Change
# ---------------------------------------------------------------------------


def test_find_free_rooms_grouping_capacity_and_exclude() -> None:
    rooms = [
        Room(number="101", floor=1, room_type="general"),
        Room(number="102", floor=1, room_type="general"),
        Room(number="201", floor=2, room_type="chemistry"),
        Room(number="202", floor=2, room_type="physics"),
        Room(number="СЗ1", floor=1, room_type="gym", capacity=2),
        Room(number="301", floor=3, room_type="general", secondary_types=["informatics"]),
    ]
    lessons_in_slot = [
        ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Математика", teacher_1="Т1", room_1="101"),
        ScheduledLesson(day=0, global_slot=2, class_name="5Б", subject="Ф/К", teacher_1="Т2", room_1="СЗ1"),
    ]

    # Informatics subject: 301 (secondary_types=['informatics']) -> preferred; 102 -> regular; 201, 202, СЗ1 -> other_specialized
    res_inf = find_free_rooms_for_slot(
        lessons_in_slot,
        rooms,
        subject="Информ.",
        current_room="102",
        exclude_room="202",
    )
    assert res_inf["required_type"] == "informatics"
    assert res_inf["is_hard_specialized"] is True
    assert [r["number"] for r in res_inf["preferred"]] == ["301"]
    assert [r["number"] for r in res_inf["regular"]] == ["102"]
    assert res_inf["regular"][0]["is_current"] is True
    assert [r["number"] for r in res_inf["other_specialized"]] == ["СЗ1", "201"]
    assert res_inf["total_free"] == 4

    # Gym with capacity=2: 1 occupant -> still free; 2 occupants -> no longer free
    res_gym_1 = find_free_rooms_for_slot(lessons_in_slot, rooms, subject="Ф/К")
    assert [r["number"] for r in res_gym_1["preferred"]] == ["СЗ1"]

    lessons_in_slot.append(
        ScheduledLesson(day=0, global_slot=2, class_name="5В", subject="Ф/К", teacher_1="Т3", room_1="СЗ1")
    )
    res_gym_2 = find_free_rooms_for_slot(lessons_in_slot, rooms, subject="Ф/К")
    assert res_gym_2["preferred"] == []


@pytest.mark.asyncio
async def test_webapp_free_rooms_and_change_room_day_and_master(tmp_path: Path) -> None:
    lessons = [
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Математика", teacher_1="Иванова А.А.", room_1="101"),
        ScheduledLesson(day=0, global_slot=1, class_name="5Б", subject="Русский язык", teacher_1="Петрова Б.Б.", room_1="102"),
        ScheduledLesson(
            day=0,
            global_slot=2,
            class_name="5А",
            subject="Информ.",
            teacher_1="Смирнов Д.Д.",
            room_1="301",
            is_split=True,
            subject_2="Информ.",
            teacher_2="Волкова Е.Е.",
            room_2="302",
        ),
        ScheduledLesson(day=0, global_slot=2, class_name="5Б", subject="Ф/К", teacher_1="Козлов Г.Г.", room_1="СЗ1"),
    ]
    repo, app = await _init_stage08_app(tmp_path, lessons=lessons)
    admin_hdr = _admin_headers()
    student_hdr = _student_headers()
    mon_iso = _next_weekday_iso(0)

    # Non-admin denied
    with pytest.raises(web.HTTPForbidden):
        await _dispatch(app, "GET", "/api/admin/free-rooms?day=0&slot=1", headers=student_hdr)

    # Master scope free rooms for day=0, slot=1, subject=Химия, current_room=101
    r_fr = await _dispatch(
        app,
        "GET",
        "/api/admin/free-rooms?day=0&slot=1&subject=%D0%A5%D0%B8%D0%BC%D0%B8%D1%8F&current_room=101&exclude_room=104",
        headers=admin_hdr,
    )
    assert r_fr.status == 200
    fr_data = json.loads(r_fr.text)
    assert fr_data["ok"] is True
    assert [r["number"] for r in fr_data["preferred"]] == ["201"]
    regular_nums = {r["number"] for r in fr_data["regular"]}
    assert "103" in regular_nums
    assert "101" not in regular_nums  # occupied by 5А
    assert "102" not in regular_nums  # occupied by 5Б
    assert "104" not in regular_nums  # excluded

    # Busy room returns 400 (day scope)
    r_busy_day = await _dispatch(
        app,
        "POST",
        "/api/admin/schedule/change-room",
        headers=admin_hdr,
        json_body={
            "scope": "day",
            "date": mon_iso,
            "class_name": "5А",
            "global_slot": 1,
            "new_room_1": "102",
        },
    )
    assert r_busy_day.status == 400
    assert "занят" in json.loads(r_busy_day.text)["error"].lower()

    # Valid day scope room change creates DailyOverride
    r_day_ok = await _dispatch(
        app,
        "POST",
        "/api/admin/schedule/change-room",
        headers=admin_hdr,
        json_body={
            "scope": "day",
            "date": mon_iso,
            "class_name": "5А",
            "global_slot": 1,
            "new_room_1": "103",
            "reason": "Ремонт 101",
        },
    )
    assert r_day_ok.status == 200
    day_ok_json = json.loads(r_day_ok.text)
    assert day_ok_json["room_1"] == "103"

    ovs = await repo.get_daily_overrides(mon_iso, class_name="5А")
    assert len(ovs) == 1
    assert ovs[0].action == "replace"
    assert ovs[0].new_room_1 == "103"
    assert ovs[0].reason == "Ремонт 101"

    # Date scope free-rooms now sees 101 free and 103 busy
    r_fr_date = await _dispatch(
        app,
        "GET",
        f"/api/admin/free-rooms?date={mon_iso}&slot=1",
        headers=admin_hdr,
    )
    assert r_fr_date.status == 200
    date_reg_nums = {r["number"] for r in json.loads(r_fr_date.text)["regular"]}
    assert "101" in date_reg_nums
    assert "103" not in date_reg_nums

    # Master scope: busy room rejected with 400
    r_busy_master = await _dispatch(
        app,
        "POST",
        "/api/admin/schedule/change-room",
        headers=admin_hdr,
        json_body={
            "scope": "master",
            "day": 0,
            "class_name": "5А",
            "global_slot": 1,
            "new_room_1": "102",
        },
    )
    assert r_busy_master.status == 400

    # Master scope: valid update persists to master_schedule
    r_master_ok = await _dispatch(
        app,
        "POST",
        "/api/admin/schedule/change-room",
        headers=admin_hdr,
        json_body={
            "scope": "master",
            "day": 0,
            "class_name": "5А",
            "global_slot": 2,
            "new_room_1": "104",
            "new_room_2": "103",
        },
    )
    assert r_master_ok.status == 200
    master_5a = await repo.get_master_schedule(class_name="5А", day=0)
    slot2_les = next(l for l in master_5a if l.global_slot == 2)
    assert slot2_les.room_1 == "104"
    assert slot2_les.room_2 == "103"


# ---------------------------------------------------------------------------
# #17: Swap & Move (Domain + WebApp)
# ---------------------------------------------------------------------------


def test_master_swap_move_and_conflict_validation() -> None:
    cls_5a = SchoolClass(name="5А")
    rooms = [
        Room(number="101", floor=1, room_type="general"),
        Room(number="102", floor=1, room_type="general"),
        Room(number="103", floor=1, room_type="general"),
        Room(number="201", floor=2, room_type="chemistry"),
    ]
    teachers = [
        Teacher(name="Т_Мат", subjects=["Математика"], unavailable_slots=["1:2"]),
        Teacher(name="Т_Рус", subjects=["Русский язык"]),
        Teacher(name="Т_Ист", subjects=["История"]),
        Teacher(name="Т_Хим", subjects=["Химия"]),
        Teacher(name="Т_Био", subjects=["Биология"]),
    ]
    lessons = [
        # 5A day 0: slots 1, 2, 3
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Математика", teacher_1="Т_Мат", room_1="101"),
        ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Русский язык", teacher_1="Т_Рус", room_1="102"),
        ScheduledLesson(day=0, global_slot=3, class_name="5А", subject="Химия", teacher_1="Т_Хим", room_1="201"),
        # 5A day 1: slots 1, 2 (slot 3 is empty -> move target)
        ScheduledLesson(day=1, global_slot=1, class_name="5А", subject="История", teacher_1="Т_Ист", room_1="103"),
        ScheduledLesson(day=1, global_slot=2, class_name="5А", subject="Биология", teacher_1="Т_Био", room_1="101"),
        # 5B occupies Т_Рус at day 0 slot 3, and room 201 at day 1 slot 1
        ScheduledLesson(day=0, global_slot=3, class_name="5Б", subject="Русский язык", teacher_1="Т_Рус", room_1="102"),
        ScheduledLesson(day=1, global_slot=1, class_name="5Б", subject="Химия", teacher_1="Т_Хим", room_1="201"),
    ]

    # 1. Valid same-day swap: day 0 slot 1 (Т_Мат) <-> day 0 slot 2 (Т_Рус)
    ok_same, prep_same, errs_same = validate_and_prepare_master_swap(
        "5А", 0, 1, 0, 2, lessons, rooms, teachers, cls_5a
    )
    assert ok_same is True, errs_same
    assert prep_same["kind"] == "swap"

    # 2. Valid cross-day swap: day 0 slot 1 (Т_Мат) <-> day 1 slot 1 (Т_Ист)
    ok_cross, prep_cross, errs_cross = validate_and_prepare_master_swap(
        "5А", 0, 1, 1, 1, lessons, rooms, teachers, cls_5a
    )
    assert ok_cross is True, errs_cross
    assert prep_cross["kind"] == "swap"

    # 3. Valid move to empty slot: day 0 slot 3 (Химия) -> day 1 slot 3 (empty)
    ok_move, prep_move, errs_move = validate_and_prepare_master_swap(
        "5А", 0, 3, 1, 3, lessons, rooms, teachers, cls_5a
    )
    assert ok_move is True, errs_move
    assert prep_move["kind"] == "move"

    # 4. Teacher busy at destination: swapping day 0 slot 2 (Т_Рус) with day 0 slot 3 fails (Т_Рус busy in 5Б at 0:3)
    ok_busy, _, errs_busy = validate_and_prepare_master_swap(
        "5А", 0, 2, 0, 3, lessons, rooms, teachers, cls_5a
    )
    assert ok_busy is False
    assert any("занят" in e for e in errs_busy)

    # 5. Teacher unavailable_slots: Т_Мат has unavailable_slots=["1:2"] -> swapping (0,1) <-> (1,2) fails
    ok_unavail, _, errs_unavail = validate_and_prepare_master_swap(
        "5А", 0, 1, 1, 2, lessons, rooms, teachers, cls_5a
    )
    assert ok_unavail is False
    assert any("недоступен" in e for e in errs_unavail)

    # 6. Shift-1 slot-1 start rule: moving (0, 1) to empty (1, 3) leaves day 0 starting at slot 2
    ok_start, _, errs_start = validate_and_prepare_master_swap(
        "5А", 0, 1, 1, 3, lessons, rooms, teachers, cls_5a
    )
    assert ok_start is False
    assert any("1-го урока" in e or "окно" in e for e in errs_start)

    # 7. Gap rule: moving (0, 3) to empty (1, 4) creates a gap at (1, 3)
    ok_gap, _, errs_gap = validate_and_prepare_master_swap(
        "5А", 0, 3, 1, 4, lessons, rooms, teachers, cls_5a
    )
    assert ok_gap is False
    assert any("окно" in e for e in errs_gap)

    # 8. Specialized room shortage: swapping (0, 3) Химия with (1, 1) fails (201 busy by 5Б at day 1 slot 1)
    ok_room, _, errs_room = validate_and_prepare_master_swap(
        "5А", 0, 3, 1, 1, lessons, rooms, teachers, cls_5a
    )
    assert ok_room is False
    assert any("спецкабинета" in e for e in errs_room)

    # 9. compute_valid_swap_targets summarizes valid/invalid consistently
    targets = compute_valid_swap_targets("5А", 0, 3, lessons, rooms, teachers, cls_5a, scope="master")
    valid_pairs = {(t["day"], t["slot"]): t["kind"] for t in targets["valid"]}
    invalid_map = {(t["day"], t["slot"]): t["reason"] for t in targets["invalid"]}
    assert valid_pairs[(1, 3)] == "move"
    assert (0, 2) in invalid_map
    assert (1, 1) in invalid_map
    assert (1, 4) in invalid_map


def test_day_swap_enforces_teacher_unavailable_slots() -> None:
    rooms = [
        Room(number="101", floor=1, room_type="general"),
        Room(number="102", floor=1, room_type="general"),
    ]
    teachers = [
        Teacher(name="Иванова А.А.", subjects=["Математика"], unavailable_slots=["0:2"]),
        Teacher(name="Петрова Б.Б.", subjects=["Русский язык"]),
    ]
    day_lessons = [
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Математика", teacher_1="Иванова А.А.", room_1="101"),
        ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Русский язык", teacher_1="Петрова Б.Б.", room_1="102"),
    ]
    ok, ovs, msgs = validate_and_build_swap("2026-09-07", "5А", 1, 2, day_lessons, rooms, teachers=teachers)
    assert ok is False
    assert ovs == []
    assert any("недоступен" in m for m in msgs)


@pytest.mark.asyncio
async def test_webapp_swap_endpoints_master_and_day(tmp_path: Path) -> None:
    teachers = [
        Teacher(name="Иванова А.А.", subjects=["Математика"], home_room="101", unavailable_slots=["0:2"]),
        Teacher(name="Петрова Б.Б.", subjects=["Русский язык"], home_room="102"),
        Teacher(name="Орлов Ж.Ж.", subjects=["История"], home_room="103"),
    ]
    lessons = [
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Математика", teacher_1="Иванова А.А.", room_1="101"),
        ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Русский язык", teacher_1="Петрова Б.Б.", room_1="102"),
        ScheduledLesson(day=0, global_slot=3, class_name="5А", subject="История", teacher_1="Орлов Ж.Ж.", room_1="103"),
        ScheduledLesson(day=1, global_slot=1, class_name="5А", subject="Русский язык", teacher_1="Петрова Б.Б.", room_1="102"),
    ]
    repo, app = await _init_stage08_app(tmp_path, teachers=teachers, lessons=lessons)
    admin_hdr = _admin_headers()
    mon_iso = _next_weekday_iso(0)

    # Swap targets (master scope)
    r_targets = await _dispatch(
        app,
        "GET",
        "/api/admin/schedule/swap-targets?class_name=5%D0%90&day=0&slot=3&scope=master",
        headers=admin_hdr,
    )
    assert r_targets.status == 200
    t_json = json.loads(r_targets.text)
    assert any(v["day"] == 1 and v["slot"] == 2 and v["kind"] == "move" for v in t_json["valid"])

    # Swap targets (day scope) marks (0, 1) invalid for (0, 2) because Иванова is unavailable at 0:2
    r_day_targets = await _dispatch(
        app,
        "GET",
        f"/api/admin/schedule/swap-targets?class_name=5%D0%90&date={mon_iso}&slot=1&scope=day",
        headers=admin_hdr,
    )
    assert r_day_targets.status == 200
    dt_json = json.loads(r_day_targets.text)
    assert any(inv["slot"] == 2 and "недоступен" in inv["reason"] for inv in dt_json["invalid"])
    assert any(v["slot"] == 3 and v["kind"] == "swap" for v in dt_json["valid"])

    # POST /api/admin/day/swap rejects unavailable slot 0:2
    r_day_swap_bad = await _dispatch(
        app,
        "POST",
        "/api/admin/day/swap",
        headers=admin_hdr,
        json_body={"date_str": mon_iso, "class_name": "5А", "slot_a": 1, "slot_b": 2},
    )
    assert r_day_swap_bad.status == 400

    # POST /api/admin/day/swap succeeds for 2 <-> 3
    r_day_swap_ok = await _dispatch(
        app,
        "POST",
        "/api/admin/day/swap",
        headers=admin_hdr,
        json_body={"date_str": mon_iso, "class_name": "5А", "slot_a": 2, "slot_b": 3},
    )
    assert r_day_swap_ok.status == 200
    ovs = await repo.get_daily_overrides(mon_iso, class_name="5А")
    assert len(ovs) == 2

    # POST /api/admin/master/swap moves (0, 3) -> (1, 2)
    r_master_move = await _dispatch(
        app,
        "POST",
        "/api/admin/master/swap",
        headers=admin_hdr,
        json_body={"class_name": "5А", "day_a": 0, "slot_a": 3, "day_b": 1, "slot_b": 2},
    )
    assert r_master_move.status == 200
    assert json.loads(r_master_move.text)["kind"] == "move"

    tue_lessons = await repo.get_master_schedule(class_name="5А", day=1)
    assert sorted((l.global_slot, l.subject) for l in tue_lessons) == [
        (1, "Русский язык"),
        (2, "История"),
    ]


def test_master_swap_enforces_teacher_max_hours_per_day() -> None:
    cls_5a = SchoolClass(name="5А")
    rooms = [
        Room(number="101", floor=1, room_type="general"),
        Room(number="102", floor=1, room_type="general"),
        Room(number="103", floor=1, room_type="general"),
        Room(number="104", floor=1, room_type="general"),
    ]
    teachers = [
        Teacher(name="Т_Лим", subjects=["Математика"], max_hours_per_day=2),
        Teacher(name="Т_А", subjects=["Русский язык"], max_hours_per_day=4),
        Teacher(name="Т_Б", subjects=["История"], max_hours_per_day=4),
    ]
    lessons = [
        # 5A day 0: slots 1, 2 (Т_Лим has 2 lessons on day 0: 5A:2 and 5Б:3)
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Русский язык", teacher_1="Т_А", room_1="101"),
        ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Математика", teacher_1="Т_Лим", room_1="102"),
        ScheduledLesson(day=0, global_slot=3, class_name="5Б", subject="Математика", teacher_1="Т_Лим", room_1="104"),
        # 5A day 1: slot 1 (slot 2 empty), and Т_Лим already has 2 lessons on day 1 (5Б:3 and 5Б:4)
        ScheduledLesson(day=1, global_slot=1, class_name="5А", subject="История", teacher_1="Т_Б", room_1="103"),
        ScheduledLesson(day=1, global_slot=3, class_name="5Б", subject="Математика", teacher_1="Т_Лим", room_1="104"),
        ScheduledLesson(day=1, global_slot=4, class_name="5Б", subject="Математика", teacher_1="Т_Лим", room_1="104"),
    ]

    # 1. Cross-day move onto day 1 pushes Т_Лим to 3 > max_hours_per_day=2 -> blocked
    ok_move, _, errs_move = validate_and_prepare_master_swap(
        "5А", 0, 2, 1, 2, lessons, rooms, teachers, cls_5a
    )
    assert ok_move is False
    assert any("превышен лимит уроков в день" in e for e in errs_move)

    # 2. Cross-day swap with Т_Б on day 1 also pushes Т_Лим to 3 > 2 -> blocked
    ok_swap, _, errs_swap = validate_and_prepare_master_swap(
        "5А", 0, 2, 1, 1, lessons, rooms, teachers, cls_5a
    )
    assert ok_swap is False
    assert any("превышен лимит уроков в день" in e for e in errs_swap)

    # compute_valid_swap_targets marks (1, 1) and (1, 2) invalid with max_hours_per_day reason
    targets = compute_valid_swap_targets("5А", 0, 2, lessons, rooms, teachers, cls_5a, scope="master")
    inv_reasons = {(t["day"], t["slot"]): t["reason"] for t in targets["invalid"]}
    assert "превышен лимит уроков в день" in inv_reasons[(1, 1)]
    assert "превышен лимит уроков в день" in inv_reasons[(1, 2)]

    # 3. Same-day swap (day 0 slot 1 <-> day 0 slot 2) does not increase daily hours -> allowed
    ok_same, prep_same, errs_same = validate_and_prepare_master_swap(
        "5А", 0, 1, 0, 2, lessons, rooms, teachers, cls_5a
    )
    assert ok_same is True, errs_same
    assert prep_same["kind"] == "swap"

    # 4. Cross-day swap with same teacher on day 1 (2 lessons on day 0, 2 lessons on day 1, net 0 change) -> allowed
    same_teacher_lessons = [
        l if not (l.class_name == "5А" and l.day == 1 and l.global_slot == 1)
        else ScheduledLesson(day=1, global_slot=1, class_name="5А", subject="Математика", teacher_1="Т_Лим", room_1="103")
        for l in lessons
        if not (l.class_name == "5Б" and l.day == 1 and l.global_slot == 4)
    ]
    ok_neutral, prep_neutral, errs_neutral = validate_and_prepare_master_swap(
        "5А", 0, 2, 1, 1, same_teacher_lessons, rooms, teachers, cls_5a
    )
    assert ok_neutral is True, errs_neutral
    assert prep_neutral["kind"] == "swap"

    # 5. Cross-day move succeeds when max_hours_per_day has sufficient headroom (3 >= 3)
    relaxed_teachers = [
        Teacher(name="Т_Лим", subjects=["Математика"], max_hours_per_day=3),
        teachers[1],
        teachers[2],
    ]
    ok_headroom, prep_headroom, errs_headroom = validate_and_prepare_master_swap(
        "5А", 0, 2, 1, 2, lessons, rooms, relaxed_teachers, cls_5a
    )
    assert ok_headroom is True, errs_headroom
    assert prep_headroom["kind"] == "move"


# ---------------------------------------------------------------------------
# #18: Custom Bell Presets & Date Resolution
# ---------------------------------------------------------------------------


def test_bells_custom_builder_and_presets() -> None:
    builtins = get_builtin_bell_presets()
    assert [b["id"] for b in builtins] == [
        "builtin_mon",
        "builtin_regular",
        "builtin_short_30",
        "builtin_short_35",
    ]
    assert all(b["is_builtin"] is True for b in builtins)

    custom = build_custom_bells(
        lesson_minutes=45,
        break_minutes=15,
        start_hhmm="08:30",
        shift2_start_hhmm="14:00",
        include_slot0=True,
    )
    assert custom[0].global_slot == 0
    assert custom[0].start == "08:30"
    assert custom[0].end == "09:15"
    bmap = preset_slots_to_bells_map(custom)
    assert isinstance(bmap[1], BellSlot)
    assert bmap[1].start == "09:30"
    assert bmap[1].end == "10:15"
    assert bmap[7].shift1_lesson == 7
    assert bmap[7].shift2_lesson == 0


@pytest.mark.asyncio
async def test_repository_bell_presets_crud_and_resolution_priority(tmp_path: Path) -> None:
    repo = SchoolRepository(tmp_path / "bells.db")
    await repo.init_db()

    # Builtin cannot be overwritten or deleted
    with pytest.raises(ValueError):
        await repo.save_bell_preset(
            BellPreset(
                id="builtin_mon",
                name="Hack",
                slots=[BellPresetSlot(global_slot=1, start="08:00", end="08:40", shift1_lesson=1)],
            )
        )
    assert await repo.delete_bell_preset("builtin_regular") is False

    custom_default = BellPreset(
        id="custom_def",
        name="Стандарт 42",
        slots=[
            BellPresetSlot(global_slot=1, start="08:15", end="08:57", shift1_lesson=1),
            BellPresetSlot(global_slot=2, start="09:05", end="09:47", shift1_lesson=2),
        ],
    )
    custom_daily = BellPreset(
        id="custom_day",
        name="Особый день",
        slots=[
            BellPresetSlot(global_slot=1, start="09:00", end="09:30", shift1_lesson=1),
            BellPresetSlot(global_slot=2, start="09:40", end="10:10", shift1_lesson=2),
        ],
    )
    await repo.save_bell_preset(custom_default)
    await repo.save_bell_preset(custom_daily)

    # 1. Builtin fallback (Tuesday without defaults/shortened/daily)
    tue_iso = _next_weekday_iso(1)
    b_builtin, pid_builtin = await repo.resolve_bells_for_date(tue_iso, 1, None)
    assert pid_builtin == "builtin_regular"
    assert b_builtin[1].time_range == get_day_bells(1)[1].time_range

    # 2. Default > builtin
    await repo.set_default_bell_preset("regular", "custom_def")
    b_def, pid_def = await repo.resolve_bells_for_date(tue_iso, 1, None)
    assert pid_def == "custom_def"
    assert b_def[1].time_range == "08:15–08:57"

    # 3. Shortened > default
    shortened = ShortenedDayConfig(date_str=tue_iso, lesson_minutes=30, max_lessons=4, break_minutes=10)
    b_short, pid_short = await repo.resolve_bells_for_date(tue_iso, 1, shortened)
    assert pid_short == "builtin_short_custom"
    assert b_short[1].time_range == "08:00–08:30"

    # 4. Daily > shortened > default > builtin
    await repo.set_daily_bell_preset(tue_iso, "custom_day")
    b_daily, pid_daily = await repo.resolve_bells_for_date(tue_iso, 1, shortened)
    assert pid_daily == "custom_day"
    assert b_daily[1].time_range == "09:00–09:30"

    # Deleting custom_day clears daily assignment and falls back to shortened
    assert await repo.delete_bell_preset("custom_day") is True
    assert await repo.get_daily_bell_preset_id(tue_iso) is None
    b_after_del, pid_after_del = await repo.resolve_bells_for_date(tue_iso, 1, shortened)
    assert pid_after_del == "builtin_short_custom"
    assert b_after_del[1].time_range == "08:00–08:30"


@pytest.mark.asyncio
async def test_webapp_bells_api_and_schedule_propagation(tmp_path: Path) -> None:
    lessons = [
        ScheduledLesson(day=1, global_slot=1, class_name="5А", subject="Математика", teacher_1="Иванова А.А.", room_1="101"),
        ScheduledLesson(day=1, global_slot=2, class_name="5А", subject="Русский язык", teacher_1="Петрова Б.Б.", room_1="102"),
    ]
    _, app = await _init_stage08_app(tmp_path, lessons=lessons)
    admin_hdr = _admin_headers()
    tue_iso = _next_weekday_iso(1)

    # Create preset with mode="generate"
    r_gen = await _dispatch(
        app,
        "POST",
        "/api/admin/bells/preset",
        headers=admin_hdr,
        json_body={
            "mode": "generate",
            "name": "35 минут",
            "lesson_minutes": 35,
            "break_minutes": 5,
            "start_hhmm": "08:10",
            "shift2_start_hhmm": "13:00",
        },
    )
    assert r_gen.status == 200
    gen_preset = json.loads(r_gen.text)["preset"]
    gen_id = gen_preset["id"]
    assert gen_preset["slots"][0]["start"] == "08:10"
    assert gen_preset["slots"][0]["end"] == "08:45"

    # Create preset with explicit slots
    r_exp = await _dispatch(
        app,
        "POST",
        "/api/admin/bells/preset",
        headers=admin_hdr,
        json_body={
            "name": "Явный звонок",
            "slots": [
                {"global_slot": 1, "start": "09:15", "end": "09:50", "shift1_lesson": 1},
                {"global_slot": 2, "start": "10:00", "end": "10:35", "shift1_lesson": 2},
            ],
        },
    )
    assert r_exp.status == 200
    exp_id = json.loads(r_exp.text)["preset"]["id"]

    # Set default for regular days and per-date override
    r_def = await _dispatch(
        app,
        "POST",
        "/api/admin/bells/default",
        headers=admin_hdr,
        json_body={"kind": "regular", "preset_id": gen_id},
    )
    assert r_def.status == 200
    assert json.loads(r_def.text)["defaults"]["regular"] == gen_id

    r_date = await _dispatch(
        app,
        "POST",
        "/api/admin/bells/date",
        headers=admin_hdr,
        json_body={"date": tue_iso, "preset_id": exp_id},
    )
    assert r_date.status == 200

    # GET /api/bells preserves legacy keys and adds Stage 08 keys
    r_bells = await _dispatch(app, "GET", f"/api/bells?date={tue_iso}")
    assert r_bells.status == 200
    bells_json = json.loads(r_bells.text)
    for legacy_key in ("monday", "regular", "shortened", "shortened_bells", "canteen", "calendar", "official_canteen"):
        assert legacy_key in bells_json
    assert bells_json["active_preset_id"] == exp_id
    assert bells_json["defaults"]["regular"] == gen_id
    assert bells_json["daily_presets"][tue_iso] == exp_id
    assert any(p["id"] == exp_id for p in bells_json["presets"])

    # Propagation to /api/schedule/class?name=5А&date=... and /api/admin/day?date=...
    r_cls = await _dispatch(app, "GET", f"/api/schedule/class?name=5%D0%90&date={tue_iso}")
    assert r_cls.status == 200
    tue_day = next(d for d in json.loads(r_cls.text)["days"] if d["day"] == 1)
    assert [l["time"] for l in tue_day["lessons"]] == ["09:15–09:50", "10:00–10:35"]

    r_adm_day = await _dispatch(app, "GET", f"/api/admin/day?date={tue_iso}", headers=admin_hdr)
    assert r_adm_day.status == 200
    assert [l["time"] for l in json.loads(r_adm_day.text)["lessons"]] == ["09:15–09:50", "10:00–10:35"]

    # Delete custom preset vs builtin preset
    r_del_builtin = await _dispatch(
        app,
        "POST",
        "/api/admin/bells/preset/delete",
        headers=admin_hdr,
        json_body={"id": "builtin_mon"},
    )
    assert r_del_builtin.status == 400

    r_del_custom = await _dispatch(
        app,
        "POST",
        "/api/admin/bells/preset/delete",
        headers=admin_hdr,
        json_body={"id": exp_id},
    )
    assert r_del_custom.status == 200


# ---------------------------------------------------------------------------
# #19: Calendar Activity & Meta
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_calendar_activity_and_meta(tmp_path: Path) -> None:
    lessons = [
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Математика", teacher_1="Иванова А.А.", room_1="101"),
    ]
    repo, app = await _init_stage08_app(tmp_path, lessons=lessons)
    admin_hdr = _admin_headers()

    d_ov = _next_weekday_iso(0)
    d_abs = _next_weekday_iso(1)
    d_sh = _next_weekday_iso(2)
    d_bell = _next_weekday_iso(3)

    await repo.save_daily_override(
        DailyOverride(
            date_str=d_ov,
            class_name="5А",
            day=0,
            global_slot=1,
            action="replace",
            subject="Алгебра",
            new_teacher_1="Иванова А.А.",
            new_room_1="102",
        )
    )
    await repo.add_teacher_absence(d_abs, "Иванова А.А.")
    await repo.set_shortened_day(ShortenedDayConfig(date_str=d_sh, lesson_minutes=30, max_lessons=4, break_minutes=10))
    await repo.set_daily_bell_preset(d_bell, "builtin_short_30")

    activity = await repo.list_dates_with_day_activity()
    assert activity[d_ov] == ["overrides"]
    assert activity[d_abs] == ["absences"]
    assert activity[d_sh] == ["shortened"]
    assert activity[d_bell] == ["bells"]

    r_boot = await _dispatch(app, "GET", "/api/bootstrap", headers=admin_hdr)
    assert r_boot.status == 200
    boot = json.loads(r_boot.text)
    assert boot["day_activity"] == activity
    assert len(boot["calendar_meta"]["periods"]) >= 8
    assert any(
        isinstance(item, dict) and item.get("date") == "2026-11-07"
        for item in boot["calendar_meta"]["compensation_days"]
    )

    r_day = await _dispatch(app, "GET", f"/api/admin/day?date={d_ov}", headers=admin_hdr)
    assert r_day.status == 200
    day_json = json.loads(r_day.text)
    assert day_json["day_activity"] == activity
    assert day_json["calendar_meta"] == boot["calendar_meta"]


# ---------------------------------------------------------------------------
# #21: KTP (Parsing, Calendar Distribution, Excel, WebApp API, Class Enrichment)
# ---------------------------------------------------------------------------


def test_ktp_parsing_distribution_and_excel() -> None:
    # 1. parse_ktp_text
    text_topics = parse_ktp_text(
        "1. Натуральные числа; 2 ч; §1\n2) Отрезок | §2\nПлоскость\n",
        "5А",
        "Математика",
    )
    assert [(t.order_idx, t.topic, t.hours, t.homework) for t in text_topics] == [
        (1, "Натуральные числа", 2, "§1"),
        (2, "Отрезок", 1, "§2"),
        (3, "Плоскость", 1, ""),
    ]

    # 2. parse_ktp_upload: .txt, .csv (CP1251 ';'), .xlsx
    txt_topics, txt_warn = parse_ktp_upload("plan.txt", "1. Дроби; 2; №10\n".encode("utf-8"), default_class="5А", default_subject="Математика")
    assert txt_warn == []
    assert len(txt_topics) == 1 and txt_topics[0].hours == 2

    csv_body = "Класс;Предмет;№;Тема урока;Часы;ДЗ\n5А;Математика;1;Деление;2;§5\n5А;Математика;2;Умножение;1;§6\n"
    csv_topics, _ = parse_ktp_upload("ktp.csv", csv_body.encode("cp1251"))
    assert len(csv_topics) == 2
    assert csv_topics[0].topic == "Деление"
    assert csv_topics[0].hours == 2

    tpl_bytes = generate_ktp_template_workbook()
    wb_tpl = load_workbook(io.BytesIO(tpl_bytes))
    assert wb_tpl.active is not None
    assert wb_tpl.active.max_row == 4
    wb_tpl.close()

    xlsx_topics, xlsx_warn = parse_ktp_upload("template.xlsx", tpl_bytes)
    assert xlsx_warn == []
    assert len(xlsx_topics) == 3
    assert sum(t.hours for t in xlsx_topics) == 5

    # 3. distribute_ktp_topics across 2026-10-26..2026-11-09:
    # - 2026-10-26..2026-11-03 is autumn holiday (skipped)
    # - 2026-11-04 is public holiday (skipped)
    # - 2026-11-05 (Thu) & 2026-11-06 (Fri) are regular school days (no Math here)
    # - 2026-11-07 (Sat) compensates Monday (weekday 0) -> Math scheduled!
    # - 2026-11-09 (Mon, weekday 0) -> Math scheduled unless cancelled via DailyOverride
    master_lessons = [
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Математика", teacher_1="Иванова А.А.", room_1="101"),
        ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Математика", teacher_1="Иванова А.А.", room_1="101"),
    ]
    topics = [
        KtpTopic(class_name="5А", subject="Математика", order_idx=1, topic="Длинная тема", hours=2, homework="§1"),
        KtpTopic(class_name="5А", subject="Математика", order_idx=2, topic="Финальная тема", hours=2, homework="§2"),
    ]
    overrides = [
        DailyOverride(
            date_str="2026-11-09",
            class_name="5А",
            day=0,
            global_slot=2,
            action="cancel",
            reason="Мероприятие",
        )
    ]
    dist = distribute_ktp_topics(
        "5А",
        "Математика",
        topics,
        master_lessons,
        start_date="2026-10-26",
        end_date="2026-11-09",
        daily_overrides=overrides,
    )
    # Available slots: 2026-11-07 (slots 1, 2) + 2026-11-09 (slot 1; slot 2 cancelled) = 3 slots; total_topic_hours = 4 -> overflow 1
    assert dist["total_available_slots"] == 3
    assert dist["total_topic_hours"] == 4
    assert dist["overflow_hours"] == 1
    assert [(s["date"], s["global_slot"], s["hour_part"]) for s in dist["scheduled"]] == [
        ("2026-11-07", 1, "1/2"),
        ("2026-11-07", 2, "2/2"),
        ("2026-11-09", 1, "1/2"),
    ]
    assert dist["unplaced"] == [{"order_idx": 2, "topic": "Финальная тема", "hours": 1, "homework": "§2"}]

    # 4. export_ktp_workbook creates main sheet + "Нераспределённые" sheet on overflow
    exp_bytes = export_ktp_workbook(dist)
    wb_exp = load_workbook(io.BytesIO(exp_bytes))
    assert "КТП" in wb_exp.sheetnames
    assert "Нераспределённые" in wb_exp.sheetnames
    wb_exp.close()


@pytest.mark.asyncio
async def test_webapp_ktp_api_and_class_schedule_enrichment(tmp_path: Path) -> None:
    lessons = [
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Математика", teacher_1="Иванова А.А.", room_1="101"),
        ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Русский язык", teacher_1="Петрова Б.Б.", room_1="102"),
    ]
    _, app = await _init_stage08_app(tmp_path, lessons=lessons)
    admin_hdr = _admin_headers()

    # 1. Import via JSON text
    r_imp_json = await _dispatch(
        app,
        "POST",
        "/api/admin/ktp/import",
        headers=admin_hdr,
        json_body={
            "class_name": "5А",
            "subject": "Математика",
            "text": "Вводный урок; 1; §0\nНатуральные числа; 2; §1\n",
        },
    )
    assert r_imp_json.status == 200
    assert json.loads(r_imp_json.text)["imported_count"] == 2

    # 2. Import via multipart .xlsx (replaces with 3 sample rows from template)
    wb = Workbook()
    ws = wb.active
    ws.append(["Класс", "Предмет", "№", "Тема урока", "Часы", "ДЗ"])
    ws.append(["5А", "Математика", 1, "Первая тема 5А", 1, "§1"])
    ws.append(["5А", "Математика", 2, "Вторая тема 5А", 2, "§2"])
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()

    async with TestClient(TestServer(app)) as client:
        form = aiohttp.FormData()
        form.add_field("class_name", "5А")
        form.add_field("subject", "Математика")
        form.add_field(
            "file",
            buf.getvalue(),
            filename="ktp_5a.xlsx",
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        r_mp = await client.post("/api/admin/ktp/import", headers=admin_hdr, data=form)
        assert r_mp.status == 200
        mp_json = await r_mp.json()
        assert mp_json["imported_count"] == 2

    # 3. GET /api/admin/ktp summary and distribution
    r_ktp = await _dispatch(
        app,
        "GET",
        "/api/admin/ktp?class_name=5%D0%90&subject=%D0%9C%D0%B0%D1%82%D0%B5%D0%BC%D0%B0%D1%82%D0%B8%D0%BA%D0%B0&start_date=2026-09-01&end_date=2026-09-14",
        headers=admin_hdr,
    )
    assert r_ktp.status == 200
    ktp_json = json.loads(r_ktp.text)
    assert ktp_json["summary"][0]["topics_count"] == 2
    assert ktp_json["summary"][0]["total_hours"] == 3
    scheduled_entries = ktp_json["distribution"]["scheduled"]
    # First Monday in Sep 2026 is 2026-09-07 -> Первая тема 5А, then 2026-09-14 -> Вторая тема 5А (1/2)
    assert scheduled_entries[0]["date"] == "2026-09-07"
    assert scheduled_entries[0]["topic"] == "Первая тема 5А"
    assert scheduled_entries[1]["date"] == "2026-09-14"
    assert scheduled_entries[1]["topic"] == "Вторая тема 5А"
    assert scheduled_entries[1]["hour_part"] == "1/2"

    # 4. /api/schedule/class?name=5А&date=2026-09-14 enriches lesson with KTP topic
    r_cls = await _dispatch(app, "GET", "/api/schedule/class?name=5%D0%90&date=2026-09-14")
    assert r_cls.status == 200
    mon_lessons = next(d for d in json.loads(r_cls.text)["days"] if d["day"] == 0)["lessons"]
    math_les = next(l for l in mon_lessons if l["subject"] == "Математика")
    assert math_les["topic"] == "Вторая тема 5А"
    assert math_les["topic_part"] == "1/2"
    assert math_les["homework"] == "§2"

    # 5. Template & Export .xlsx endpoints
    r_tpl = await _dispatch(app, "GET", "/api/admin/ktp/template.xlsx", headers=admin_hdr)
    assert r_tpl.status == 200
    assert "ktp_template.xlsx" in r_tpl.headers.get("Content-Disposition", "")
    wb_t = load_workbook(io.BytesIO(r_tpl.body))
    assert wb_t.active is not None and wb_t.active.max_row == 4
    wb_t.close()

    r_exp = await _dispatch(
        app,
        "GET",
        "/api/admin/ktp/export.xlsx?class_name=5%D0%90&subject=%D0%9C%D0%B0%D1%82%D0%B5%D0%BC%D0%B0%D1%82%D0%B8%D0%BA%D0%B0",
        headers=admin_hdr,
    )
    assert r_exp.status == 200
    wb_e = load_workbook(io.BytesIO(r_exp.body))
    assert "КТП" in wb_e.sheetnames
    wb_e.close()

    # 6. Delete KTP
    r_del = await _dispatch(
        app,
        "POST",
        "/api/admin/ktp/delete",
        headers=admin_hdr,
        json_body={"class_name": "5А", "subject": "Математика"},
    )
    assert r_del.status == 200
    assert json.loads(r_del.text)["deleted"] == 2


# ---------------------------------------------------------------------------
# Frontend Stage 08 JS Syntax & Markers
# ---------------------------------------------------------------------------


def test_frontend_stage08_js_syntax_and_markers(tmp_path: Path) -> None:
    static_dir = Path("src/webapp/static")
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")
    css_text = (static_dir / "css" / "app.css").read_text(encoding="utf-8")
    js_paths = sorted((static_dir / "js").glob("0*.js"), key=lambda p: p.name)
    assert len(js_paths) >= 6

    node_bin = shutil.which("node")
    assert node_bin is not None, "Node.js binary is required for JS syntax verification"

    js_parts: list[str] = []
    for js_path in js_paths:
        proc = subprocess.run([node_bin, "--check", str(js_path)], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, f"{js_path.name}: {proc.stderr}"
        js_parts.append(js_path.read_text(encoding="utf-8"))

    js_bundle = "\n;\n".join(js_parts)
    bundle_file = tmp_path / "stage08.bundle.js"
    bundle_file.write_text(js_bundle, encoding="utf-8")
    bundle_proc = subprocess.run([node_bin, "--check", str(bundle_file)], capture_output=True, text=True, check=False)
    assert bundle_proc.returncode == 0, f"bundle: {bundle_proc.stderr}"

    combined = f"{index_html}\n{css_text}\n{js_bundle}"
    assert "<iframe" not in combined.lower()

    required_markers = (
        'id="calPickerTrigger"',
        'id="customCalPopup"',
        'id="calMonthSelect"',
        'id="calYearSelect"',
        'id="ktpCard"',
        'id="bellPresetsPanel"',
        "data-pick-free-room",
        "toggleEditMode",
        "data-swap-cell",
    )
    for marker in required_markers:
        assert marker in combined, f"Missing Stage 08 UI marker: {marker}"

    assert re.search(r"^function\s+syncTeacherDraftFromForm\s*\(", js_bundle, re.MULTILINE) is not None
    assert re.search(r"^function\s+renderDayRuleChipsHtml\s*\(", js_bundle, re.MULTILINE) is not None


@pytest.mark.asyncio
async def test_webapp_teacher_schedule_split_and_date_fields(tmp_path: Path) -> None:
    lessons = [
        ScheduledLesson(
            day=0,
            global_slot=1,
            class_name="5А",
            subject="Информ.",
            teacher_1="Смирнов Д.Д.",
            room_1="301",
            is_split=True,
            subject_2="Информ.",
            teacher_2="Волкова Е.Е.",
            room_2="302",
        ),
        ScheduledLesson(
            day=0,
            global_slot=2,
            class_name="5А",
            subject="Математика",
            teacher_1="Иванова А.А.",
            room_1="101",
        ),
    ]
    _, app = await _init_stage08_app(tmp_path, lessons=lessons)
    mon_iso = _next_weekday_iso(0)

    # 1. Weekly teacher schedule for subgroup 2
    r_sub2 = await _dispatch(app, "GET", f"/api/schedule/teacher?name={quote('Волкова Е.Е.')}")
    assert r_sub2.status == 200
    d_sub2 = json.loads(r_sub2.text)
    assert d_sub2["date"] is None
    assert d_sub2["effective_day"] is None
    mon_sub2 = next(d for d in d_sub2["days"] if d["day"] == 0)["lessons"]
    assert len(mon_sub2) == 1
    assert mon_sub2[0]["global_slot"] == 1
    assert mon_sub2[0]["is_split"] is True
    assert mon_sub2[0]["group"] == 2
    assert mon_sub2[0]["room"] == "302"
    assert mon_sub2[0]["room_1"] == "301"
    assert mon_sub2[0]["room_2"] == "302"

    # 2. Dated teacher schedule for subgroup 1
    r_sub1 = await _dispatch(
        app,
        "GET",
        f"/api/schedule/teacher?name={quote('Смирнов Д.Д.')}&date={mon_iso}",
    )
    assert r_sub1.status == 200
    d_sub1 = json.loads(r_sub1.text)
    assert d_sub1["date"] == mon_iso
    assert d_sub1["effective_day"] == 0
    mon_sub1 = next(d for d in d_sub1["days"] if d["day"] == 0)["lessons"]
    assert mon_sub1[0]["global_slot"] == 1
    assert mon_sub1[0]["is_split"] is True
    assert mon_sub1[0]["group"] == 1
    assert mon_sub1[0]["room"] == "301"
    assert mon_sub1[0]["room_1"] == "301"
    assert mon_sub1[0]["room_2"] == "302"

    # 3. Non-split teacher lesson omits room_2 and has group=None
    r_plain = await _dispatch(app, "GET", f"/api/schedule/teacher?name={quote('Иванова А.А.')}")
    assert r_plain.status == 200
    d_plain = json.loads(r_plain.text)
    mon_plain = next(d for d in d_plain["days"] if d["day"] == 0)["lessons"]
    assert mon_plain[0]["global_slot"] == 2
    assert mon_plain[0]["is_split"] is False
    assert mon_plain[0]["room_1"] == "101"
    assert mon_plain[0]["room_2"] == ""
    assert mon_plain[0]["group"] is None


def test_frontend_stage08_runtime_vm() -> None:
    node_bin = shutil.which("node")
    assert node_bin is not None, "Node.js binary is required for JS runtime verification"

    js_paths = sorted(Path("src/webapp/static/js").glob("0*.js"), key=lambda p: p.name)
    assert len(js_paths) >= 6

    node_script = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const jsFiles = JSON.parse(process.argv[1]);

function makeStubEl(tag = 'div', id = '') {
  const el = {
    tagName: String(tag).toUpperCase(),
    id,
    className: '',
    innerHTML: '',
    textContent: '',
    value: '',
    style: {},
    dataset: {},
    children: [],
    classList: {
      add() {},
      remove() {},
      toggle() {},
      contains() { return false; },
    },
    addEventListener() {},
    removeEventListener() {},
    appendChild(child) { this.children.push(child); return child; },
    remove() {},
    querySelector() { return null; },
    querySelectorAll() { return []; },
    closest() { return null; },
    setAttribute() {},
    getAttribute() { return ''; },
  };
  return el;
}

const byId = new Map();
const docStub = {
  body: makeStubEl('body'),
  getElementById(id) {
    if (!byId.has(id)) byId.set(id, makeStubEl('div', id));
    return byId.get(id);
  },
  createElement(tag) {
    return makeStubEl(tag);
  },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  addEventListener() {},
  removeEventListener() {},
};

const ctx = {
  console,
  Date,
  Math,
  JSON,
  Array,
  Object,
  String,
  Number,
  Boolean,
  Map,
  Set,
  RegExp,
  Error,
  Promise,
  URLSearchParams,
  parseInt,
  parseFloat,
  isNaN,
  isFinite,
  encodeURIComponent,
  decodeURIComponent,
  setTimeout,
  clearTimeout,
  document: docStub,
  localStorage: { getItem() { return null; }, setItem() {} },
  Telegram: null,
  fetch: () => Promise.reject(new Error('offline')),
  open() {},
  addEventListener() {},
  removeEventListener() {},
};
ctx.window = ctx;
ctx.globalThis = ctx;
vm.createContext(ctx);

for (const filePath of jsFiles) {
  const code = fs.readFileSync(filePath, 'utf8');
  vm.runInContext(code, ctx, { filename: filePath });
}

const runtimeCheck = `
(() => {
  const decodeHtml = s => String(s || '')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&amp;/g, '&');

  function parseElementsByAttr(html, markerAttr) {
    const out = [];
    const tagRe = /<[a-zA-Z0-9]+\\b([^>]*)>/g;
    let m;
    while ((m = tagRe.exec(html)) !== null) {
      const attrsStr = m[1];
      if (!attrsStr.includes(markerAttr)) continue;
      const dataset = {};
      let clsAttr = '';
      const attrRe = /([a-zA-Z0-9_-]+)="([^"]*)"/g;
      let am;
      while ((am = attrRe.exec(attrsStr)) !== null) {
        const key = am[1];
        const val = decodeHtml(am[2]);
        if (key === 'class') clsAttr = val;
        else if (key.startsWith('data-')) {
          const camel = key.slice(5).replace(/-([a-z0-9])/g, (_, ch) => ch.toUpperCase());
          dataset[camel] = val;
        }
      }
      const clsSet = new Set(clsAttr.split(/\\s+/).filter(Boolean));
      out.push({
        dataset,
        classList: { contains: c => clsSet.has(c) },
      });
    }
    return out;
  }

  S.boot = {
    is_admin: true,
    user: { is_admin: true, role: 'admin' },
    day_names: ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница'],
    day_short: ['Пн', 'Вт', 'Ср', 'Чт', 'Пт'],
    classes: [{ name: '5А', grade: 5, shift: 1, max_lessons_per_day: 6 }],
    teachers: [{ name: 'Волкова Е.Е.', subjects: ['Информ.'], home_room: '205' }],
    rooms: [{ number: '101', floor: 1 }, { number: '201', floor: 2 }, { number: '205', floor: 2 }],
    dates: ['2026-10-05'],
    calendar_meta: {
      periods: [{ kind: 'holiday', start: '2026-10-26', end: '2026-11-01', title: 'Осенние каникулы' }],
      compensation_days: [{ date: '2026-11-07', label: 'Перенос' }],
    },
    day_activity: {},
  };

  // (a1) School Matrix weekly (d.date='', day=0 Monday, S.selectedDay=3 must not override day=0)
  S.mode = 'school';
  S.editMode = true;
  S.schoolDay = -1;
  S.selectedDate = '2026-10-05';
  S.selectedDay = 3;
  S.schoolData = {
    date: '',
    classes: [{ name: '5А', shift: 1 }],
    grades: [5],
    days: [{
      day: 0,
      name: 'Понедельник',
      short: 'Пн',
      slots: [{
        global_slot: 1,
        local_slot: 1,
        time: '08:30-09:10',
        cells: { '5А': { subject: 'Математика', teacher_1: 'Иванова А.А.', room_1: '101', is_split: false } },
      }],
    }],
  };
  const matrixWeeklyHtml = buildSchoolMatrixHtml();
  const matrixFr = parseElementsByAttr(matrixWeeklyHtml, 'data-pick-free-room');
  const matrixSw = parseElementsByAttr(matrixWeeklyHtml, 'data-swap-cell');
  if (matrixFr.length !== 1 || matrixSw.length !== 1) throw new Error('Matrix weekly elements missing');
  const mFrCtx = _extractFreeRoomCtx(matrixFr[0]);
  const mSwCtx = _extractSwapCellCtx(matrixSw[0]);

  // (a2) Class view weekly (d.date='', day=0 Monday)
  S.mode = 'class';
  S.selectedClass = '5А';
  S.selectedDay = 0;
  S.selectedDate = '2026-10-05';
  S.editMode = true;
  S.schedData = {
    date: '',
    effective_day: null,
    class: { name: '5А', shift: 1, max_lessons_per_day: 6 },
    days: [{
      day: 0,
      lessons: [{
        day: 0,
        global_slot: 1,
        local_slot: 1,
        time: '08:30-09:10',
        subject: 'Математика',
        teacher_1: 'Иванова А.А.',
        room_1: '101',
        is_split: false,
      }],
    }],
  };
  const classWeeklyHtml = buildSchedBodyHtml();
  S.selectedDay = 3; // ensure extractors use data-*-day="0", not S.selectedDay
  const cwFrCtx = _extractFreeRoomCtx(parseElementsByAttr(classWeeklyHtml, 'data-pick-free-room')[0]);
  const cwSwCtx = _extractSwapCellCtx(parseElementsByAttr(classWeeklyHtml, 'data-swap-cell')[0]);

  // (b) Class view dated (d.date='2026-10-05', effective_day=0) + School Matrix dated
  S.selectedDay = 0;
  S.schedData = {
    date: '2026-10-05',
    effective_day: 0,
    class: { name: '5А', shift: 1, max_lessons_per_day: 6 },
    days: [{
      day: 0,
      lessons: [{
        day: 0,
        global_slot: 1,
        local_slot: 1,
        time: '08:30-09:10',
        subject: 'Математика',
        teacher_1: 'Иванова А.А.',
        room_1: '101',
        is_split: false,
      }],
    }],
  };
  const classDatedHtml = buildSchedBodyHtml();
  S.selectedDay = 2;
  const cdFrCtx = _extractFreeRoomCtx(parseElementsByAttr(classDatedHtml, 'data-pick-free-room')[0]);
  const cdSwCtx = _extractSwapCellCtx(parseElementsByAttr(classDatedHtml, 'data-swap-cell')[0]);

  S.mode = 'school';
  S.schoolDay = 0;
  S.schoolData.date = '2026-10-05';
  S.schoolData.effective_day = 0;
  const matrixDatedHtml = buildSchoolMatrixHtml();
  const mdFrCtx = _extractFreeRoomCtx(parseElementsByAttr(matrixDatedHtml, 'data-pick-free-room')[0]);
  const mdSwCtx = _extractSwapCellCtx(parseElementsByAttr(matrixDatedHtml, 'data-swap-cell')[0]);

  // (c) Teacher view split subgroup 2 (day=0, global_slot=2, room_1='201', room_2='205', date='')
  S.mode = 'teacher';
  S.editMode = false;
  S.selectedTeacher = 'Волкова Е.Е.';
  S.selectedDay = 0;
  S.selectedDate = '2026-10-05';
  S.schedData = {
    date: '',
    effective_day: null,
    teacher: { name: 'Волкова Е.Е.', home_room: '205', subjects: ['Информ.'] },
    total_hours: 1,
    days: [{
      day: 0,
      lessons: [{
        day: 0,
        global_slot: 2,
        local_slot: 2,
        shift: 1,
        time: '09:20-10:00',
        class_name: '5А',
        subject: 'Информ.',
        room: '205',
        room_1: '201',
        room_2: '205',
        is_split: true,
        group: 2,
      }],
    }],
  };
  const teacherHtml = buildSchedBodyHtml();
  S.selectedDay = 4;
  const tFrCtx = _extractFreeRoomCtx(parseElementsByAttr(teacherHtml, 'data-pick-free-room')[0]);

  // (d) Calendar compensation day 2026-11-07 -> .cal-day...comp
  S.calYear = 2026;
  S.calMonth = 11;
  const calHtml = buildCustomCalendarPopupHtml();

  return JSON.stringify({
    mFrCtx, mSwCtx,
    cwFrCtx, cwSwCtx,
    cdFrCtx, cdSwCtx, mdFrCtx, mdSwCtx,
    tFrCtx,
    calHtml,
  });
})();
`;

const result = JSON.parse(vm.runInContext(runtimeCheck, ctx, { filename: 'vm-harness.js' }));
process.stdout.write(JSON.stringify(result));
"""

    proc = subprocess.run(
        [node_bin, "-e", node_script, json.dumps([str(p) for p in js_paths])],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.returncode == 0
    res = json.loads(proc.stdout)

    # School matrix weekly (d.date='', day=0)
    assert res["mFrCtx"]["day"] == 0
    assert res["mFrCtx"]["slot"] == 1
    assert res["mFrCtx"]["class_name"] == "5А"
    assert res["mFrCtx"]["subject"] == "Математика"
    assert res["mFrCtx"]["group"] == 1
    assert res["mFrCtx"]["date"] == ""
    assert res["mFrCtx"]["scope"] == "master"
    assert res["mSwCtx"] == {
        "class_name": "5А",
        "day": 0,
        "slot": 1,
        "subject": "Математика",
        "scope": "master",
        "date": "",
    }

    # Class weekly (d.date='', day=0)
    assert res["cwFrCtx"]["day"] == 0
    assert res["cwFrCtx"]["class_name"] == "5А"
    assert res["cwFrCtx"]["subject"] == "Математика"
    assert res["cwFrCtx"]["group"] == 1
    assert res["cwFrCtx"]["date"] == ""
    assert res["cwFrCtx"]["scope"] == "master"
    assert res["cwSwCtx"] == {
        "class_name": "5А",
        "day": 0,
        "slot": 1,
        "subject": "Математика",
        "scope": "master",
        "date": "",
    }

    # Class dated + Matrix dated (d.date='2026-10-05', day=0)
    assert res["cdFrCtx"]["date"] == "2026-10-05"
    assert res["cdFrCtx"]["scope"] == "day"
    assert res["cdFrCtx"]["day"] == 0
    assert res["cdSwCtx"] == {
        "class_name": "5А",
        "day": 0,
        "slot": 1,
        "subject": "Математика",
        "scope": "day",
        "date": "2026-10-05",
    }
    assert res["mdFrCtx"]["scope"] == "day"
    assert res["mdFrCtx"]["date"] == "2026-10-05"
    assert res["mdFrCtx"]["day"] == 0
    assert res["mdSwCtx"]["scope"] == "day"
    assert res["mdSwCtx"]["date"] == "2026-10-05"
    assert res["mdSwCtx"]["day"] == 0

    # Teacher view split subgroup 2
    assert res["tFrCtx"] == {
        "day": 0,
        "slot": 2,
        "class_name": "5А",
        "subject": "Информ.",
        "room": "201",
        "room2": "205",
        "is_split": True,
        "date": "",
        "group": 2,
        "scope": "master",
    }

    # Calendar popup compensation day 2026-11-07
    assert re.search(
        r'class="[^"]*\bcal-day\b[^"]*\bcomp\b[^"]*"[^>]*data-cal-pick="2026-11-07"',
        res["calHtml"],
    ) is not None


@pytest.mark.asyncio
async def test_webapp_school_schedule_date_contract_and_vm_e2e(tmp_path: Path) -> None:
    node_bin = shutil.which("node")
    assert node_bin is not None, "Node.js binary is required for JS runtime verification"

    js_paths = sorted(Path("src/webapp/static/js").glob("0*.js"), key=lambda p: p.name)
    assert len(js_paths) >= 6

    lessons = [
        ScheduledLesson(
            day=0,
            global_slot=1,
            class_name="5А",
            subject="Математика",
            teacher_1="Иванова А.А.",
            room_1="101",
        ),
        ScheduledLesson(
            day=1,
            global_slot=1,
            class_name="5А",
            subject="Русский язык",
            teacher_1="Петрова Б.Б.",
            room_1="102",
        ),
    ]
    repo, app = await _init_stage08_app(tmp_path, lessons=lessons)
    mon_iso = _next_weekday_iso(0)
    comp_sat_iso = "2026-11-07"
    weekend_iso = "2026-10-10"

    # Override on mon_iso (Monday, day=0) so eff_lessons differs from master_schedule
    await repo.save_daily_override(
        DailyOverride(
            date_str=mon_iso,
            class_name="5А",
            day=0,
            global_slot=1,
            action="replace",
            subject="Алгебра",
            new_teacher_1="Иванова А.А.",
            new_room_1="104",
        )
    )

    # 1. Single-day matching weekday (day=0, date=mon_iso)
    r_match = await _dispatch(app, "GET", f"/api/schedule/school?shift=1&grade=0&day=0&date={mon_iso}")
    assert r_match.status == 200
    p_match = json.loads(r_match.text)
    assert p_match["date"] == mon_iso
    assert p_match["effective_day"] == 0
    assert [d["day"] for d in p_match["days"]] == [0]
    match_cell = p_match["days"][0]["slots"][0]["cells"]["5А"]
    assert match_cell["subject"] == "Алгебра"
    assert match_cell["room_1"] == "104"
    assert match_cell["is_substituted"] is True

    # 2. Single-day non-matching weekday (day=1, date=mon_iso) -> master Tuesday
    r_mismatch = await _dispatch(app, "GET", f"/api/schedule/school?shift=1&grade=0&day=1&date={mon_iso}")
    assert r_mismatch.status == 200
    p_mismatch = json.loads(r_mismatch.text)
    assert p_mismatch["date"] == mon_iso
    assert p_mismatch["effective_day"] == 0
    assert [d["day"] for d in p_mismatch["days"]] == [1]
    mismatch_cell = p_mismatch["days"][0]["slots"][0]["cells"]["5А"]
    assert mismatch_cell["subject"] == "Русский язык"
    assert mismatch_cell["room_1"] == "102"
    assert mismatch_cell["is_substituted"] is False

    # 3. Compensation Saturday (2026-11-07 -> effective_day=0) across school, class, teacher
    r_comp_0 = await _dispatch(app, "GET", f"/api/schedule/school?shift=1&grade=0&day=0&date={comp_sat_iso}")
    assert r_comp_0.status == 200
    p_comp_0 = json.loads(r_comp_0.text)
    assert p_comp_0["date"] == comp_sat_iso
    assert p_comp_0["effective_day"] == 0
    assert [d["day"] for d in p_comp_0["days"]] == [0]
    comp_cell_0 = p_comp_0["days"][0]["slots"][0]["cells"]["5А"]
    assert comp_cell_0["subject"] == "Математика"
    assert comp_cell_0["room_1"] == "101"
    assert comp_cell_0["is_substituted"] is False

    r_comp_1 = await _dispatch(app, "GET", f"/api/schedule/school?shift=1&grade=0&day=1&date={comp_sat_iso}")
    assert r_comp_1.status == 200
    p_comp_1 = json.loads(r_comp_1.text)
    assert p_comp_1["date"] == comp_sat_iso
    assert p_comp_1["effective_day"] == 0
    assert [d["day"] for d in p_comp_1["days"]] == [1]

    r_comp_cls = await _dispatch(app, "GET", f"/api/schedule/class?name={quote('5А')}&date={comp_sat_iso}")
    assert r_comp_cls.status == 200
    p_comp_cls = json.loads(r_comp_cls.text)
    assert p_comp_cls["date"] == comp_sat_iso
    assert p_comp_cls["effective_day"] == 0

    r_comp_tch = await _dispatch(app, "GET", f"/api/schedule/teacher?name={quote('Иванова А.А.')}&date={comp_sat_iso}")
    assert r_comp_tch.status == 200
    p_comp_tch = json.loads(r_comp_tch.text)
    assert p_comp_tch["date"] == comp_sat_iso
    assert p_comp_tch["effective_day"] == 0

    # 4. Normal weekend (2026-10-10) -> date=None, effective_day=None across school, class, teacher
    r_wknd_sch = await _dispatch(app, "GET", f"/api/schedule/school?shift=1&grade=0&day=0&date={weekend_iso}")
    assert r_wknd_sch.status == 200
    p_wknd_sch = json.loads(r_wknd_sch.text)
    assert p_wknd_sch["date"] is None
    assert p_wknd_sch["effective_day"] is None

    r_wknd_cls = await _dispatch(app, "GET", f"/api/schedule/class?name={quote('5А')}&date={weekend_iso}")
    assert r_wknd_cls.status == 200
    p_wknd_cls = json.loads(r_wknd_cls.text)
    assert p_wknd_cls["date"] is None
    assert p_wknd_cls["effective_day"] is None

    r_wknd_tch = await _dispatch(app, "GET", f"/api/schedule/teacher?name={quote('Иванова А.А.')}&date={weekend_iso}")
    assert r_wknd_tch.status == 200
    p_wknd_tch = json.loads(r_wknd_tch.text)
    assert p_wknd_tch["date"] is None
    assert p_wknd_tch["effective_day"] is None

    # 5. Week view with date (day=-1, date=mon_iso)
    r_week_dated = await _dispatch(app, "GET", f"/api/schedule/school?shift=1&grade=0&day=-1&date={mon_iso}")
    assert r_week_dated.status == 200
    p_week_dated = json.loads(r_week_dated.text)
    assert p_week_dated["date"] == mon_iso
    assert p_week_dated["effective_day"] == 0
    assert len(p_week_dated["days"]) == 5
    assert p_week_dated["days"][0]["slots"][0]["cells"]["5А"]["subject"] == "Алгебра"
    assert p_week_dated["days"][1]["slots"][0]["cells"]["5А"]["subject"] == "Русский язык"

    # 6. Week view without date (day=-1, date="")
    r_week_plain = await _dispatch(app, "GET", "/api/schedule/school?shift=1&grade=0&day=-1&date=")
    assert r_week_plain.status == 200
    p_week_plain = json.loads(r_week_plain.text)
    assert p_week_plain["date"] is None
    assert p_week_plain["effective_day"] is None
    assert len(p_week_plain["days"]) == 5
    assert p_week_plain["days"][0]["slots"][0]["cells"]["5А"]["subject"] == "Математика"

    vm_cases = {
        "mon_iso": mon_iso,
        "comp_sat_iso": comp_sat_iso,
        "weekend_iso": weekend_iso,
        "p_match": p_match,
        "p_mismatch": p_mismatch,
        "p_comp_0": p_comp_0,
        "p_comp_1": p_comp_1,
        "p_wknd": p_wknd_sch,
        "p_week_dated": p_week_dated,
        "p_week_plain": p_week_plain,
    }

    node_script = r"""
const fs = require('fs');
const vm = require('vm');

const jsFiles = JSON.parse(process.argv[1]);
const cases = JSON.parse(process.argv[2]);

function makeStubEl(tag = 'div', id = '') {
  return {
    tagName: String(tag).toUpperCase(),
    id,
    className: '',
    innerHTML: '',
    textContent: '',
    value: '',
    style: {},
    dataset: {},
    children: [],
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    addEventListener() {},
    removeEventListener() {},
    appendChild(child) { this.children.push(child); return child; },
    remove() {},
    querySelector() { return null; },
    querySelectorAll() { return []; },
    closest() { return null; },
    setAttribute() {},
    getAttribute() { return ''; },
  };
}

const byId = new Map();
const docStub = {
  body: makeStubEl('body'),
  getElementById(id) {
    if (!byId.has(id)) byId.set(id, makeStubEl('div', id));
    return byId.get(id);
  },
  createElement(tag) { return makeStubEl(tag); },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  addEventListener() {},
  removeEventListener() {},
};

const ctx = {
  console, Date, Math, JSON, Array, Object, String, Number, Boolean, Map, Set, RegExp, Error, Promise,
  URLSearchParams, parseInt, parseFloat, isNaN, isFinite, encodeURIComponent, decodeURIComponent,
  setTimeout, clearTimeout,
  document: docStub,
  localStorage: { getItem() { return null; }, setItem() {} },
  Telegram: null,
  fetch: () => Promise.reject(new Error('offline')),
  open() {},
  addEventListener() {},
  removeEventListener() {},
  cases,
};
ctx.window = ctx;
ctx.globalThis = ctx;
vm.createContext(ctx);

for (const filePath of jsFiles) {
  vm.runInContext(fs.readFileSync(filePath, 'utf8'), ctx, { filename: filePath });
}

const runE2E = `
(() => {
  const decodeHtml = s => String(s || '')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&amp;/g, '&');

  function parseElementsByAttr(html, markerAttr) {
    const out = [];
    const tagRe = /<[a-zA-Z0-9]+\\b([^>]*)>/g;
    let m;
    while ((m = tagRe.exec(html)) !== null) {
      const attrsStr = m[1];
      if (!attrsStr.includes(markerAttr)) continue;
      const dataset = {};
      let clsAttr = '';
      const attrRe = /([a-zA-Z0-9_-]+)="([^"]*)"/g;
      let am;
      while ((am = attrRe.exec(attrsStr)) !== null) {
        const key = am[1];
        const val = decodeHtml(am[2]);
        if (key === 'class') clsAttr = val;
        else if (key.startsWith('data-')) {
          const camel = key.slice(5).replace(/-([a-z0-9])/g, (_, ch) => ch.toUpperCase());
          dataset[camel] = val;
        }
      }
      const clsSet = new Set(clsAttr.split(/\\s+/).filter(Boolean));
      out.push({
        dataset,
        classList: { contains: c => clsSet.has(c) },
      });
    }
    return out;
  }

  S.boot = {
    is_admin: true,
    user: { is_admin: true, role: 'admin' },
    day_names: ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница'],
    day_short: ['Пн', 'Вт', 'Ср', 'Чт', 'Пт'],
    classes: [{ name: '5А', grade: 5, shift: 1, max_lessons_per_day: 6 }],
    teachers: [
      { name: 'Иванова А.А.', subjects: ['Математика'], home_room: '101' },
      { name: 'Петрова Б.Б.', subjects: ['Русский язык'], home_room: '102' },
    ],
    rooms: [{ number: '101', floor: 1 }, { number: '102', floor: 1 }, { number: '104', floor: 1 }],
    dates: [cases.mon_iso],
    calendar_meta: { periods: [], compensation_days: [{ date: cases.comp_sat_iso, label: 'Перенос' }] },
    day_activity: {},
  };

  function evalMatrix(schoolDay, selectedDate, selectedDay, payload, swapSetup) {
    S.mode = 'school';
    S.editMode = true;
    S.schoolDay = schoolDay;
    S.selectedDate = selectedDate;
    S.selectedDay = selectedDay;
    S.schoolData = payload;
    if (swapSetup) {
      S.swapSource = swapSetup.source;
      S.swapTargets = swapSetup.targets;
    } else {
      S.swapSource = null;
      S.swapTargets = null;
    }
    const html = buildSchoolMatrixHtml();
    return {
      fr: parseElementsByAttr(html, 'data-pick-free-room').map(_extractFreeRoomCtx),
      sw: parseElementsByAttr(html, 'data-swap-cell').map(el => ({
        ctx: _extractSwapCellCtx(el),
        isValidEmpty: el.classList.contains('swap-valid'),
        isInvalidEmpty: el.classList.contains('swap-invalid'),
      })),
    };
  }

  return JSON.stringify({
    match: evalMatrix(0, cases.mon_iso, 3, cases.p_match, null),
    mismatch: evalMatrix(1, cases.mon_iso, 0, cases.p_mismatch, null),
    comp0: evalMatrix(0, cases.comp_sat_iso, 2, cases.p_comp_0, null),
    comp1: evalMatrix(1, cases.comp_sat_iso, 0, cases.p_comp_1, null),
    wknd: evalMatrix(0, cases.weekend_iso, 0, cases.p_wknd, null),
    weekDated: evalMatrix(-1, cases.mon_iso, 3, cases.p_week_dated, null),
    weekDatedEmptyTargets: evalMatrix(-1, cases.mon_iso, 3, cases.p_week_dated, {
      source: { class_name: '5А', day: 0, slot: 1, subject: 'Алгебра' },
      targets: {
        valid: [{ day: 0, slot: 2 }, { day: 1, slot: 2 }],
        invalid: [{ day: 0, slot: 3, reason: 'Занят' }, { day: 1, slot: 3, reason: 'Занят' }],
      },
    }),
    weekPlain: evalMatrix(-1, cases.mon_iso, 3, cases.p_week_plain, null),
  });
})();
`;

const result = vm.runInContext(runE2E, ctx, { filename: 'vm-school-e2e.js' });
process.stdout.write(result);
"""

    proc = subprocess.run(
        [node_bin, "-e", node_script, json.dumps([str(p) for p in js_paths]), json.dumps(vm_cases)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.returncode == 0
    vm_res = json.loads(proc.stdout)

    # (1) Single-day matching weekday -> day=0, date=mon_iso, scope="day" even with S.selectedDay=3
    assert len(vm_res["match"]["fr"]) == 1
    assert len(vm_res["match"]["sw"]) == 1
    assert vm_res["match"]["fr"][0]["day"] == 0
    assert vm_res["match"]["fr"][0]["date"] == mon_iso
    assert vm_res["match"]["fr"][0]["scope"] == "day"
    assert vm_res["match"]["fr"][0]["subject"] == "Алгебра"
    assert vm_res["match"]["sw"][0]["ctx"]["day"] == 0
    assert vm_res["match"]["sw"][0]["ctx"]["date"] == mon_iso
    assert vm_res["match"]["sw"][0]["ctx"]["scope"] == "day"
    assert vm_res["match"]["sw"][0]["ctx"]["subject"] == "Алгебра"

    # (2) Single-day non-matching weekday -> day=1, date="", scope="master" (S.selectedDate does NOT leak)
    assert len(vm_res["mismatch"]["fr"]) == 1
    assert len(vm_res["mismatch"]["sw"]) == 1
    assert vm_res["mismatch"]["fr"][0]["day"] == 1
    assert vm_res["mismatch"]["fr"][0]["date"] == ""
    assert vm_res["mismatch"]["fr"][0]["scope"] == "master"
    assert vm_res["mismatch"]["sw"][0]["ctx"]["day"] == 1
    assert vm_res["mismatch"]["sw"][0]["ctx"]["date"] == ""
    assert vm_res["mismatch"]["sw"][0]["ctx"]["scope"] == "master"

    # (3) Compensation Saturday: day=0 -> day, day=1 -> master
    assert vm_res["comp0"]["fr"][0]["day"] == 0
    assert vm_res["comp0"]["fr"][0]["date"] == comp_sat_iso
    assert vm_res["comp0"]["fr"][0]["scope"] == "day"
    assert vm_res["comp0"]["sw"][0]["ctx"]["day"] == 0
    assert vm_res["comp0"]["sw"][0]["ctx"]["date"] == comp_sat_iso
    assert vm_res["comp0"]["sw"][0]["ctx"]["scope"] == "day"

    assert vm_res["comp1"]["fr"][0]["day"] == 1
    assert vm_res["comp1"]["fr"][0]["date"] == ""
    assert vm_res["comp1"]["fr"][0]["scope"] == "master"
    assert vm_res["comp1"]["sw"][0]["ctx"]["day"] == 1
    assert vm_res["comp1"]["sw"][0]["ctx"]["date"] == ""
    assert vm_res["comp1"]["sw"][0]["ctx"]["scope"] == "master"

    # (4) Normal weekend: day=0 with S.selectedDate=2026-10-10 -> date="", scope="master"
    assert vm_res["wknd"]["fr"][0]["day"] == 0
    assert vm_res["wknd"]["fr"][0]["date"] == ""
    assert vm_res["wknd"]["fr"][0]["scope"] == "master"
    assert vm_res["wknd"]["sw"][0]["ctx"]["day"] == 0
    assert vm_res["wknd"]["sw"][0]["ctx"]["date"] == ""
    assert vm_res["wknd"]["sw"][0]["ctx"]["scope"] == "master"

    # (5) Week view with mon_iso: Monday -> day, Tuesday -> master (including empty swap targets)
    week_fr = {item["day"]: item for item in vm_res["weekDated"]["fr"]}
    week_sw = {item["ctx"]["day"]: item["ctx"] for item in vm_res["weekDated"]["sw"]}
    assert week_fr[0]["date"] == mon_iso and week_fr[0]["scope"] == "day"
    assert week_sw[0]["date"] == mon_iso and week_sw[0]["scope"] == "day"
    assert week_fr[1]["date"] == "" and week_fr[1]["scope"] == "master"
    assert week_sw[1]["date"] == "" and week_sw[1]["scope"] == "master"

    empty_valid = {(x["ctx"]["day"], x["ctx"]["slot"]): x["ctx"] for x in vm_res["weekDatedEmptyTargets"]["sw"] if x["isValidEmpty"]}
    empty_invalid = {(x["ctx"]["day"], x["ctx"]["slot"]): x["ctx"] for x in vm_res["weekDatedEmptyTargets"]["sw"] if x["isInvalidEmpty"]}
    assert empty_valid[(0, 2)]["date"] == mon_iso and empty_valid[(0, 2)]["scope"] == "day"
    assert empty_valid[(1, 2)]["date"] == "" and empty_valid[(1, 2)]["scope"] == "master"
    assert empty_invalid[(0, 3)]["date"] == mon_iso and empty_invalid[(0, 3)]["scope"] == "day"
    assert empty_invalid[(1, 3)]["date"] == "" and empty_invalid[(1, 3)]["scope"] == "master"

    # (6) Week view without date -> all elements date="", scope="master" even if S.selectedDate is set
    assert len(vm_res["weekPlain"]["fr"]) == 2
    assert len(vm_res["weekPlain"]["sw"]) == 2
    for item in vm_res["weekPlain"]["fr"]:
        assert item["date"] == ""
        assert item["scope"] == "master"
    for item in vm_res["weekPlain"]["sw"]:
        assert item["ctx"]["date"] == ""
        assert item["ctx"]["scope"] == "master"
