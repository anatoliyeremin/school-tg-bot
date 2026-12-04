from __future__ import annotations

from src.domain.models import Room, ScheduledLesson, SchoolClass, ShortenedDayConfig, Teacher
from src.services.schedule_view import apply_overrides_and_shortened
from src.services.substitutions import (
    auto_resolve_absences,
    build_cancel_override,
    compact_class_day,
    find_affected_lessons,
    leave_classes_without_replacement,
    rank_candidates_for_lessons,
    rank_substitute_candidates,
    validate_and_build_swap,
)


def test_substitution_ranking_and_compaction() -> None:
    rooms = [
        Room(number="203", room_type="general"),
        Room(number="204", room_type="general"),
        Room(number="402", room_type="general"),
        Room(number="303", room_type="general"),
    ]
    teachers = [
        Teacher(name="Больной", subjects=["Матем."], home_room="402"),
        Teacher(name="Коллега_Матем", subjects=["Матем."], home_room="403"),
        Teacher(name="Историк_В_Смене", subjects=["История"], home_room="303"),
    ]
    # 5А has slots 1..4 on Monday (day=0):
    # 1: Больной (Матем.), 2: Больной (Матем.), 3: Историк_В_Смене (История), 4: Свободный учитель (Литерат.)
    # Wait: put Историк_В_Смене in 5Б at slot 2 so he's in the shift and free at slot 1
    day_lessons = [
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Матем.", teacher_1="Больной", room_1="402"),
        ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Матем.", teacher_1="Больной", room_1="402"),
        ScheduledLesson(day=0, global_slot=3, class_name="5А", subject="Рус.яз.", teacher_1="Русист", room_1="203"),
        ScheduledLesson(day=0, global_slot=4, class_name="5А", subject="Литерат.", teacher_1="Русист", room_1="203"),
        ScheduledLesson(day=0, global_slot=2, class_name="5Б", subject="История", teacher_1="Историк_В_Смене", room_1="303"),
    ]

    affected = find_affected_lessons(day_lessons, {"Больной"})
    assert len(affected) == 2

    cands = rank_substitute_candidates(affected[0], day_lessons, teachers, rooms, {"Больной"})
    assert cands[0].teacher_name == "Коллега_Матем"

    # Now simulate cancelling both math lessons (1 and 2) -> slots 3 and 4 remain -> compact should pull them to 1 and 2!
    cancels = [
        build_cancel_override("2026-12-07", affected[0]),
        build_cancel_override("2026-12-07", affected[1]),
    ]
    after_cancel, _ = apply_overrides_and_shortened(day_lessons, cancels, None, {"5А": SchoolClass(name="5А")})
    comp_ovs, notes = compact_class_day("2026-12-07", "5А", after_cancel, rooms)
    assert len(notes) >= 2

    final_lessons, _ = apply_overrides_and_shortened(day_lessons, cancels + comp_ovs, None, {"5А": SchoolClass(name="5А")})
    slots_5a = sorted(l.global_slot for l in final_lessons if l.class_name == "5А")
    assert slots_5a == [1, 2]


def test_auto_resolve_and_shortened_day_overlay() -> None:
    rooms = [Room(number="203", room_type="general"), Room(number="204", room_type="general")]
    teachers = [Teacher(name="Больной", subjects=["Рус.яз."], home_room="203")]
    master = [
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Рус.яз.", teacher_1="Больной", room_1="203"),
        ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Литерат.", teacher_1="Другой", room_1="204"),
        ScheduledLesson(day=0, global_slot=3, class_name="5А", subject="История", teacher_1="Другой2", room_1="203"),
        ScheduledLesson(day=0, global_slot=4, class_name="5А", subject="Матем.", teacher_1="Другой3", room_1="204"),
        ScheduledLesson(day=0, global_slot=5, class_name="5А", subject="Биология", teacher_1="Другой4", room_1="203"),
        ScheduledLesson(day=0, global_slot=6, class_name="5А", subject="Ф/К", teacher_1="Другой5", room_1="204"),
    ]
    # No substitutes available -> auto_resolve cancels slot 1 and compacts slots 2..6 up!
    ovs, _ = auto_resolve_absences("2026-12-07", {"Больной"}, master, teachers, rooms)
    shortened = ShortenedDayConfig(date_str="2026-12-07", lesson_minutes=30, max_lessons=4)
    eff, bells = apply_overrides_and_shortened(master, ovs, shortened, {"5А": SchoolClass(name="5А")})

    # Trimmed to at most 4 lessons, 30 min each, starting at slot 1
    assert len(eff) == 4
    assert [l.global_slot for l in eff] == [1, 2, 3, 4]
    assert bells[1].time_range == "08:00–08:30"
    assert bells[4].time_range == "10:00–10:30"
    # Master unchanged
    assert len(master) == 6


