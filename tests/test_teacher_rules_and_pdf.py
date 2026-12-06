from __future__ import annotations

from datetime import date
from pathlib import Path
import re
import shutil
import subprocess

import aiohttp
from aiohttp.test_utils import TestClient, TestServer
from pydantic import ValidationError
import pytest

from src.config import Config
from src.domain.bells import get_day_bells
from src.domain.models import (
    BotUser,
    CurriculumItem,
    DailyOverride,
    PlannedAbsence,
    Room,
    ScheduledLesson,
    SchoolClass,
    ShortenedDayConfig,
    SolverSettings,
    Teacher,
)
from src.db.repository import SchoolRepository
from src.services.canteen import build_canteen_schedule
from src.services.pdf_io import export_day_schedule_pdf, export_schedule_pdf
from src.services.schedule_view import date_to_weekday, get_next_school_dates
from src.services.substitutions import rank_candidates_for_lessons, rank_substitute_candidates
from src.services.teacher_rules_io import build_google_form_apps_script, parse_teacher_rules_csv
from src.solver.day_planner import build_day_schedule
from src.solver.scheduler import solve_schedule
from src.solver.validator import validate_school_data
from src.webapp.auth import build_test_init_data
from src.webapp.server import create_webapp


class DummyBot:
    def __init__(self) -> None:
        self.sent_docs: list[tuple[int, object, str | None]] = []

    async def send_document(self, chat_id: int, document, caption: str | None = None, **kwargs):
        self.sent_docs.append((chat_id, document, caption))


def _assert_valid_pdf(pdf_bytes: bytes) -> None:
    assert isinstance(pdf_bytes, bytes)
    assert len(pdf_bytes) > 800
    assert pdf_bytes.startswith(b"%PDF-")
    assert b"%%EOF" in pdf_bytes[-64:]


def _next_monday_str() -> str:
    for d in get_next_school_dates(14, start_from=date(2026, 12, 7)):
        if date_to_weekday(d) == 0:
            return d
    raise AssertionError("No Monday school date found")


# ---------------------------------------------------------------------------
# 1. Teacher.unavailable_slots: normalization, validator, scheduler, day_planner, substitutions
# ---------------------------------------------------------------------------


def test_teacher_unavailable_slots_normalization_and_numeric_sort() -> None:
    t = Teacher(
        name="  Иванова И.И.  ",
        subjects=["Математика"],
        unavailable_slots=[
            "0:10",
            " 0 : 9 ",
            "4:13",
            "0:1",
            "0:9",  # duplicate
            "5:1",  # out-of-range day
            "0:0",  # out-of-range slot
            "0:14",  # out-of-range slot
            "bad",
            "1:abc",
        ],
    )
    assert t.name == "Иванова И.И."
    assert t.unavailable_slots == ["0:1", "0:9", "0:10", "4:13"]
    assert t.unavailable_slots.index("0:9") < t.unavailable_slots.index("0:10")


def test_validator_enforces_teacher_unavailable_slots_fixed_and_capacity() -> None:
    cls5 = SchoolClass(name="5А")
    rooms = [Room(number="101", floor=1, room_type="general", capacity=2)]
    t1 = Teacher(name="Учитель 1", subjects=["Математика"], unavailable_slots=["0:2"])
    t2 = Teacher(name="Учитель 2", subjects=["Англ. язык"], unavailable_slots=["1:3"])

    # Fixed slot collision with teacher_1.unavailable_slots
    rep1 = validate_school_data(
        [cls5],
        rooms,
        [t1, t2],
        [
            CurriculumItem(
                class_name="5А",
                subject="Математика",
                hours_per_week=1,
                teacher_1="Учитель 1",
                fixed_day=0,
                fixed_slot=2,
            )
        ],
    )
    assert not rep1.is_valid
    assert any("недоступные слоты учителя 'Учитель 1'" in err for err in rep1.errors)

    # Fixed slot collision with teacher_2.unavailable_slots on split lesson
    rep2 = validate_school_data(
        [cls5],
        rooms,
        [t1, t2],
        [
            CurriculumItem(
                class_name="5А",
                subject="Англ. язык",
                subject_2="Математика",
                is_split=True,
                hours_per_week=1,
                teacher_1="Учитель 1",
                teacher_2="Учитель 2",
                fixed_day=1,
                fixed_slot=3,
            )
        ],
    )
    assert not rep2.is_valid
    assert any("недоступные слоты учителя 'Учитель 2'" in err for err in rep2.errors)

    # Capacity check: shift 1 has 8 slots/day (1..8). Blocking 7 slots per day leaves 1/day => max 5/week.
    blocked_7_per_day = [f"{d}:{s}" for d in range(5) for s in range(1, 8)]
    t_limited = Teacher(
        name="Учитель 1",
        subjects=["Математика"],
        max_hours_per_day=7,
        unavailable_slots=blocked_7_per_day,
    )
    rep3 = validate_school_data(
        [cls5],
        rooms,
        [t_limited],
        [
            CurriculumItem(
                class_name="5А",
                subject="Математика",
                hours_per_week=6,
                teacher_1="Учитель 1",
                max_per_day=2,
            )
        ],
    )
    assert not rep3.is_valid
    assert any("превышает лимит (5 ч)" in err for err in rep3.errors)


