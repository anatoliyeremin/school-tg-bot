from __future__ import annotations

from collections import defaultdict

from src.data.school_seed import build_seed_data
from src.domain.constants import get_required_room_type, is_hard_specialized_room_type
from src.domain.models import CurriculumItem, Room, SchoolClass, SolverSettings, Teacher
from src.solver.scheduler import solve_schedule


def audit_hard_constraints(
    classes: list[SchoolClass],
    rooms: list[Room],
    teachers: list[Teacher],
    curriculum: list[CurriculumItem],
    lessons,
) -> list[str]:
    """Independent auditor verifying zero hard violations on any solved schedule."""
    errors: list[str] = []
    class_map = {c.name: c for c in classes}
    room_map = {r.number: r for r in rooms}
    teacher_map = {t.name: t for t in teachers}

    # 1. Class slot uniqueness, shift axiom, daily limit, zero student gaps
    cls_day_slots: dict[tuple[str, int], list[int]] = defaultdict(list)
    cls_subj_day: dict[tuple[str, str, int], int] = defaultdict(int)
    teacher_day_slot: dict[tuple[str, int, int], int] = defaultdict(int)
    room_day_slot: dict[tuple[str, int, int], int] = defaultdict(int)
    item_counts: dict[tuple[str, str], int] = defaultdict(int)

    for les in lessons:
        cls = class_map[les.class_name]
        if cls.shift == 1 and not (1 <= les.global_slot <= 8):
            errors.append(f"{cls.name} (1 смена) поставлен в слот {les.global_slot}")
        if cls.shift == 2 and not (7 <= les.global_slot <= 13):
            errors.append(f"{cls.name} (2 смена) поставлен в слот {les.global_slot}")

        cls_day_slots[(les.class_name, les.day)].append(les.global_slot)
        cls_subj_day[(les.class_name, les.subject, les.day)] += 1
        item_counts[(les.class_name, les.subject)] += 1

        teacher_day_slot[(les.teacher_1, les.day, les.global_slot)] += 1
        room_day_slot[(les.room_1, les.day, les.global_slot)] += 1

        req_type = get_required_room_type(les.subject)
        if is_hard_specialized_room_type(req_type):
            if not room_map[les.room_1].supports_type(req_type):
                errors.append(f"{les.class_name} {les.subject}: неспециализированный кабинет {les.room_1}")

        if les.is_split:
            if not les.teacher_2 or les.teacher_2 == les.teacher_1:
                errors.append(f"{les.class_name} {les.subject}: некорректное деление учителей")
            if not les.room_2 or les.room_2 == les.room_1:
                errors.append(f"{les.class_name} {les.subject}: при делении кабинеты совпадают ({les.room_1})")
            if les.teacher_2:
                teacher_day_slot[(les.teacher_2, les.day, les.global_slot)] += 1
            if les.room_2:
                room_day_slot[(les.room_2, les.day, les.global_slot)] += 1
                if is_hard_specialized_room_type(req_type) and not room_map[les.room_2].supports_type(req_type):
                    errors.append(f"{les.class_name} {les.subject} (2 гр.): неспец. кабинет {les.room_2}")

    # Check duplicates, daily caps, zero gaps
    for (c_name, day), slots in cls_day_slots.items():
        if len(slots) != len(set(slots)):
            errors.append(f"Накладка у класса {c_name} в день {day}")
        cls = class_map[c_name]
        if len(slots) > cls.max_lessons_per_day:
            errors.append(f"Превышен лимит уроков у {c_name} в день {day}: {len(slots)} > {cls.max_lessons_per_day}")
        s_sorted = sorted(slots)
        if (s_sorted[-1] - s_sorted[0] + 1) != len(s_sorted):
            errors.append(f"Обнаружено окно у класса {c_name} в день {day}: {s_sorted}")

    for (t_name, day, slot), cnt in teacher_day_slot.items():
        if cnt > 1:
            errors.append(f"Учитель {t_name} на 2 уроках одновременно (день={day}, слот={slot})")
        if day in teacher_map[t_name].unavailable_days:
            errors.append(f"Учитель {t_name} поставлен в недоступный день {day}")

    for (r_num, day, slot), cnt in room_day_slot.items():
        cap = room_map[r_num].capacity
        if cnt > cap:
            errors.append(f"Кабинет {r_num} перегружен (день={day}, слот={slot}): {cnt} > {cap}")

    for (c_name, subj, day), cnt in cls_subj_day.items():
        if cnt > 2:
            errors.append(f"Больше 2 одинаковых уроков {subj} у {c_name} в день {day}: {cnt}")

    # Exact curriculum weekly hours
    expected_hours: dict[tuple[str, str], int] = defaultdict(int)
    for item in curriculum:
        expected_hours[(item.class_name, item.subject)] += item.hours_per_week
    for key, exp in expected_hours.items():
        if item_counts[key] != exp:
            errors.append(f"Несовпадение часов {key}: {item_counts[key]} != {exp}")

    return errors


