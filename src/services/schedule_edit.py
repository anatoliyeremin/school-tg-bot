from __future__ import annotations

from collections import defaultdict
from typing import Iterable

from src.domain.bells import global_to_shift_lesson
from src.domain.constants import (
    DAY_SHORT_RU,
    ROOM_TYPE_LABELS_RU,
    get_allowed_slots_for_shift,
    get_max_daily_lessons,
    get_required_room_type,
    is_hard_specialized_room_type,
)
from src.domain.models import Room, ScheduledLesson, SchoolClass, Teacher
from src.services.substitutions import pick_free_room_for_slot, validate_and_build_swap


def _day_label(day: int) -> str:
    if 0 <= day < len(DAY_SHORT_RU):
        return DAY_SHORT_RU[day]
    return str(day)


def _format_room_item(room: Room, *, current_room: str) -> dict:
    return {
        "number": room.number,
        "floor": room.floor,
        "room_type": room.room_type,
        "room_type_label": ROOM_TYPE_LABELS_RU.get(room.room_type, room.room_type),
        "secondary_types": list(room.secondary_types),
        "capacity": room.capacity,
        "description": room.description,
        "is_current": room.number == current_room,
    }


def find_free_rooms_for_slot(
    lessons_in_slot: list[ScheduledLesson],
    rooms: list[Room],
    *,
    subject: str = "",
    current_room: str = "",
    exclude_room: str = "",
) -> dict:
    """
    Find all available rooms for a slot given `lessons_in_slot`, grouped by subject compatibility.
    Respects multi-capacity rooms (`used_counts[r] < r.capacity`) and `exclude_room` for split subgroups.
    """
    used_counts: dict[str, int] = defaultdict(int)
    for les in lessons_in_slot:
        if les.room_1:
            used_counts[les.room_1] += 1
        if les.room_2:
            used_counts[les.room_2] += 1

    req_type = get_required_room_type(subject)
    is_hard = is_hard_specialized_room_type(req_type)

    preferred: list[dict] = []
    regular: list[dict] = []
    other_specialized: list[dict] = []

    for room in sorted(rooms, key=lambda r: (r.floor, r.number)):
        if exclude_room and room.number == exclude_room:
            continue
        if used_counts[room.number] >= room.capacity:
            continue
        item = _format_room_item(room, current_room=current_room)
        if req_type != "general" and room.supports_type(req_type):
            preferred.append(item)
        elif room.room_type == "general":
            regular.append(item)
        else:
            other_specialized.append(item)

    return {
        "required_type": req_type,
        "required_type_label": ROOM_TYPE_LABELS_RU.get(req_type, req_type),
        "is_hard_specialized": is_hard,
        "preferred": preferred,
        "regular": regular,
        "other_specialized": other_specialized,
        "total_free": len(preferred) + len(regular) + len(other_specialized),
    }


def _lessons_at_day_slot(lessons: list[ScheduledLesson], day: int, slot: int) -> list[ScheduledLesson]:
    return [les for les in lessons if les.day == day and les.global_slot == slot]


def _busy_teacher_classes(lessons_at_slot: list[ScheduledLesson]) -> dict[str, list[str]]:
    busy: dict[str, list[str]] = defaultdict(list)
    for les in lessons_at_slot:
        busy[les.teacher_1].append(les.class_name)
        if les.is_split and les.teacher_2:
            busy[les.teacher_2].append(les.class_name)
    return busy


def _lesson_teachers(les: ScheduledLesson) -> set[str]:
    names: set[str] = set()
    if les.teacher_1:
        names.add(les.teacher_1)
    if les.is_split and les.teacher_2:
        names.add(les.teacher_2)
    return names