def test_scheduler_enforces_teacher_unavailable_slots() -> None:
    cls5 = SchoolClass(name="5А")
    rooms = [
        Room(number="101", floor=1, room_type="general"),
        Room(number="102", floor=1, room_type="general"),
    ]
    blocked_slots = ["0:1", "0:2", "1:1", "2:1", "3:1", "4:1"]
    t1 = Teacher(name="Иванова И.И.", subjects=["Математика"], unavailable_slots=blocked_slots)
    t2 = Teacher(name="Петров П.П.", subjects=["История"])
    curriculum = [
        CurriculumItem(class_name="5А", subject="Математика", hours_per_week=5, teacher_1="Иванова И.И.", max_per_day=2),
        CurriculumItem(class_name="5А", subject="История", hours_per_week=10, teacher_1="Петров П.П.", max_per_day=2),
    ]

    res = solve_schedule([cls5], rooms, [t1, t2], curriculum, SolverSettings(solver_time_limit=10))
    assert res.success, f"Expected feasible solve, got errors={res.errors}"
    t1_slots = {f"{l.day}:{l.global_slot}" for l in res.lessons if l.teacher_1 == "Иванова И.И."}
    assert len(t1_slots) == 5
    assert t1_slots.isdisjoint(set(blocked_slots))

    # Infeasible in CP-SAT if all shift-1 slots on Monday are blocked while max_per_day=1 requires 1/day across 5 days
    t1_mon_blocked = Teacher(
        name="Иванова И.И.",
        subjects=["Математика"],
        unavailable_slots=[f"0:{s}" for s in range(1, 9)],
    )
    res_bad = solve_schedule(
        [cls5],
        rooms,
        [t1_mon_blocked, t2],
        [
            CurriculumItem(class_name="5А", subject="Математика", hours_per_week=5, teacher_1="Иванова И.И.", max_per_day=1),
            CurriculumItem(class_name="5А", subject="История", hours_per_week=10, teacher_1="Петров П.П.", max_per_day=2),
        ],
        SolverSettings(solver_time_limit=5),
    )
    assert not res_bad.success


def test_day_planner_enforces_teacher_unavailable_slots() -> None:
    cls5 = SchoolClass(name="5А")
    rooms = [
        Room(number="101", floor=1, room_type="general"),
        Room(number="102", floor=1, room_type="general"),
    ]
    # Profile math candidate is unavailable at day 0 slots 2 & 3 -> must pick fallback teacher at slot 2
    t_absent = Teacher(name="Больной Б.Б.", subjects=["Математика"])
    t_hist = Teacher(name="Историк И.И.", subjects=["История"], unavailable_slots=["0:2"])
    t_math_unavail = Teacher(name="Математик М.М.", subjects=["Математика"], unavailable_slots=["0:2", "0:3"])
    t_reserve = Teacher(name="Резерв Р.Р.", subjects=["Физика"])

    master_mon = [
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="История", teacher_1="Историк И.И.", room_1="101"),
        ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Математика", teacher_1="Больной Б.Б.", room_1="102"),
    ]
    plan = build_day_schedule(
        "2026-12-07",
        master_mon,
        absent_teachers={"Больной Б.Б."},
        classes=[cls5],
        rooms=rooms,
        teachers=[t_absent, t_hist, t_math_unavail, t_reserve],
    )
    assert plan.success, f"Day plan failed: {plan.errors}"
    slot2_lessons = [l for l in plan.lessons if l.class_name == "5А" and l.global_slot == 2]
    assert len(slot2_lessons) == 1
    assert slot2_lessons[0].teacher_1 != "Математик М.М."
    assert slot2_lessons[0].teacher_1 == "Резерв Р.Р."

    # Healthy teacher also cannot be moved into their unavailable_slots on explicit cancellation compaction
    t_hist_no_slot1 = Teacher(name="Историк И.И.", subjects=["История"], unavailable_slots=["0:1"])
    master_mon_cancel = [
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Математика", teacher_1="Больной Б.Б.", room_1="102"),
        ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="История", teacher_1="Историк И.И.", room_1="101"),
    ]
    plan_cancel = build_day_schedule(
        "2026-12-07",
        master_mon_cancel,
        absent_teachers={"Больной Б.Б."},
        classes=[cls5],
        rooms=rooms,
        teachers=[t_absent, t_hist_no_slot1],
        cancel_slots={("5А", 1)},
    )
    assert plan_cancel.success
    hist_slots = {l.global_slot for l in plan_cancel.lessons if l.teacher_1 == "Историк И.И."}
    assert 1 not in hist_slots


def test_substitutions_ranking_respects_unavailable_slots() -> None:
    rooms = [
        Room(number="101", floor=1, room_type="general"),
        Room(number="102", floor=1, room_type="general"),
    ]
    t_abs = Teacher(name="Отсутствующий О.О.", subjects=["Математика"])
    t_blocked_slot2 = Teacher(name="БлокСлот2 Б.Б.", subjects=["Математика"], unavailable_slots=["0:2"])
    t_free = Teacher(name="Свободный С.С.", subjects=["Математика"])

    les_slot2 = ScheduledLesson(
        day=0, global_slot=2, class_name="5А", subject="Математика", teacher_1="Отсутствующий О.О.", room_1="101"
    )
    les_slot3 = ScheduledLesson(
        day=0, global_slot=3, class_name="5А", subject="Математика", teacher_1="Отсутствующий О.О.", room_1="101"
    )
    day_lessons = [les_slot2, les_slot3]

    cands_slot2 = rank_substitute_candidates(
        les_slot2, day_lessons, [t_abs, t_blocked_slot2, t_free], rooms, {"Отсутствующий О.О."}
    )
    assert [c.teacher_name for c in cands_slot2] == ["Свободный С.С."]

    cands_slot3 = rank_substitute_candidates(
        les_slot3, day_lessons, [t_abs, t_blocked_slot2, t_free], rooms, {"Отсутствующий О.О."}
    )
    assert {c.teacher_name for c in cands_slot3} == {"БлокСлот2 Б.Б.", "Свободный С.С."}

    all_cands, partial_cands = rank_candidates_for_lessons(
        [les_slot2, les_slot3],
        day_lessons,
        [t_abs, t_blocked_slot2, t_free],
        rooms,
        {"Отсутствующий О.О."},
    )
    assert [c.teacher_name for c in all_cands] == ["Свободный С.С."]
    assert all_cands[0].available_global_slots == [2, 3]
    assert [c.teacher_name for c in partial_cands] == ["БлокСлот2 Б.Б."]
    assert partial_cands[0].available_global_slots == [3]


