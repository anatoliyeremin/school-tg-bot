from __future__ import annotations

from src.data.school_seed import build_seed_data
from src.domain.bells import (
    build_shortened_bells,
    get_day_bells,
    global_to_shift_lesson,
    shift_lesson_to_global,
)
from src.domain.constants import get_max_daily_lessons, get_shift_for_grade
from src.services.canteen import build_canteen_schedule


def test_shift_axioms_and_caps() -> None:
    for g in (5, 9, 10, 11):
        assert get_shift_for_grade(g) == 1
    for g in (6, 7, 8):
        assert get_shift_for_grade(g) == 2

    assert get_max_daily_lessons(5) == 6
    assert get_max_daily_lessons(6) == 6
    assert get_max_daily_lessons(7) == 7
    assert get_max_daily_lessons(8) == 7
    assert get_max_daily_lessons(9) == 7
    assert get_max_daily_lessons(10) == 8
    assert get_max_daily_lessons(11) == 8


def test_bells_overlap_and_conversion() -> None:
    tue = get_day_bells(1)
    assert tue[1].time_range == "08:00–08:40"
    assert tue[7].time_range == "13:00–13:40"
    assert tue[7].shift1_lesson == 7
    assert tue[7].shift2_lesson == 0
    assert tue[8].time_range == "14:00–14:40"
    assert tue[8].shift1_lesson == 8
    assert tue[8].shift2_lesson == 1
    assert tue[13].time_range == "18:15–18:55"

    assert global_to_shift_lesson(8, 1) == 8
    assert global_to_shift_lesson(8, 2) == 1
    assert shift_lesson_to_global(0, 2) == 7
    assert shift_lesson_to_global(6, 2) == 13


def test_shortened_bells_30min_max4() -> None:
    slots = build_shortened_bells(lesson_minutes=30, break_minutes=10, max_lessons=4)
    s1 = [s for s in slots if s.shift1_lesson is not None]
    s2 = [s for s in slots if s.shift2_lesson is not None]
    assert len(s1) == 4
    assert len(s2) == 4
    assert s1[0].time_range == "08:00–08:30"
    assert s1[3].time_range == "10:00–10:30"
    # 2nd shift starts cleanly after 1st shift without overlap
    assert s2[0].start >= "11:30"


def test_canteen_packing_younger_to_older_8_tables() -> None:
    classes, _, _, _ = build_seed_data()
    assignments, warnings = build_canteen_schedule(classes, tables_count=8)
    assert not warnings
    assert len(assignments) == len(classes) == 45

    for shift in (1, 2):
        expected_breaks = (2, 3, 4) if shift == 1 else (1, 2, 3)
        for brk in expected_breaks:
            in_brk = [a for a in assignments if a.shift == shift and a.break_number == brk]
            assert len(in_brk) <= 8

        # Verify monotonic non-decreasing grades across shift canteen breaks
        ordered = [a for a in assignments if a.shift == shift]
        ordered.sort(key=lambda a: (a.break_number, a.table_number))
        grades = [a.grade for a in ordered]
        assert grades == sorted(grades)