def _check_teacher_daily_limits(
    class_name: str,
    day_a: int,
    slot_a: int,
    day_b: int,
    slot_b: int,
    les_a: ScheduledLesson,
    les_b: ScheduledLesson | None,
    all_master_lessons: list[ScheduledLesson],
    teacher_map: dict[str, Teacher],
    conflicts: list[str],
) -> None:
    if day_a == day_b:
        return

    affected_teachers: list[str] = []
    for src_les in (les_a, les_b):
        if src_les is None:
            continue
        for t_name in (src_les.teacher_1, src_les.teacher_2 if src_les.is_split else ""):
            if t_name and t_name not in affected_teachers:
                affected_teachers.append(t_name)

    affected_set = set(affected_teachers)
    before_counts: dict[tuple[str, int], int] = defaultdict(int)
    other_counts: dict[tuple[str, int], int] = defaultdict(int)
    for les in all_master_lessons:
        if les.day not in (day_a, day_b):
            continue
        les_teachers = _lesson_teachers(les) & affected_set
        if not les_teachers:
            continue
        is_moving_slot = (
            les.class_name == class_name
            and ((les.day == day_a and les.global_slot == slot_a) or (les.day == day_b and les.global_slot == slot_b))
        )
        for t_name in les_teachers:
            before_counts[(t_name, les.day)] += 1
            if not is_moving_slot:
                other_counts[(t_name, les.day)] += 1

    teachers_a = _lesson_teachers(les_a)
    teachers_b = _lesson_teachers(les_b) if les_b is not None else set()

    for t_name in affected_teachers:
        t_obj = teacher_map.get(t_name)
        if t_obj is None or t_obj.max_hours_per_day <= 0:
            continue
        for target_day in (day_b, day_a):
            before_count = before_counts[(t_name, target_day)]
            added = 0
            if target_day == day_b and t_name in teachers_a:
                added += 1
            if target_day == day_a and t_name in teachers_b:
                added += 1
            after_count = other_counts[(t_name, target_day)] + added
            if after_count > before_count and after_count > t_obj.max_hours_per_day:
                conflicts.append(
                    f"{t_name}: превышен лимит уроков в день ({_day_label(target_day)}, {after_count} > {t_obj.max_hours_per_day})"
                )


def _check_lesson_teachers_at_destination(
    les: ScheduledLesson,
    dest_day: int,
    dest_slot: int,
    shift: int,
    busy_classes: dict[str, list[str]],
    teacher_map: dict[str, Teacher],
    conflicts: list[str],
) -> None:
    loc = global_to_shift_lesson(dest_slot, shift)
    d_lbl = _day_label(dest_day)
    teacher_names = [les.teacher_1]
    if les.is_split and les.teacher_2 and les.teacher_2 != les.teacher_1:
        teacher_names.append(les.teacher_2)

    for t_name in teacher_names:
        if t_name in busy_classes:
            cls_str = ", ".join(sorted(set(busy_classes[t_name])))
            conflicts.append(f"{t_name} занят ({d_lbl}, {loc} ур., {cls_str})")
            continue
        t_obj = teacher_map.get(t_name)
        if t_obj is None:
            continue
        if dest_day in t_obj.unavailable_days:
            conflicts.append(f"{t_name}: недоступный день ({d_lbl})")
        elif f"{dest_day}:{dest_slot}" in t_obj.unavailable_slots:
            conflicts.append(f"{t_name} недоступен ({d_lbl}, {loc} ур.)")


def _assign_destination_rooms(
    les: ScheduledLesson,
    others_at_dest: list[ScheduledLesson],
    dest_day: int,
    dest_slot: int,
    shift: int,
    rooms: list[Room],
    conflicts: list[str],
) -> tuple[str | None, str | None]:
    loc = global_to_shift_lesson(dest_slot, shift)
    d_lbl = _day_label(dest_day)

    def _no_room_msg(subj: str) -> str:
        req_type = get_required_room_type(subj)
        if is_hard_specialized_room_type(req_type):
            type_lbl = ROOM_TYPE_LABELS_RU.get(req_type, req_type)
            return f"нет свободного спецкабинета ({type_lbl}) для «{subj}» ({d_lbl}, {loc} ур.)"
        return f"нет свободного кабинета для «{subj}» ({d_lbl}, {loc} ур.)"

    r1 = pick_free_room_for_slot(les.subject, les.room_1, others_at_dest, dest_slot, rooms)
    if not r1:
        conflicts.append(_no_room_msg(les.subject))

    r2: str | None = None
    if les.is_split and (les.teacher_2 or les.room_2):
        subj2 = les.subject_2 or les.subject
        excluded = {r1} if r1 else None
        r2 = pick_free_room_for_slot(subj2, les.room_2, others_at_dest, dest_slot, rooms, exclude_rooms=excluded)
        if not r2:
            conflicts.append(_no_room_msg(subj2))

    return r1, r2