# ---------------------------------------------------------------------------
# 2. PlannedAbsence model & repository CRUD + isolation
# ---------------------------------------------------------------------------


def test_planned_absence_validation() -> None:
    pa = PlannedAbsence(
        teacher_name="  Иванова И.И.  ",
        date_from="2026-12-10",
        date_to="2026-12-10",
        reason="   ",
    )
    assert pa.teacher_name == "Иванова И.И."
    assert pa.reason == "Отпуск"

    for bad_from, bad_to in [
        ("10.12.2026", "2026-12-15"),
        ("2026-13-01", "2026-12-15"),
        ("2026-12-1", "2026-12-15"),
        ("2026-12-20", "2026-12-10"),  # date_from > date_to
    ]:
        with pytest.raises(ValidationError):
            PlannedAbsence(teacher_name="Иванова И.И.", date_from=bad_from, date_to=bad_to)


@pytest.mark.asyncio
async def test_repository_planned_absences_crud_and_isolation(tmp_path) -> None:
    repo = SchoolRepository(tmp_path / "planned.db")
    await repo.init_db()

    pa1_id = await repo.add_planned_absence(
        PlannedAbsence(teacher_name="Иванова И.И.", date_from="2026-12-10", date_to="2026-12-15", reason="Отпуск")
    )
    pa2_id = await repo.add_planned_absence(
        PlannedAbsence(teacher_name="Петров П.П.", date_from="2026-12-14", date_to="2026-12-16", reason="Курсы")
    )
    assert pa1_id > 0 and pa2_id > 0

    all_items = await repo.list_planned_absences()
    assert len(all_items) == 2
    assert len(await repo.list_planned_absences(teacher_name="Иванова И.И.")) == 1
    assert [x.teacher_name for x in await repo.list_planned_absences(on_date="2026-12-10")] == ["Иванова И.И."]
    assert [x.teacher_name for x in await repo.list_planned_absences(on_date="2026-12-14")] == [
        "Иванова И.И.",
        "Петров П.П.",
    ]
    assert await repo.list_planned_absences(on_date="2026-12-09") == []

    # Direct vs merged absent teachers
    await repo.add_teacher_absence("2026-12-14", "Сидоров С.С.")
    assert await repo.get_direct_absent_teachers("2026-12-14") == ["Сидоров С.С."]
    assert await repo.get_absent_teachers("2026-12-14") == [
        "Иванова И.И.",
        "Петров П.П.",
        "Сидоров С.С.",
    ]

    # Delete planned absence -> removed from merged absent, direct intact
    await repo.delete_planned_absence(pa1_id)
    assert [x.id for x in await repo.list_planned_absences()] == [pa2_id]
    assert await repo.get_direct_absent_teachers("2026-12-14") == ["Сидоров С.С."]
    assert await repo.get_absent_teachers("2026-12-14") == ["Петров П.П.", "Сидоров С.С."]


# ---------------------------------------------------------------------------
# 3. teacher_rules_io: Google Form Apps Script + CSV parser
# ---------------------------------------------------------------------------


def test_build_google_form_apps_script() -> None:
    script = build_google_form_apps_script(["Яковлева Я.Я.", "Антонова А.А.", "Антонова А.А."])
    assert "function createTeacherPreferencesForm()" in script
    assert "FormApp.create" in script
    assert '["Антонова А.А.", "Яковлева Я.Я."]' in script

    fallback = build_google_form_apps_script([])
    assert '["Иванова И.И."]' in fallback


def test_parse_teacher_rules_csv_utf8_and_cp1251_delimiters() -> None:
    existing = [
        Teacher(name="Иванова И.И.", subjects=["Математика"], preferred_shift=1, preferred_day_off=4),
        Teacher(name="Петров П.П.", subjects=["Физика"], preferred_shift=2),
    ]

    # Case 1: UTF-8-SIG with comma delimiter
    csv_utf8 = (
        "ФИО учителя,Строгие выходные дни,Желаемый выходной / методдень,"
        "Недоступные уроки,Плановый отпуск / командировки,Макс. уроков в день\n"
        'Иванова И.И.,"Понедельник, Ср",Нет,"Вт 1-2 ур.; Чт 2 смена 0 ур.",'
        '"15.12.2026-25.12.2026 Отпуск; 2027-01-12..2027-01-14 Курсы",6\n'
        'Петров П.П.,Пт,Среда,"Пн 0 ур., Вт 1-2 ур.","2027-02-01 Больничный",5\n'
    ).encode("utf-8-sig")

    res1 = parse_teacher_rules_csv(csv_utf8, existing)
    assert res1["warnings"] == []
    assert set(res1["updated_names"]) == {"Иванова И.И.", "Петров П.П."}

    t_map1 = {t.name: t for t in res1["teachers"]}
    t_iv = t_map1["Иванова И.И."]
    assert t_iv.unavailable_days == [0, 2]
    assert t_iv.preferred_day_off is None
    assert t_iv.max_hours_per_day == 6
    # Shift 1 lessons 1-2 -> 1,2 on Tue(1); Shift 2 lesson 0 -> 7 on Thu(3)
    assert t_iv.unavailable_slots == ["1:1", "1:2", "3:7"]

    t_pe = t_map1["Петров П.П."]
    assert t_pe.unavailable_days == [4]
    assert t_pe.preferred_day_off == 2
    assert t_pe.max_hours_per_day == 5
    # Default shift 2: 0 -> 7 on Mon(0), 1-2 -> 8,9 on Tue(1)
    assert t_pe.unavailable_slots == ["0:7", "1:8", "1:9"]

    pa_list = res1["planned_absences"]
    assert [(p.teacher_name, p.date_from, p.date_to, p.reason) for p in pa_list] == [
        ("Иванова И.И.", "2026-12-15", "2026-12-25", "Отпуск"),
        ("Иванова И.И.", "2027-01-12", "2027-01-14", "Курсы"),
        ("Петров П.П.", "2027-02-01", "2027-02-01", "Больничный"),
    ]

    # Case 2: CP1251 with semicolon delimiter + validation warnings
    csv_cp1251 = (
        "ФИО учителя;Строгие выходные дни;Недоступные уроки;Макс. уроков в день\n"
        "Иванова И.И.;Вт;Пн 1 смена 3 ур.;20\n"
        "Неизвестный У.У.;Пн;;4\n"
    ).encode("cp1251")
    res2 = parse_teacher_rules_csv(csv_cp1251, existing)
    assert res2["updated_names"] == ["Иванова И.И."]
    assert res2["teachers"][0].unavailable_days == [1]
    assert res2["teachers"][0].unavailable_slots == ["0:3"]
    assert res2["teachers"][0].max_hours_per_day == 7  # unchanged because 20 is invalid
    assert any("вне 1..13" in w for w in res2["warnings"])
    assert any("не найден в справочнике" in w for w in res2["warnings"])