def test_grouped_candidates_partial_subgroup_and_swap() -> None:
    rooms = [
        Room(number="115", room_type="foreign_lang"),
        Room(number="117", room_type="foreign_lang"),
        Room(number="203", room_type="general"),
        Room(number="204", room_type="general"),
    ]
    teachers = [
        Teacher(name="Больной_Англ", subjects=["Ин.яз."], home_room="115"),
        Teacher(name="Мария_Англ", subjects=["Ин.яз."], home_room="117", max_hours_per_day=1),
        Teacher(name="Олег_Рус", subjects=["Рус.яз."], home_room="203", max_hours_per_day=6),
    ]
    day_lessons = [
        # Slot 1: split English (Больной_Англ + Мария_Англ busy here -> so Мария cannot take slot 1!)
        ScheduledLesson(
            day=0, global_slot=1, class_name="5А", subject="Ин.яз.",
            teacher_1="Больной_Англ", room_1="115",
            is_split=True, subject_2="Ин.яз.", teacher_2="Мария_Англ", room_2="117",
        ),
        # Slot 2: Больной_Англ teaches 5Б alone
        ScheduledLesson(day=0, global_slot=2, class_name="5Б", subject="Ин.яз.", teacher_1="Больной_Англ", room_1="115"),
        # Slot 3: Олег_Рус teaches 5А Рус.яз. (so he is free at slots 1 and 2!)
        ScheduledLesson(day=0, global_slot=3, class_name="5А", subject="Рус.яз.", teacher_1="Олег_Рус", room_1="203"),
    ]

    targets = [day_lessons[0], day_lessons[1]]
    all_cands, part_cands = rank_candidates_for_lessons(targets, day_lessons, teachers, rooms, {"Больной_Англ"})
    # Олег_Рус is free at both slots 1 and 2 -> in all_cands with non-blocking profile warning!
    assert [c.teacher_name for c in all_cands] == ["Олег_Рус"]
    assert "непрофильный предмет" in all_cands[0].warnings
    # Мария_Англ is busy at slot 1 -> in partial_cands for slot 2 ONLY, with limit warning (1 + 1 > 1)!
    assert [c.teacher_name for c in part_cands] == ["Мария_Англ"]
    assert part_cands[0].available_local_slots == [2]
    assert part_cands[0].exceeds_daily_limit is True

    # Leave 5А without replacement: slot 1 is split and only Больной_Англ is absent -> 2nd group (Мария_Англ) stays!
    no_rep_ovs, _ = leave_classes_without_replacement("2026-12-07", {"5А"}, {"Больной_Англ"}, day_lessons, rooms)
    eff_no_rep, _ = apply_overrides_and_shortened(day_lessons, no_rep_ovs, None, {"5А": SchoolClass(name="5А")})
    les_5a_s1 = next(l for l in eff_no_rep if l.class_name == "5А" and l.global_slot == 1)
    assert les_5a_s1.is_split is False
    assert les_5a_s1.teacher_1 == "Мария_Англ"

    # Swap slots 1 and 3 for 5А -> conflict because Мария_Англ has slot 1 (fine at 3) and Олег_Рус is busy? No, both free!
    ok_swap, swap_ovs, _ = validate_and_build_swap("2026-12-07", "5А", 1, 3, day_lessons, rooms)
    assert ok_swap is True and len(swap_ovs) == 2

    # Conflict test: add Олег_Рус teaching 5В at slot 1 -> swapping 5А slot 1 <-> slot 3 must fail!
    conflict_lessons = day_lessons + [
        ScheduledLesson(day=0, global_slot=1, class_name="5В", subject="Рус.яз.", teacher_1="Олег_Рус", room_1="204"),
    ]
    ok_bad, _, msgs = validate_and_build_swap("2026-12-07", "5А", 1, 3, conflict_lessons, rooms)
    assert ok_bad is False and any("Олег_Рус" in m for m in msgs)