def _format_lesson_room_changes(
    les: ScheduledLesson,
    new_r1: str | None,
    new_r2: str | None,
) -> list[str]:
    changes: list[str] = []
    if new_r1 and new_r1 != les.room_1:
        lbl = f"{les.subject} (1 гр.)" if les.is_split else les.subject
        changes.append(f"{lbl}: каб. {les.room_1} → {new_r1}")
    if les.is_split and new_r2 and new_r2 != les.room_2:
        subj2 = les.subject_2 or les.subject
        changes.append(f"{subj2} (2 гр.): каб. {les.room_2 or '—'} → {new_r2}")
    return changes


def validate_and_prepare_master_swap(
    class_name: str,
    day_a: int,
    slot_a: int,
    day_b: int,
    slot_b: int,
    all_master_lessons: list[ScheduledLesson],
    rooms: list[Room],
    teachers: list[Teacher],
    school_class: SchoolClass,
) -> tuple[bool, dict, list[str]]:
    """
    Validate swapping two lessons `(day_a, slot_a)` <-> `(day_b, slot_b)` or moving lesson A
    to an empty slot `(day_b, slot_b)` in the master schedule.
    """
    if (day_a, slot_a) == (day_b, slot_b):
        return False, {}, ["Выберите два разных слота для переноса или обмена."]
    if not (0 <= day_a <= 4 and 0 <= day_b <= 4):
        return False, {}, ["День недели должен быть в диапазоне Пн–Пт (0..4)."]

    allowed_slots = set(get_allowed_slots_for_shift(school_class.shift))
    if slot_a not in allowed_slots or slot_b not in allowed_slots:
        return False, {}, [f"Слот вне границ {school_class.shift}-й смены для класса {class_name}."]

    les_a = next(
        (l for l in all_master_lessons if l.class_name == class_name and l.day == day_a and l.global_slot == slot_a),
        None,
    )
    if les_a is None:
        return False, {}, [f"Урок класса {class_name} ({_day_label(day_a)}, слот {slot_a}) не найден."]

    les_b = next(
        (l for l in all_master_lessons if l.class_name == class_name and l.day == day_b and l.global_slot == slot_b),
        None,
    )
    kind = "swap" if les_b is not None else "move"

    conflicts: list[str] = []

    # Check hypothetical class daily structure (max lessons, 0 gaps, shift-1 start at slot 1)
    class_slots_by_day: dict[int, set[int]] = defaultdict(set)
    for les in all_master_lessons:
        if les.class_name == class_name:
            class_slots_by_day[les.day].add(les.global_slot)
    if kind == "move":
        class_slots_by_day[day_a].discard(slot_a)
        class_slots_by_day[day_b].add(slot_b)

    grade_cap = get_max_daily_lessons(school_class.grade)
    daily_cap = min(school_class.max_lessons_per_day, grade_cap)
    for day_idx in sorted({day_a, day_b}):
        slots = sorted(class_slots_by_day[day_idx])
        if not slots:
            continue
        d_lbl = _day_label(day_idx)
        if len(slots) > school_class.max_lessons_per_day or len(slots) > grade_cap:
            conflicts.append(f"{d_lbl}: превышен лимит уроков в день ({len(slots)} > {daily_cap})")
        if slots != list(range(min(slots), max(slots) + 1)):
            conflicts.append(f"{d_lbl}: у класса {class_name} появляется «окно» в расписании")
        if school_class.shift == 1 and min(slots) != 1:
            conflicts.append(f"{d_lbl}: в 1-й смене уроки должны начинаться с 1-го урока")

    others = [
        les for les in all_master_lessons
        if not (
            les.class_name == class_name
            and ((les.day == day_a and les.global_slot == slot_a) or (les.day == day_b and les.global_slot == slot_b))
        )
    ]

    teacher_map = {t.name: t for t in teachers}
    others_at_b = _lessons_at_day_slot(others, day_b, slot_b)
    others_at_a = _lessons_at_day_slot(others, day_a, slot_a)

    busy_b = _busy_teacher_classes(others_at_b)
    _check_lesson_teachers_at_destination(les_a, day_b, slot_b, school_class.shift, busy_b, teacher_map, conflicts)

    if les_b is not None:
        busy_a = _busy_teacher_classes(others_at_a)
        _check_lesson_teachers_at_destination(les_b, day_a, slot_a, school_class.shift, busy_a, teacher_map, conflicts)

    _check_teacher_daily_limits(
        class_name,
        day_a,
        slot_a,
        day_b,
        slot_b,
        les_a,
        les_b,
        all_master_lessons,
        teacher_map,
        conflicts,
    )

    new_room_a1, new_room_a2 = _assign_destination_rooms(
        les_a, others_at_b, day_b, slot_b, school_class.shift, rooms, conflicts
    )
    new_room_b1: str | None = None
    new_room_b2: str | None = None
    if les_b is not None:
        new_room_b1, new_room_b2 = _assign_destination_rooms(
            les_b, others_at_a, day_a, slot_a, school_class.shift, rooms, conflicts
        )

    if conflicts:
        return False, {}, conflicts

    room_changes = _format_lesson_room_changes(les_a, new_room_a1, new_room_a2)
    if les_b is not None:
        room_changes.extend(_format_lesson_room_changes(les_b, new_room_b1, new_room_b2))

    return (
        True,
        {
            "kind": kind,
            "new_room_a1": new_room_a1,
            "new_room_a2": new_room_a2,
            "new_room_b1": new_room_b1,
            "new_room_b2": new_room_b2,
            "room_changes": room_changes,
        },
        [],
    )