# ---------------------------------------------------------------------------
# 4. pdf_io: schedule PDF + day PDF
# ---------------------------------------------------------------------------


def test_pdf_export_schedule_and_day_with_cyrillic_and_shortened() -> None:
    classes = [
        SchoolClass(name="5А"),
        SchoolClass(name="6А"),
    ]
    # Add extra shift-1 classes (>8 total) to verify multi-chunk page rendering
    classes.extend(SchoolClass(name=f"5{ltr}") for ltr in ("Б", "В", "Г", "Д", "Е", "Ж", "З", "И"))

    lessons = [
        ScheduledLesson(
            day=0,
            global_slot=1,
            class_name="5А",
            subject="ВД Разговоры о важном",
            teacher_1="Иванова И.И.",
            room_1="101",
        ),
        ScheduledLesson(
            day=0,
            global_slot=2,
            class_name="5А",
            subject="Англ. язык",
            subject_2="Информ.",
            is_split=True,
            teacher_1="Петрова П.П.",
            teacher_2="Сидоров С.С.",
            room_1="201",
            room_2="305",
        ),
        ScheduledLesson(
            day=1,
            global_slot=7,
            class_name="6А",
            subject="Математика",
            teacher_1="Иванова И.И.",
            room_1="101",
        ),
        ScheduledLesson(
            day=1,
            global_slot=8,
            class_name="6А",
            subject="История",
            teacher_1="Кузнецов К.К.",
            room_1="202",
        ),
    ]

    _assert_valid_pdf(export_schedule_pdf(lessons, classes))
    _assert_valid_pdf(export_schedule_pdf(lessons, classes, shift=1))
    _assert_valid_pdf(export_schedule_pdf(lessons, classes, shift=2))
    _assert_valid_pdf(export_schedule_pdf(lessons, classes, class_name="5А"))
    _assert_valid_pdf(export_schedule_pdf(lessons, classes, class_name="6А"))
    _assert_valid_pdf(export_schedule_pdf([], classes))

    mon = _next_monday_str()
    shortened = ShortenedDayConfig(date_str=mon, lesson_minutes=30, max_lessons=4, break_minutes=10)
    short_bells = get_day_bells(0, lesson_minutes=30, break_minutes=10, max_lessons=4)
    day_lessons = [
        ScheduledLesson(
            day=0,
            global_slot=1,
            class_name="5А",
            subject="Математика",
            teacher_1="Заменяющий З.З.",
            room_1="101",
            is_substituted=True,
            substitution_note="Замена: Заменяющий З.З.",
        ),
        ScheduledLesson(
            day=0,
            global_slot=8,
            class_name="6А",
            subject="История",
            teacher_1="Кузнецов К.К.",
            room_1="202",
        ),
    ]
    overrides = [
        DailyOverride(
            date_str=mon,
            class_name="5А",
            day=0,
            global_slot=1,
            action="replace",
            subject="Математика",
            new_teacher_1="Заменяющий З.З.",
            new_room_1="101",
        ),
        DailyOverride(
            date_str=mon,
            class_name="5А",
            day=0,
            global_slot=2,
            action="cancel",
            cancelled_group=1,
            reason="Болезнь",
        ),
    ]
    day_pdf = export_day_schedule_pdf(
        mon,
        day_lessons,
        overrides,
        classes[:2],
        short_bells,
        absent_teachers=["Иванова И.И."],
        shortened=shortened,
    )
    _assert_valid_pdf(day_pdf)