def test_unit_split_paired_spacing_and_preferences() -> None:
    classes = [SchoolClass(name="5А"), SchoolClass(name="6А")]
    rooms = [
        Room(number="203", floor=2, room_type="general"),
        Room(number="204", floor=2, room_type="general"),
        Room(number="115", floor=1, room_type="foreign_lang"),
        Room(number="117", floor=1, room_type="foreign_lang"),
        Room(number="317", floor=3, room_type="technology"),
        Room(number="158", floor=1, room_type="technology"),
        Room(number="243", floor=2, room_type="gym", capacity=2),
    ]
    teachers = [
        Teacher(name="Т1", home_room="203", preferred_day_off=4),
        Teacher(name="Т2", home_room="115"),
        Teacher(name="Т3", home_room="117"),
        Teacher(name="Т4", home_room="317"),
        Teacher(name="Т5", home_room="158"),
    ]
    curriculum = [
        CurriculumItem(class_name="5А", subject="Рус.яз.", hours_per_week=3, teacher_1="Т1"),  # 3 hrs -> Mon/Wed/Fri
        CurriculumItem(class_name="5А", subject="Ин.яз.", hours_per_week=2, teacher_1="Т2", is_split=True, teacher_2="Т3"),
        CurriculumItem(class_name="5А", subject="Труд(техн)", hours_per_week=2, teacher_1="Т4", is_split=True, teacher_2="Т5", is_paired=True),
        CurriculumItem(class_name="6А", subject="Ин.яз.", hours_per_week=2, teacher_1="Т2", is_split=True, teacher_2="Т3"),
    ]

    res = solve_schedule(classes, rooms, teachers, curriculum, SolverSettings(solver_time_limit=10))
    assert res.success, res.errors
    assert audit_hard_constraints(classes, rooms, teachers, curriculum, res.lessons) == []

    # 3 hrs of Рус.яз. in 5А should land on Mon(0), Wed(2), Fri(4) — OR wait, Т1 has preferred_day_off=4!
    # Because T1 strongly prefers Friday off (weight 1200 > spacing adj penalty 220), T1 should actually get Friday off!
    t1_days = {l.day for l in res.lessons if l.teacher_1 == "Т1"}
    assert 4 not in t1_days

    # Mandatory paired Труд(техн) in 5А must be consecutive on the same day
    tech = [l for l in res.lessons if l.class_name == "5А" and l.subject == "Труд(техн)"]
    assert len(tech) == 2
    assert tech[0].day == tech[1].day
    assert abs(tech[0].global_slot - tech[1].global_slot) == 1
    assert tech[0].room_1 != tech[0].room_2

    # 2 hrs Ин.яз. in 5А should be on separate non-adjacent days
    eng_5a = sorted([l.day for l in res.lessons if l.class_name == "5А" and l.subject == "Ин.яз."])
    assert len(eng_5a) == 2
    assert eng_5a[1] - eng_5a[0] >= 2