def compute_valid_swap_targets(
    class_name: str,
    day_a: int,
    slot_a: int,
    all_lessons: list[ScheduledLesson],
    rooms: list[Room],
    teachers: list[Teacher],
    school_class: SchoolClass,
    *,
    scope: str = "master",
    fixed_day_only: int | None = None,
) -> dict:
    """
    Evaluate all candidate `(day, slot)` swap/move targets for lesson `(class_name, day_a, slot_a)`.
    Returns `{"valid": [{"day", "slot", "kind", "room_changes"}], "invalid": [{"day", "slot", "reason"}]}`.
    """
    allowed_slots = get_allowed_slots_for_shift(school_class.shift)
    valid: list[dict] = []
    invalid: list[dict] = []

    if scope == "day":
        target_day = fixed_day_only if fixed_day_only is not None else day_a
        day_lessons = [les for les in all_lessons if les.day == target_day]
        les_a = next((l for l in day_lessons if l.class_name == class_name and l.global_slot == slot_a), None)
        by_slot = {l.global_slot: l for l in day_lessons if l.class_name == class_name}
        for slot_b in allowed_slots:
            if slot_b == slot_a or slot_b not in by_slot:
                continue
            ok, ovs, msgs = validate_and_build_swap(
                "",
                class_name,
                slot_a,
                slot_b,
                day_lessons,
                rooms,
                teachers=teachers,
            )
            if ok and les_a is not None:
                les_b = by_slot[slot_b]
                ov_at_a, ov_at_b = ovs[0], ovs[1]
                room_changes = _format_lesson_room_changes(les_a, ov_at_b.new_room_1, ov_at_b.new_room_2)
                room_changes.extend(_format_lesson_room_changes(les_b, ov_at_a.new_room_1, ov_at_a.new_room_2))
                valid.append({"day": target_day, "slot": slot_b, "kind": "swap", "room_changes": room_changes})
            else:
                invalid.append({"day": target_day, "slot": slot_b, "reason": "; ".join(msgs)})
        return {"valid": valid, "invalid": invalid}

    if scope != "master":
        raise ValueError(f"Неизвестный режим scope: {scope!r}")

    days_to_check = [fixed_day_only] if fixed_day_only is not None else [0, 1, 2, 3, 4]
    for day_b in days_to_check:
        for slot_b in allowed_slots:
            if (day_b, slot_b) == (day_a, slot_a):
                continue
            ok, info, reasons = validate_and_prepare_master_swap(
                class_name,
                day_a,
                slot_a,
                day_b,
                slot_b,
                all_lessons,
                rooms,
                teachers,
                school_class,
            )
            if ok:
                valid.append(
                    {
                        "day": day_b,
                        "slot": slot_b,
                        "kind": info["kind"],
                        "room_changes": info["room_changes"],
                    }
                )
            else:
                invalid.append({"day": day_b, "slot": slot_b, "reason": "; ".join(reasons)})

    return {"valid": valid, "invalid": invalid}