# ---------------------------------------------------------------------------
# 5. WebApp API (TestClient on temp SQLite DB) + JS syntax & UI markers
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_webapp_teacher_rules_planned_absences_and_pdf_api(tmp_path) -> None:
    token = "123456:ABCdefGHIjklMNOpqrsTUVwxyz"
    db_path = tmp_path / "s6_webapp.db"
    repo = SchoolRepository(db_path)
    await repo.init_db()

    classes = [SchoolClass(name="5А"), SchoolClass(name="6А")]
    rooms = [
        Room(number="101", floor=1, room_type="general"),
        Room(number="102", floor=1, room_type="general"),
        Room(number="201", floor=2, room_type="general"),
    ]
    teachers = [
        Teacher(name="Иванова И.И.", subjects=["Математика"], home_room="101", preferred_shift=1),
        Teacher(name="Петров П.П.", subjects=["История"], home_room="102", preferred_shift=2),
        Teacher(name="Сидоров С.С.", subjects=["Математика", "Физика"], home_room="201"),
    ]
    curriculum = [
        CurriculumItem(class_name="5А", subject="Математика", hours_per_week=2, teacher_1="Иванова И.И."),
        CurriculumItem(class_name="5А", subject="История", hours_per_week=2, teacher_1="Петров П.П."),
        CurriculumItem(class_name="6А", subject="Математика", hours_per_week=2, teacher_1="Сидоров С.С."),
    ]
    await repo.replace_school_data(classes, rooms, teachers, curriculum)

    master_lessons = [
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Математика", teacher_1="Иванова И.И.", room_1="101"),
        ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="История", teacher_1="Петров П.П.", room_1="102"),
        ScheduledLesson(day=0, global_slot=8, class_name="6А", subject="Математика", teacher_1="Сидоров С.С.", room_1="201"),
    ]
    canteen, _ = build_canteen_schedule(classes, 6)
    await repo.save_master_schedule(master_lessons, canteen)

    await repo.upsert_user(BotUser(user_id=999, role="admin", is_admin=True))
    await repo.upsert_user(BotUser(user_id=111, role="student", class_name="5А", is_admin=False))

    cfg = Config(bot_token=token, admin_ids={999}, db_path=db_path)
    dummy_bot = DummyBot()
    app = create_webapp(repo, cfg, bot=dummy_bot)

    admin_hdr = {"X-Telegram-Init-Data": build_test_init_data({"id": 999, "first_name": "Admin"}, token)}
    student_hdr = {"X-Telegram-Init-Data": build_test_init_data({"id": 111, "first_name": "Student"}, token)}
    mon_date = _next_monday_str()

    async with TestClient(TestServer(app)) as client:
        # 5a. POST /api/admin/year/teacher (unavailable_days + unavailable_slots) & visibility
        r_forb = await client.post(
            "/api/admin/year/teacher",
            json={"name": "Иванова И.И.", "unavailable_days": [4]},
            headers=student_hdr,
        )
        assert r_forb.status == 403

        r_tch = await client.post(
            "/api/admin/year/teacher",
            json={
                "name": "Иванова И.И.",
                "subjects": ["Математика"],
                "home_room": "101",
                "preferred_shift": 1,
                "unavailable_days": [3, 1],
                "unavailable_slots": ["0:10", "0:9", "2:3"],
            },
            headers=admin_hdr,
        )
        assert r_tch.status == 200
        tch_body = await r_tch.json()
        assert tch_body["teacher"]["unavailable_days"] == [1, 3]
        assert tch_body["teacher"]["unavailable_slots"] == ["0:9", "0:10", "2:3"]

        r_boot = await client.get("/api/bootstrap", headers=student_hdr)
        assert r_boot.status == 200
        boot_json = await r_boot.json()
        boot_iv = next(t for t in boot_json["teachers"] if t["name"] == "Иванова И.И.")
        assert boot_iv["unavailable_days"] == [1, 3]
        assert boot_iv["unavailable_slots"] == ["0:9", "0:10", "2:3"]

        r_year = await client.get("/api/admin/year", headers=admin_hdr)
        assert r_year.status == 200
        year_json = await r_year.json()
        year_iv = next(t for t in year_json["teachers"] if t["name"] == "Иванова И.И.")
        assert year_iv["unavailable_days"] == [1, 3]
        assert year_iv["unavailable_slots"] == ["0:9", "0:10", "2:3"]

        # 5b. GET/POST /api/admin/teacher-absences + /api/substitutions + /api/admin/day + /api/admin/absence/toggle
        r_pa_add = await client.post(
            "/api/admin/teacher-absences",
            json={
                "action": "add",
                "teacher_name": "Иванова И.И.",
                "date_from": mon_date,
                "date_to": mon_date,
                "reason": "Командировка",
            },
            headers=admin_hdr,
        )
        assert r_pa_add.status == 200
        pa_add_json = await r_pa_add.json()
        assert pa_add_json["ok"] is True
        pa_id = pa_add_json["item"]["id"]

        r_pa_list = await client.get(f"/api/admin/teacher-absences?on_date={mon_date}", headers=admin_hdr)
        assert r_pa_list.status == 200
        pa_items = (await r_pa_list.json())["items"]
        assert len(pa_items) == 1
        assert pa_items[0]["reason"] == "Командировка"

        assert (await client.get("/api/admin/teacher-absences?on_date=bad-date", headers=admin_hdr)).status == 400
        r_pa_bad = await client.post(
            "/api/admin/teacher-absences",
            json={
                "action": "add",
                "teacher_name": "Иванова И.И.",
                "date_from": "2026-12-20",
                "date_to": "2026-12-10",
            },
            headers=admin_hdr,
        )
        assert r_pa_bad.status == 400

        r_subs = await client.get(f"/api/substitutions?date={mon_date}")
        assert r_subs.status == 200
        subs_json = await r_subs.json()
        assert "Иванова И.И." in subs_json["absent_teachers"]
        assert len(subs_json["planned_absences"]) == 1

        r_day = await client.get(f"/api/admin/day?date={mon_date}", headers=admin_hdr)
        assert r_day.status == 200
        day_json = await r_day.json()
        assert "Иванова И.И." in day_json["absent_teachers"]
        assert len(day_json["planned_absences"]) == 1

        # Toggle while covered by planned absence -> returns planned_warning
        r_tog = await client.post(
            "/api/admin/absence/toggle",
            json={"date_str": mon_date, "teacher_name": "Иванова И.И."},
            headers=admin_hdr,
        )
        assert r_tog.status == 200
        tog_json = await r_tog.json()
        assert tog_json["planned_warning"] is not None
        assert "Командировка" in tog_json["planned_warning"]

        # Direct absence removal while planned absence still active -> also returns planned_warning
        await repo.add_teacher_absence(mon_date, "Иванова И.И.")
        r_tog_rm = await client.post(
            "/api/admin/absence/toggle",
            json={"date_str": mon_date, "teacher_name": "Иванова И.И."},
            headers=admin_hdr,
        )
        assert r_tog_rm.status == 200
        tog_rm_json = await r_tog_rm.json()
        assert tog_rm_json["planned_warning"] is not None
        assert "Иванова И.И." in tog_rm_json["absent_teachers"]

        # Delete planned absence
        r_pa_del = await client.post(
            "/api/admin/teacher-absences",
            json={"action": "delete", "id": pa_id},
            headers=admin_hdr,
        )
        assert r_pa_del.status == 200
        r_pa_empty = await client.get("/api/admin/teacher-absences", headers=admin_hdr)
        assert (await r_pa_empty.json())["items"] == []

        # 5c. Google Form script & CSV import (JSON + multipart + deduplication)
        r_gs_forb = await client.get("/api/admin/teachers/google-form-script", headers=student_hdr)
        assert r_gs_forb.status == 403

        r_gs = await client.get("/api/admin/teachers/google-form-script", headers=admin_hdr)
        assert r_gs.status == 200
        gs_text = await r_gs.text()
        assert "createTeacherPreferencesForm" in gs_text
        assert "Иванова И.И." in gs_text
        assert "google_form_teacher_rules.gs" in r_gs.headers.get("Content-Disposition", "")

        csv_json_text = (
            "ФИО учителя,Строгие выходные дни,Недоступные уроки,Плановый отпуск / командировки,Макс. уроков в день\n"
            'Петров П.П.,Пн,"Вт 0 ур.; Ср 1-2 ур.","2027-03-01..2027-03-05 Отпуск",5\n'
        )
        r_imp_json = await client.post(
            "/api/admin/teachers/import-rules-csv",
            json={"csv_text": csv_json_text},
            headers=admin_hdr,
        )
        assert r_imp_json.status == 200
        imp_json_body = await r_imp_json.json()
        assert imp_json_body["updated_count"] == 1
        assert imp_json_body["planned_absences_added"] == 1

        # Re-import identical rules -> idempotent (0 new planned absences added)
        r_imp_dup = await client.post(
            "/api/admin/teachers/import-rules-csv",
            json={"csv_text": csv_json_text},
            headers=admin_hdr,
        )
        assert r_imp_dup.status == 200
        imp_dup_body = await r_imp_dup.json()
        assert imp_dup_body["planned_absences_added"] == 0
        assert imp_dup_body["planned_absences_total"] == 1

        # Multipart CP1251 CSV upload
        csv_mp_bytes = (
            "ФИО учителя;Строгие выходные дни;Недоступные уроки;Плановый отпуск / командировки\n"
            "Сидоров С.С.;Пт;Пн 1-2 ур.;2027-04-10..2027-04-12 Курсы\n"
        ).encode("cp1251")
        form = aiohttp.FormData()
        form.add_field("file", csv_mp_bytes, filename="rules_cp1251.csv", content_type="text/csv")
        r_imp_mp = await client.post(
            "/api/admin/teachers/import-rules-csv",
            data=form,
            headers=admin_hdr,
        )
        assert r_imp_mp.status == 200
        imp_mp_body = await r_imp_mp.json()
        assert imp_mp_body["updated_names"] == ["Сидоров С.С."]
        assert imp_mp_body["planned_absences_added"] == 1

        # Verify persisted changes in DB
        all_pa = await repo.list_planned_absences()
        assert len(all_pa) == 2
        tch_db = {t.name: t for t in await repo.get_teachers()}
        assert tch_db["Петров П.П."].unavailable_slots == ["1:7", "2:8", "2:9"]
        assert tch_db["Сидоров С.С."].unavailable_slots == ["0:1", "0:2"]

        # 5d. PDF export routes: unauthenticated (401) + BOTH admin AND student/viewer (200)
        r_pdf_unauth = await client.get("/api/export/schedule.pdf")
        assert r_pdf_unauth.status == 401
        r_day_unauth = await client.get(f"/api/export/day.pdf?date={mon_date}")
        assert r_day_unauth.status == 401
        r_send_unauth = await client.post("/api/export/send-pdf", json={"mode": "schedule"})
        assert r_send_unauth.status == 401

        for role_hdr in (admin_hdr, student_hdr):
            r_sched_pdf = await client.get("/api/export/schedule.pdf?class_name=5%D0%90", headers=role_hdr)
            assert r_sched_pdf.status == 200
            assert r_sched_pdf.content_type == "application/pdf"
            _assert_valid_pdf(await r_sched_pdf.read())

            r_shift_pdf = await client.get("/api/export/schedule.pdf?shift=1", headers=role_hdr)
            assert r_shift_pdf.status == 200
            assert r_shift_pdf.content_type == "application/pdf"
            _assert_valid_pdf(await r_shift_pdf.read())

            r_day_pdf = await client.get(f"/api/export/day.pdf?date={mon_date}", headers=role_hdr)
            assert r_day_pdf.status == 200
            assert r_day_pdf.content_type == "application/pdf"
            _assert_valid_pdf(await r_day_pdf.read())

        # Invalid parameters
        assert (await client.get("/api/export/schedule.pdf?shift=3", headers=admin_hdr)).status == 400
        assert (await client.get("/api/export/schedule.pdf?class_name=99Z", headers=admin_hdr)).status == 404
        assert (await client.get("/api/export/day.pdf?date=2026-12-06", headers=admin_hdr)).status == 400

        # POST /api/export/send-pdf for BOTH admin and student roles + schedule & day modes
        r_send_admin = await client.post(
            "/api/export/send-pdf",
            json={"mode": "schedule", "class_name": "5А"},
            headers=admin_hdr,
        )
        assert r_send_admin.status == 200
        send_admin_json = await r_send_admin.json()
        assert send_admin_json["ok"] is True
        assert send_admin_json["mode"] == "schedule"

        r_send_student = await client.post(
            "/api/export/send-pdf",
            json={"mode": "day", "date": mon_date},
            headers=student_hdr,
        )
        assert r_send_student.status == 200
        send_student_json = await r_send_student.json()
        assert send_student_json["ok"] is True
        assert send_student_json["mode"] == "day"

        assert len(dummy_bot.sent_docs) == 2
        assert dummy_bot.sent_docs[0][0] == 999
        assert dummy_bot.sent_docs[1][0] == 111
        _assert_valid_pdf(dummy_bot.sent_docs[0][1].data)
        _assert_valid_pdf(dummy_bot.sent_docs[1][1].data)

        r_send_bad_mode = await client.post(
            "/api/export/send-pdf",
            json={"mode": "invalid"},
            headers=admin_hdr,
        )
        assert r_send_bad_mode.status == 400

    # When bot is unavailable (bot=None), send-pdf returns 503
    app_no_bot = create_webapp(repo, cfg, bot=None)
    async with TestClient(TestServer(app_no_bot)) as client_no_bot:
        r_no_bot = await client_no_bot.post(
            "/api/export/send-pdf",
            json={"mode": "schedule", "class_name": "5А"},
            headers=admin_hdr,
        )
        assert r_no_bot.status == 503