def test_unit_three_hours_mon_wed_fri() -> None:
    classes = [SchoolClass(name="5А")]
    rooms = [Room(number="115", room_type="foreign_lang"), Room(number="117", room_type="foreign_lang")]
    teachers = [Teacher(name="Е1", home_room="115"), Teacher(name="Е2", home_room="117")]
    curriculum = [CurriculumItem(class_name="5А", subject="Ин.яз.", hours_per_week=3, teacher_1="Е1", is_split=True, teacher_2="Е2")]
    res = solve_schedule(classes, rooms, teachers, curriculum, SolverSettings(solver_time_limit=5))
    assert res.success
    days = sorted(l.day for l in res.lessons)
    assert days == [0, 2, 4]


def test_full_45_class_real_school_solve() -> None:
    classes, rooms, teachers, curriculum = build_seed_data()
    res = solve_schedule(classes, rooms, teachers, curriculum, SolverSettings(solver_time_limit=15, canteen_tables=8))
    assert res.success, f"Errors: {res.errors}"
    assert res.metrics is not None
    assert res.metrics.solve_time_sec <= 22.0

    violations = audit_hard_constraints(classes, rooms, teachers, curriculum, res.lessons)
    assert violations == [], f"Found hard violations: {violations[:10]}"
    assert res.metrics.cross_shift_days == 0


def test_balanced_load_required_rooms_and_preserve_days() -> None:
    classes = [SchoolClass(name="5А")]
    rooms = [
        Room(number="203", floor=2, room_type="general"),
        Room(number="204", floor=2, room_type="general"),
        Room(number="305", floor=3, room_type="general"),
    ]
    teachers = [
        Teacher(name="Иванова", subjects=["Рус.яз."], home_room="203", max_hours_per_week=10, homeroom_class="5А"),
        Teacher(name="Петрова", subjects=["Матем."], home_room="204", max_hours_per_week=10),
    ]
    curriculum = [
        CurriculumItem(id=1, class_name="5А", subject="Рус.яз.", hours_per_week=5, teacher_1="Иванова", required_room_1="305"),
        CurriculumItem(id=2, class_name="5А", subject="Матем.", hours_per_week=5, teacher_1="Петрова"),
    ]

    res1 = solve_schedule(classes, rooms, teachers, curriculum, SolverSettings(solver_time_limit=10))
    assert res1.success, res1.errors
    assert audit_hard_constraints(classes, rooms, teachers, curriculum, res1.lessons) == []

    # 10 hours over 5 days -> exactly 2 lessons/day (diff == 0 <= 1) and Shift 1 starts at slot 1
    by_day: dict[int, list] = defaultdict(list)
    for les in res1.lessons:
        by_day[les.day].append(les)
        if les.subject == "Рус.яз.":
            assert les.room_1 == "305"
    assert all(len(v) == 2 for v in by_day.values())
    assert all(any(l.global_slot == 1 for l in v) for v in by_day.values())

    # Recalculate preserving days: every curriculum item's weekday counts stay identical
    orig_day_counts = defaultdict(int)
    for l in res1.lessons:
        orig_day_counts[(l.curriculum_id, l.day)] += 1

    res2 = solve_schedule(classes, rooms, teachers, curriculum, SolverSettings(solver_time_limit=10), preserve_days_from=res1.lessons)
    assert res2.success, res2.errors
    new_day_counts = defaultdict(int)
    for l in res2.lessons:
        new_day_counts[(l.curriculum_id, l.day)] += 1
    assert new_day_counts == orig_day_counts


def test_weekly_teacher_limit_validation() -> None:
    classes = [SchoolClass(name="5А")]
    rooms = [Room(number="203", room_type="general")]
    teachers = [Teacher(name="Иванова", max_hours_per_day=6, max_hours_per_week=4)]
    curriculum = [CurriculumItem(class_name="5А", subject="Рус.яз.", hours_per_week=5, teacher_1="Иванова")]
    res = solve_schedule(classes, rooms, teachers, curriculum)
    assert not res.success
    assert any("превышает лимит" in e for e in res.errors)