def find_free_teachers_for_slot(
    lessons_in_slot: list[ScheduledLesson],
    all_day_lessons: list[ScheduledLesson],
    teachers: list[Teacher],
    *,
    day: int,
    slot: int,
    subject: str = "",
    current_teacher: str = "",
    exclude_teacher: str = "",
    absent_teachers: Iterable[str] | None = None,
) -> dict:
    """Classify all teachers for a target (day, slot) into specialists, other free, and busy/unavailable with reasons."""
    busy_map = _busy_teacher_classes(lessons_in_slot)
    day_load: dict[str, int] = defaultdict(int)
    for les in all_day_lessons:
        if les.day != day:
            continue
        for t_name in _lesson_teachers(les):
            day_load[t_name] += 1

    absent_set = set(absent_teachers or ())
    slot_key = f"{day}:{slot}"
    subj_cf = subject.strip().casefold()

    subject_specialists: list[dict] = []
    other_free: list[dict] = []
    busy_or_unavailable: list[dict] = []

    for teacher in sorted(teachers, key=lambda t: t.name):
        is_spec = bool(subj_cf and any(s.strip().casefold() == subj_cf for s in teacher.subjects))
        load = day_load.get(teacher.name, 0)
        item = {
            "name": teacher.name,
            "subjects": list(teacher.subjects),
            "home_room": teacher.home_room or "",
            "day_load": load,
            "max_hours_per_day": teacher.max_hours_per_day,
            "is_current": teacher.name == current_teacher,
            "is_specialist": is_spec,
        }

        reason = ""
        if exclude_teacher and teacher.name == exclude_teacher:
            reason = "Ведёт другую подгруппу"
        elif teacher.name in absent_set:
            reason = "Отсутствует"
        elif teacher.name in busy_map and (teacher.name != current_teacher or len(busy_map[teacher.name]) > 1):
            busy_classes = busy_map[teacher.name]
            reason = f"Ведёт урок в {', '.join(busy_classes)}"
        elif day in teacher.unavailable_days:
            reason = "Методический/выходной день"
        elif slot_key in teacher.unavailable_slots:
            reason = "Запрещённый слот"
        elif teacher.max_hours_per_day > 0 and teacher.name != current_teacher and load >= teacher.max_hours_per_day:
            reason = "Достигнут лимит часов/день"

        if reason:
            busy_or_unavailable.append({**item, "reason": reason})
        elif is_spec:
            subject_specialists.append(item)
        else:
            other_free.append(item)

    return {
        "subject": subject,
        "subject_specialists": subject_specialists,
        "other_free": other_free,
        "busy_or_unavailable": busy_or_unavailable,
        "total_free": len(subject_specialists) + len(other_free),
    }