def _scan_js_functions(code: str) -> tuple[int, dict[str, list[tuple[int, int, int]]]]:
    """Scan JS code and return (final_brace_depth, {fn_name: [(start, end, decl_depth), ...]})."""
    n = len(code)
    i = 0
    depth = 0
    tpl_stack: list[str | int] = []
    prev_tok = ""
    pending_fn: tuple[str, int, int, int] | None = None
    active_fns: list[tuple[str, int, int, int]] = []
    spans: dict[str, list[tuple[int, int, int]]] = {}
    regex_prev = {"", "(", "[", "{", ",", ";", ":", "=", "!", "?", "&", "|", "kw", "op"}
    regex_kws = {"return", "typeof", "void", "delete", "throw", "case", "in", "of", "new", "else", "await", "yield"}

    while i < n:
        c = code[i]
        nxt = code[i + 1] if i + 1 < n else ""

        if tpl_stack and tpl_stack[-1] == "tpl":
            if c == "\\":
                i += 2
                continue
            if c == "`":
                tpl_stack.pop()
                prev_tok = "lit"
                i += 1
                continue
            if c == "$" and nxt == "{":
                tpl_stack.append(depth)
                depth += 1
                prev_tok = "{"
                i += 2
                continue
            i += 1
            continue

        if c == "/" and nxt == "/":
            j = code.find("\n", i)
            i = n if j == -1 else j + 1
            continue
        if c == "/" and nxt == "*":
            j = code.find("*/", i + 2)
            i = n if j == -1 else j + 2
            continue
        if c in ('"', "'"):
            q = c
            i += 1
            while i < n:
                if code[i] == "\\":
                    i += 2
                    continue
                if code[i] == q:
                    i += 1
                    break
                i += 1
            prev_tok = "lit"
            continue
        if c == "`":
            tpl_stack.append("tpl")
            i += 1
            continue
        if c == "/" and prev_tok in regex_prev:
            i += 1
            in_cc = False
            while i < n:
                if code[i] == "\\":
                    i += 2
                    continue
                if code[i] == "[":
                    in_cc = True
                elif code[i] == "]":
                    in_cc = False
                elif code[i] == "/" and not in_cc:
                    i += 1
                    break
                i += 1
            prev_tok = "lit"
            continue

        if c == "{":
            if pending_fn is not None and pending_fn[3] == 0:
                fname, fstart, fdepth, _ = pending_fn
                active_fns.append((fname, fstart, fdepth, depth))
                pending_fn = None
            depth += 1
            prev_tok = "{"
            i += 1
            continue

        if c == "}":
            depth -= 1
            if active_fns and active_fns[-1][3] == depth:
                fname, fstart, fdepth, _ = active_fns.pop()
                spans.setdefault(fname, []).append((fstart, i + 1, fdepth))
            if tpl_stack and isinstance(tpl_stack[-1], int) and depth == tpl_stack[-1]:
                tpl_stack.pop()
            prev_tok = "}"
            i += 1
            continue

        if pending_fn is not None:
            fname, fstart, fdepth, pdepth = pending_fn
            if c == "(":
                pending_fn = (fname, fstart, fdepth, pdepth + 1)
            elif c == ")":
                pending_fn = (fname, fstart, fdepth, max(0, pdepth - 1))

        if c.isalpha() or c in ("_", "$"):
            j = i + 1
            while j < n and (code[j].isalnum() or code[j] in ("_", "$")):
                j += 1
            word = code[i:j]
            if word == "function" and j < n and code[j].isspace():
                k = j
                while k < n and code[k].isspace():
                    k += 1
                m = k
                while m < n and (code[m].isalnum() or code[m] in ("_", "$")):
                    m += 1
                fname = code[k:m]
                if fname:
                    pending_fn = (fname, i, depth, 0)
            prev_tok = "kw" if word in regex_kws else "id"
            i = j
            continue

        if c in "+-*%<>^~":
            prev_tok = "op"
        elif not c.isspace():
            prev_tok = c
        i += 1

    return depth, spans


def test_webapp_stage06_ui_markers_and_js_syntax(tmp_path) -> None:
    static_dir = Path("src/webapp/static")
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")
    css_text = (static_dir / "css" / "app.css").read_text(encoding="utf-8")
    js_paths = sorted((static_dir / "js").glob("0*.js"), key=lambda p: p.name)
    js_parts = [p.read_text(encoding="utf-8") for p in js_paths]
    js_bundle = "\n;\n".join(js_parts)
    html = f"{index_html}\n{css_text}\n{js_bundle}"
    for marker in (
        "absentDropdown",
        "dayDatePicker",
        "plannedAbsencesCard",
        "googleFormCard",
        "exportPdfSafe",
    ):
        assert marker in html, f"Missing UI marker: {marker}"
    assert "<iframe" not in html.lower()
    assert ".picker-grid" not in html

    scripts = re.findall(r"<script>\s*(.*?)\s*</script>", index_html, flags=re.DOTALL) or js_parts
    assert len(scripts) >= 1

    node_bin = shutil.which("node")
    assert node_bin is not None, "Node.js binary is required for <script> syntax verification"

    assert len(js_paths) >= 1
    for js_path in js_paths:
        mod_proc = subprocess.run([node_bin, "--check", str(js_path)], capture_output=True, text=True, check=False)
        assert mod_proc.returncode == 0, f"JS syntax check failed in {js_path.name}: {mod_proc.stderr}"

    bundle_file = tmp_path / "stage06_bundle.js"
    bundle_file.write_text(js_bundle, encoding="utf-8")
    bundle_proc = subprocess.run([node_bin, "--check", str(bundle_file)], capture_output=True, text=True, check=False)
    assert bundle_proc.returncode == 0, f"JS syntax check failed in joined bundle: {bundle_proc.stderr}"
    bundle_depth, bundle_spans = _scan_js_functions(js_bundle)
    assert bundle_depth == 0, f"Unbalanced braces in joined bundle: depth={bundle_depth}"
    for required_fn in ("syncTeacherDraftFromForm", "buildYearEditorFormHtml", "renderDayRuleChipsHtml"):
        assert len(bundle_spans.get(required_fn, [])) == 1, f"Expected single bundle declaration of {required_fn}"
        assert bundle_spans[required_fn][0][2] == 0, f"{required_fn} must be top-level in joined bundle"

    all_spans: dict[str, list[tuple[str, int, int, int]]] = {}
    for idx, js_code in enumerate(scripts):
        js_file = tmp_path / f"stage06_inline_{idx}.js"
        js_file.write_text(js_code, encoding="utf-8")
        proc = subprocess.run([node_bin, "--check", str(js_file)], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, f"JS syntax check failed in script #{idx}: {proc.stderr}"

        final_depth, fn_spans = _scan_js_functions(js_code)
        assert final_depth == 0, f"Unbalanced braces in script #{idx}: depth={final_depth}"
        for fname, items in fn_spans.items():
            for start, end, decl_depth in items:
                all_spans.setdefault(fname, []).append((js_code, start, end, decl_depth))

    for required_fn in ("syncTeacherDraftFromForm", "buildYearEditorFormHtml", "renderDayRuleChipsHtml"):
        assert len(all_spans.get(required_fn, [])) == 1, f"Expected single declaration of {required_fn}"

    sync_js, sync_start, sync_end, sync_depth = all_spans["syncTeacherDraftFromForm"][0]
    build_js, build_start, build_end, build_depth = all_spans["buildYearEditorFormHtml"][0]
    chips_js, chips_start, chips_end, chips_depth = all_spans["renderDayRuleChipsHtml"][0]

    assert sync_depth == 0, f"syncTeacherDraftFromForm must be top-level (depth 0), got {sync_depth}"
    assert build_depth == 0, f"buildYearEditorFormHtml must be top-level (depth 0), got {build_depth}"
    assert sync_js is not build_js or sync_end < build_start or sync_start > build_end, (
        "syncTeacherDraftFromForm must be declared outside buildYearEditorFormHtml"
    )

    sync_src = sync_js[sync_start:sync_end]
    chips_src = chips_js[chips_start:chips_end]
    runtime_check = "\n".join(
        [
            "const assert = require('node:assert/strict');",
            "const esc = s => String(s ?? '');",
            "const formatDdMm = s => String(s ?? '');",
            "const S = {",
            "  subsData: {",
            "    planned_absences: [{ teacher_name: 'Иванова М.А.', date_from: '2026-09-01', date_to: '2026-09-05', reason: 'Отпуск' }],",
            "    absent_teachers: ['Иванова М.А.', 'Петров И.С.'],",
            "    shortened: null,",
            "  },",
            "  forbiddenTeachers: [],",
            "  cancelSlots: [],",
            "  pinnedSubstitutes: [],",
            "  yearEditObj: { kind: 'teacher', data: { name: 'Old', unavailable_days: [1], unavailable_slots: ['1:2'] } },",
            "};",
            "const formFields = new Map([",
            "  ['name', 'Сидоров А.В.'],",
            "  ['subjects', 'Физика'],",
            "  ['home_room', '305'],",
            "  ['homeroom_class', '9А'],",
            "  ['max_hours_per_day', '6'],",
            "  ['max_hours_per_week', '24'],",
            "  ['preferred_day_off', '4'],",
            "  ['preferred_shift', '1'],",
            "]);",
            "const document = {",
            "  getElementById(id) {",
            "    return id === 'yearEditForm' ? { dataset: { kind: 'teacher' } } : null;",
            "  },",
            "};",
            "class FormData { constructor() {} get(k) { return formFields.has(k) ? formFields.get(k) : null; } }",
            sync_src,
            chips_src,
            "syncTeacherDraftFromForm();",
            "assert.equal(S.yearEditObj.data.name, 'Сидоров А.В.');",
            "assert.equal(S.yearEditObj.data.max_hours_per_day, 6);",
            "assert.equal(S.yearEditObj.data.preferred_day_off, 4);",
            "assert.deepEqual(S.yearEditObj.data.unavailable_days, [1]);",
            "assert.deepEqual(S.yearEditObj.data.unavailable_slots, ['1:2']);",
            "const chipsHtml = renderDayRuleChipsHtml();",
            "assert.ok(chipsHtml.includes('🏖 Иванова М.А.'));",
            "assert.ok(!chipsHtml.includes('🤒 Иванова М.А.'));",
            "assert.ok(chipsHtml.includes('🤒 Петров И.С. ✕'));",
        ]
    )
    rt_file = tmp_path / "stage06_runtime_check.js"
    rt_file.write_text(runtime_check, encoding="utf-8")
    rt_proc = subprocess.run([node_bin, str(rt_file)], capture_output=True, text=True, check=False)
    assert rt_proc.returncode == 0, f"JS runtime behavior check failed: {rt_proc.stderr}"
