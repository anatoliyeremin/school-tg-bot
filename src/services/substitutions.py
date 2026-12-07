from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from src.domain.constants import (
    SHIFT_1_SLOTS,
    SHIFT_2_PREFERRED_START_SLOT,
    SHIFT_2_SLOTS,
    get_required_room_type,
    get_shift_for_grade,
    is_hard_specialized_room_type,
    parse_grade_from_class_name,
)
from src.domain.models import DailyOverride, Room, ScheduledLesson, Teacher


@dataclass
class SubstituteCandidate:
    teacher_name: str
    room_number: str
    score: int
    reason: str


def find_affected_lessons(
    lessons: list[ScheduledLesson],
    absent_teachers: set[str],
) -> list[ScheduledLesson]:
    return sorted(
        [l for l in lessons if l.teacher_1 in absent_teachers or (l.teacher_2 and l.teacher_2 in absent_teachers)],
        key=lambda l: (l.global_slot, l.class_name),
    )


def _busy_teachers_at_slot(lessons: list[ScheduledLesson], slot: int) -> set[str]:
    busy: set[str] = set()
    for l in lessons:
        if l.global_slot == slot:
            busy.add(l.teacher_1)
            if l.teacher_2:
                busy.add(l.teacher_2)
    return busy


def _room_usage_at_slot(lessons: list[ScheduledLesson], slot: int) -> dict[str, int]:
    usage: dict[str, int] = defaultdict(int)
    for l in lessons:
        if l.global_slot == slot:
            usage[l.room_1] += 1
            if l.room_2:
                usage[l.room_2] += 1
    return usage


def pick_free_room_for_slot(
    subject: str,
    preferred_room: str | None,
    day_lessons: list[ScheduledLesson],
    slot: int,
    rooms: list[Room],
    exclude_rooms: set[str] | None = None,
) -> str | None:
    req_type = get_required_room_type(subject)
    hard_spec = is_hard_specialized_room_type(req_type)
    usage = _room_usage_at_slot(day_lessons, slot)
    excluded = exclude_rooms or set()

    candidates: list[tuple[int, str]] = []
    for r in rooms:
        if r.number in excluded:
            continue
        if usage[r.number] >= r.capacity:
            continue
        if hard_spec and not r.supports_type(req_type):
            continue
        score = 0
        if preferred_room and r.number == preferred_room:
            score += 100
        if req_type != "general" and r.supports_type(req_type):
            score += 30
        if r.room_type == "general":
            score += 5
        candidates.append((score, r.number))

    if not candidates:
        return None
    candidates.sort(key=lambda pair: (-pair[0], pair[1]))
    return candidates[0][1]


def rank_substitute_candidates(
    lesson: ScheduledLesson,
    day_lessons: list[ScheduledLesson],
    teachers: list[Teacher],
    rooms: list[Room],
    absent_teachers: set[str],
    *,
    for_group: int = 1,
) -> list[SubstituteCandidate]:
    """
    Rank available teachers to substitute for `lesson` at `lesson.global_slot`.
    Priority:
      1. Same subject + already has lessons in the same shift (no extra commute)
      2. Same subject + free at this slot
      3. Different subject + already in same shift
      4. Any free teacher
    """
    busy = _busy_teachers_at_slot(day_lessons, lesson.global_slot)
    target_shift = get_shift_for_grade(parse_grade_from_class_name(lesson.class_name))
    shift_slots = set(SHIFT_1_SLOTS if target_shift == 1 else SHIFT_2_SLOTS)
    target_subject = lesson.subject if for_group == 1 else (lesson.subject_2 or lesson.subject)

    # Which teachers already work in this shift today
    in_shift: set[str] = set()
    for l in day_lessons:
        if l.global_slot in shift_slots:
            in_shift.add(l.teacher_1)
            if l.teacher_2:
                in_shift.add(l.teacher_2)

    excluded_rooms = {lesson.room_2} if (for_group == 1 and lesson.room_2) else ({lesson.room_1} if for_group == 2 else set())
    current_room = lesson.room_1 if for_group == 1 else lesson.room_2

    candidates: list[SubstituteCandidate] = []
    for t in teachers:
        if t.name in absent_teachers or t.name in busy:
            continue
        if lesson.day in t.unavailable_days:
            continue
        if f"{lesson.day}:{lesson.global_slot}" in t.unavailable_slots:
            continue

        same_subj = target_subject in t.subjects
        same_shift = t.name in in_shift

        room = pick_free_room_for_slot(
            target_subject,
            t.home_room or current_room,
            day_lessons,
            lesson.global_slot,
            rooms,
            exclude_rooms=excluded_rooms,
        )
        if not room:
            continue

        score = 0
        tags: list[str] = []
        if same_subj:
            score += 100
            tags.append("профильный предмет")
        else:
            tags.append("свободен")
        if same_shift:
            score += 30
            tags.append("уже в смене")
        if t.home_room == room:
            score += 10

        candidates.append(
            SubstituteCandidate(
                teacher_name=t.name,
                room_number=room,
                score=score,
                reason=", ".join(tags),
            )
        )

    candidates.sort(key=lambda c: (-c.score, c.teacher_name))
    return candidates


def build_replace_override(
    date_str: str,
    lesson: ScheduledLesson,
    sub_teacher_1: str | None = None,
    sub_room_1: str | None = None,
    sub_teacher_2: str | None = None,
    sub_room_2: str | None = None,
    reason: str = "Замена",
) -> DailyOverride:
    return DailyOverride(
        date_str=date_str,
        class_name=lesson.class_name,
        day=lesson.day,
        global_slot=lesson.global_slot,
        action="replace",
        subject=lesson.subject,
        subject_2=lesson.subject_2,
        is_split=lesson.is_split,
        new_teacher_1=sub_teacher_1 or lesson.teacher_1,
        new_room_1=sub_room_1 or lesson.room_1,
        new_teacher_2=sub_teacher_2 if lesson.is_split else None,
        new_room_2=sub_room_2 if lesson.is_split else None,
        original_slot=lesson.global_slot,
        reason=reason,
    )


def build_room_change_override(
    date_str: str,
    lesson: ScheduledLesson,
    *,
    new_room_1: str | None = None,
    new_room_2: str | None = None,
    reason: str = "",
) -> DailyOverride:
    """Build a 'replace' DailyOverride that updates room(s) while preserving subject and teachers."""
    r1 = (new_room_1.strip() if new_room_1 is not None else "") or lesson.room_1
    r2 = ((new_room_2.strip() if new_room_2 is not None else "") or lesson.room_2) if lesson.is_split else None
    return DailyOverride(
        date_str=date_str,
        class_name=lesson.class_name,
        day=lesson.day,
        global_slot=lesson.global_slot,
        action="replace",
        subject=lesson.subject,
        subject_2=lesson.subject_2,
        is_split=lesson.is_split,
        new_teacher_1=lesson.teacher_1,
        new_room_1=r1,
        new_teacher_2=lesson.teacher_2 if lesson.is_split else None,
        new_room_2=r2,
        original_slot=lesson.global_slot,
        reason=reason.strip() or "Смена кабинета",
    )


def build_teacher_change_override(
    lesson: ScheduledLesson,
    new_teacher: str,
    *,
    date_str: str,
    group: int = 1,
    existing_override: DailyOverride | None = None,
    reason: str = "Смена учителя",
) -> DailyOverride:
    """Build a 'replace' DailyOverride updating teacher_1 or teacher_2 while preserving rooms and other subgroup."""
    t_clean = new_teacher.strip()
    base_t1 = (existing_override.new_teacher_1 if existing_override else None) or lesson.teacher_1
    base_t2 = ((existing_override.new_teacher_2 if existing_override else None) or lesson.teacher_2) if lesson.is_split else None
    base_r1 = (existing_override.new_room_1 if existing_override else None) or lesson.room_1
    base_r2 = ((existing_override.new_room_2 if existing_override else None) or lesson.room_2) if lesson.is_split else None
    if lesson.is_split and group == 2:
        t1 = base_t1
        t2 = t_clean or base_t2
    else:
        t1 = t_clean or base_t1
        t2 = base_t2
    return DailyOverride(
        date_str=date_str,
        class_name=lesson.class_name,
        day=lesson.day,
        global_slot=lesson.global_slot,
        action="replace",
        subject=lesson.subject,
        subject_2=lesson.subject_2,
        is_split=lesson.is_split,
        new_teacher_1=t1,
        new_room_1=base_r1,
        new_teacher_2=t2 if lesson.is_split else None,
        new_room_2=base_r2 if lesson.is_split else None,
        original_slot=lesson.global_slot,
        reason=reason.strip() or "Смена учителя",
    )


def build_cancel_override(
    date_str: str,
    lesson: ScheduledLesson,
    reason: str = "Отмена (болезнь учителя)",
    *,
    cancelled_group: int | None = None,
) -> DailyOverride:
    return DailyOverride(
        date_str=date_str,
        class_name=lesson.class_name,
        day=lesson.day,
        global_slot=lesson.global_slot,
        action="cancel",
        subject=lesson.subject,
        subject_2=lesson.subject_2,
        is_split=lesson.is_split,
        original_slot=lesson.global_slot,
        cancelled_group=cancelled_group,
        reason=reason,
    )


def compact_class_day(
    date_str: str,
    class_name: str,
    all_day_lessons: list[ScheduledLesson],
    rooms: list[Room],
) -> tuple[list[DailyOverride], list[str]]:
    """
    Eliminate gaps (or pull lessons up if leading lessons were cancelled) for a single class on `date_str`.
    Checks teacher and room availability across `all_day_lessons` before moving any lesson.
    Returns (list of DailyOverride move_out/move_in, human-readable summary lines).
    """
    cls_lessons = sorted([l for l in all_day_lessons if l.class_name == class_name], key=lambda l: l.global_slot)
    if len(cls_lessons) <= 1:
        return [], []

    shift = get_shift_for_grade(parse_grade_from_class_name(class_name))
    preferred_start = 1 if shift == 1 else SHIFT_2_PREFERRED_START_SLOT

    # Work on a mutable copy of all_day_lessons so conflict checks stay exact
    sim_lessons = [l.model_copy(deep=True) for l in all_day_lessons]
    overrides: list[DailyOverride] = []
    notes: list[str] = []

    def can_place_lesson_at(les: ScheduledLesson, target_slot: int) -> tuple[bool, str | None, str | None]:
        busy = _busy_teachers_at_slot(sim_lessons, target_slot)
        if les.teacher_1 in busy or (les.teacher_2 and les.teacher_2 in busy):
            return False, None, None
        # Check if class already occupies target_slot
        if any(x.class_name == class_name and x.global_slot == target_slot for x in sim_lessons):
            return False, None, None

        r1 = pick_free_room_for_slot(les.subject, les.room_1, sim_lessons, target_slot, rooms)
        if not r1:
            return False, None, None
        r2 = None
        if les.is_split and les.teacher_2:
            r2 = pick_free_room_for_slot(
                les.subject_2 or les.subject,
                les.room_2,
                sim_lessons,
                target_slot,
                rooms,
                exclude_rooms={r1},
            )
            if not r2:
                return False, None, None
        return True, r1, r2

    def move_lesson(les: ScheduledLesson, target_slot: int, r1: str, r2: str | None, reason: str) -> None:
        old_slot = les.global_slot
        overrides.append(
            DailyOverride(
                date_str=date_str,
                class_name=class_name,
                day=les.day,
                global_slot=old_slot,
                action="move_out",
                subject=les.subject,
                original_slot=old_slot,
                reason=reason,
            )
        )
        overrides.append(
            DailyOverride(
                date_str=date_str,
                class_name=class_name,
                day=les.day,
                global_slot=target_slot,
                action="move_in",
                subject=les.subject,
                subject_2=les.subject_2,
                is_split=les.is_split,
                new_teacher_1=les.teacher_1,
                new_room_1=r1,
                new_teacher_2=les.teacher_2,
                new_room_2=r2,
                original_slot=old_slot,
                reason=reason,
            )
        )
        les.global_slot = target_slot
        les.room_1 = r1
        les.room_2 = r2
        old_local = old_slot if shift == 1 else (old_slot - 7)
        new_local = target_slot if shift == 1 else (target_slot - 7)
        notes.append(f"{class_name}: {les.subject} поднят с {old_local}-го на {new_local}-й урок ({reason}).")

    # Step 1: Close any internal gaps between min_slot and max_slot by pulling tail lessons into holes
    changed = True
    while changed:
        changed = False
        cur_cls = sorted([l for l in sim_lessons if l.class_name == class_name], key=lambda l: l.global_slot)
        if len(cur_cls) <= 1:
            break
        occupied = {l.global_slot for l in cur_cls}
        min_s, max_s = cur_cls[0].global_slot, cur_cls[-1].global_slot
        holes = [s for s in range(min_s + 1, max_s) if s not in occupied]
        if not holes:
            break

        hole = holes[0]
        # Prefer moving the last lesson into the hole
        last_les = cur_cls[-1]
        ok, r1, r2 = can_place_lesson_at(last_les, hole)
        if ok and r1:
            move_lesson(last_les, hole, r1, r2, "устранение окна")
            changed = True
            continue
        # Fallback: try moving the first lesson down into the hole
        first_les = cur_cls[0]
        ok, r1, r2 = can_place_lesson_at(first_les, hole)
        if ok and r1:
            move_lesson(first_les, hole, r1, r2, "устранение окна")
            changed = True

    # Step 2: If leading lessons were cancelled (first lesson starts after preferred_start),
    # try shifting the contiguous block upward to preferred_start (e.g., cancelled 1st & 2nd -> move 3rd.. up)
    cur_cls = sorted([l for l in sim_lessons if l.class_name == class_name], key=lambda l: l.global_slot)
    if cur_cls and cur_cls[0].global_slot > preferred_start:
        # Try pulling earliest/tail lessons into preferred_start..(cur_cls[0].global_slot - 1)
        # First check if a full upward shift of the block works cleanly, or pull from the tail up
        while True:
            cur_cls = sorted([l for l in sim_lessons if l.class_name == class_name], key=lambda l: l.global_slot)
            if not cur_cls or cur_cls[0].global_slot <= preferred_start:
                break
            target = cur_cls[0].global_slot - 1
            # Try pulling the last lesson up to `target` if it keeps contiguous block, OR shift first lesson up
            first_les = cur_cls[0]
            ok, r1, r2 = can_place_lesson_at(first_les, target)
            if ok and r1:
                # If moving first_les up creates a hole right below it, only do it if the rest can also follow or we pull tail
                move_lesson(first_les, target, r1, r2, "подъем расписания вверх")
                # Immediately try pulling subsequent lessons up too
                for nxt in cur_cls[1:]:
                    t2 = nxt.global_slot - 1
                    ok2, r2_1, r2_2 = can_place_lesson_at(nxt, t2)
                    if ok2 and r2_1:
                        move_lesson(nxt, t2, r2_1, r2_2, "подъем расписания вверх")
                # Verify no hole was left; if a hole remains, fill it from tail
                cur_after = sorted([l for l in sim_lessons if l.class_name == class_name], key=lambda l: l.global_slot)
                occ = {l.global_slot for l in cur_after}
                holes_after = [s for s in range(cur_after[0].global_slot + 1, cur_after[-1].global_slot) if s not in occ]
                for h in holes_after:
                    tail = sorted([l for l in sim_lessons if l.class_name == class_name], key=lambda l: l.global_slot)[-1]
                    ok_h, rh1, rh2 = can_place_lesson_at(tail, h)
                    if ok_h and rh1 and tail.global_slot > h:
                        move_lesson(tail, h, rh1, rh2, "устранение окна")
            else:
                # Try pulling last lesson directly to preferred_start..target if no gaps
                last_les = cur_cls[-1]
                ok_l, rl1, rl2 = can_place_lesson_at(last_les, target)
                if ok_l and rl1:
                    move_lesson(last_les, target, rl1, rl2, "подъем урока на освободившееся время")
                else:
                    break

    return overrides, notes


def auto_resolve_absences(
    date_str: str,
    absent_teachers: set[str],
    effective_lessons: list[ScheduledLesson],
    teachers: list[Teacher],
    rooms: list[Room],
) -> tuple[list[DailyOverride], list[str]]:
    """
    Automatically resolve all lessons of absent teachers for one day:
      1. Try finding the best available substitute teacher + room.
      2. If no substitute is available, cancel the lesson.
      3. Run `compact_class_day` on affected classes to eliminate gaps / shift lessons up.
    """
    sim_lessons = [l.model_copy(deep=True) for l in effective_lessons]
    affected = find_affected_lessons(sim_lessons, absent_teachers)
    overrides: list[DailyOverride] = []
    log_lines: list[str] = []
    affected_classes: set[str] = set()

    for les in affected:
        affected_classes.add(les.class_name)
        sim_match = next(x for x in sim_lessons if x.class_name == les.class_name and x.global_slot == les.global_slot)

        t1_absent = sim_match.teacher_1 in absent_teachers
        t2_absent = bool(sim_match.is_split and sim_match.teacher_2 and sim_match.teacher_2 in absent_teachers)

        new_t1, new_r1 = sim_match.teacher_1, sim_match.room_1
        new_t2, new_r2 = sim_match.teacher_2, sim_match.room_2
        failed = False

        if t1_absent:
            cands1 = rank_substitute_candidates(sim_match, sim_lessons, teachers, rooms, absent_teachers, for_group=1)
            if cands1:
                new_t1, new_r1 = cands1[0].teacher_name, cands1[0].room_number
                sim_match.teacher_1, sim_match.room_1 = new_t1, new_r1
            else:
                failed = True

        if not failed and t2_absent:
            cands2 = rank_substitute_candidates(sim_match, sim_lessons, teachers, rooms, absent_teachers, for_group=2)
            if cands2:
                new_t2, new_r2 = cands2[0].teacher_name, cands2[0].room_number
                sim_match.teacher_2, sim_match.room_2 = new_t2, new_r2
            else:
                failed = True

        if not failed:
            ov = build_replace_override(
                date_str,
                les,
                sub_teacher_1=new_t1,
                sub_room_1=new_r1,
                sub_teacher_2=new_t2,
                sub_room_2=new_r2,
                reason="Авто-замена (болезнь)",
            )
            overrides.append(ov)
            log_lines.append(f"🔄 {les.class_name} ур.{les.global_slot} {les.subject}: замена на {new_t1} (каб. {new_r1})")
        elif sim_match.is_split and sim_match.teacher_2 and (t1_absent != t2_absent):
            # Keep the subgroup whose teacher is present!
            c_grp = 1 if t1_absent else 2
            ov = build_cancel_override(
                date_str,
                les,
                reason=f"{c_grp} гр. отменена (остальная подгруппа учится)",
                cancelled_group=c_grp,
            )
            overrides.append(ov)
            log_lines.append(f"⚠️ {les.class_name} ур.{les.global_slot} {les.subject}: {c_grp} гр. отменена, 2-я учится")
        else:
            ov = build_cancel_override(date_str, les, reason="Отмена (нет свободной замены)")
            overrides.append(ov)
            sim_lessons = [x for x in sim_lessons if not (x.class_name == les.class_name and x.global_slot == les.global_slot)]
            log_lines.append(f"❌ {les.class_name} ур.{les.global_slot} {les.subject}: отменён")

    # Compact affected classes to remove any gaps or pull lessons up
    for cls_name in sorted(affected_classes):
        comp_ovs, comp_notes = compact_class_day(date_str, cls_name, sim_lessons, rooms)
        overrides.extend(comp_ovs)
        log_lines.extend(comp_notes)
        # Apply compact changes to sim_lessons so subsequent classes don't collide
        for ov in comp_ovs:
            if ov.action == "move_out":
                sim_lessons = [x for x in sim_lessons if not (x.class_name == ov.class_name and x.global_slot == ov.global_slot)]
            elif ov.action == "move_in":
                sim_lessons.append(
                    ScheduledLesson(
                        day=ov.day,
                        global_slot=ov.global_slot,
                        class_name=ov.class_name,
                        subject=ov.subject or "",
                        subject_2=ov.subject_2,
                        is_split=ov.is_split,
                        teacher_1=ov.new_teacher_1 or "",
                        room_1=ov.new_room_1 or "",
                        teacher_2=ov.new_teacher_2,
                        room_2=ov.new_room_2,
                    )
                )

    return overrides, log_lines


@dataclass
class GroupedSubstituteCandidate:
    teacher_name: str
    can_take_all: bool
    available_global_slots: list[int]
    available_local_slots: list[int]
    total_requested: int
    rooms_by_slot: dict[int, str]
    same_subject: bool
    current_day_hours: int
    max_hours_per_day: int
    exceeds_daily_limit: bool
    warnings: list[str]
    score: int


def rank_candidates_for_lessons(
    target_lessons: list[ScheduledLesson],
    day_lessons: list[ScheduledLesson],
    teachers: list[Teacher],
    rooms: list[Room],
    absent_teachers: set[str],
    *,
    for_group: int | None = None,
) -> tuple[list[GroupedSubstituteCandidate], list[GroupedSubstituteCandidate]]:
    """
    Evaluate every non-absent teacher across `target_lessons`.
      - Only time conflicts (already teaching at that slot) and unavailability block a slot.
      - Subject mismatch & exceeding `max_hours_per_day` produce warnings without blocking manual choice.
      - Returns `(can_take_all_list, partial_list)`.
    """
    if not target_lessons:
        return [], []

    ordered = sorted(target_lessons, key=lambda l: (l.global_slot, l.class_name))
    day_idx = ordered[0].day
    busy_by_slot: dict[int, set[str]] = {
        les.global_slot: _busy_teachers_at_slot(day_lessons, les.global_slot) for les in ordered
    }
    teacher_load: dict[str, int] = defaultdict(int)
    for les in day_lessons:
        teacher_load[les.teacher_1] += 1
        if les.teacher_2:
            teacher_load[les.teacher_2] += 1

    all_cands: list[GroupedSubstituteCandidate] = []
    partial_cands: list[GroupedSubstituteCandidate] = []

    for t in teachers:
        if t.name in absent_teachers or day_idx in t.unavailable_days:
            continue

        avail_global: list[int] = []
        avail_local: list[int] = []
        rooms_map: dict[int, str] = {}
        subj_matches = 0

        for les in ordered:
            if t.name in busy_by_slot.get(les.global_slot, set()):
                continue
            if f"{les.day}:{les.global_slot}" in t.unavailable_slots:
                continue
            subj = (les.subject_2 or les.subject) if (for_group == 2 and les.is_split) else les.subject
            excl = (
                {les.room_2}
                if (les.is_split and for_group != 2 and les.room_2)
                else ({les.room_1} if (les.is_split and for_group == 2) else set())
            )
            rm = pick_free_room_for_slot(
                subj,
                t.home_room or (les.room_2 if for_group == 2 else les.room_1),
                day_lessons,
                les.global_slot,
                rooms,
                exclude_rooms=excl,
            )
            if not rm:
                # Allow manual fallback to lesson's original room if free
                rm = les.room_2 if (for_group == 2 and les.room_2) else les.room_1
            if not rm:
                continue

            shift = get_shift_for_grade(parse_grade_from_class_name(les.class_name))
            local_slot = les.global_slot if shift == 1 else (les.global_slot - 7)
            avail_global.append(les.global_slot)
            avail_local.append(local_slot)
            rooms_map[les.global_slot] = rm
            if subj in t.subjects:
                subj_matches += 1

        if not avail_global:
            continue

        can_all = len(avail_global) == len(ordered)
        cur_load = teacher_load.get(t.name, 0)
        new_load = cur_load + len(avail_global)
        exceeds = new_load > t.max_hours_per_day
        same_subj = subj_matches == len(avail_global)

        warnings: list[str] = []
        if not same_subj:
            warnings.append("непрофильный предмет" if subj_matches == 0 else "профиль частично")
        if exceeds:
            warnings.append(f"сверх лимита ({new_load}/{t.max_hours_per_day} ур.)")

        score = len(avail_global) * 100 + (60 if same_subj else 0) - (20 if exceeds else 0)
        cand = GroupedSubstituteCandidate(
            teacher_name=t.name,
            can_take_all=can_all,
            available_global_slots=avail_global,
            available_local_slots=avail_local,
            total_requested=len(ordered),
            rooms_by_slot=rooms_map,
            same_subject=same_subj,
            current_day_hours=cur_load,
            max_hours_per_day=t.max_hours_per_day,
            exceeds_daily_limit=exceeds,
            warnings=warnings,
            score=score,
        )
        if can_all:
            all_cands.append(cand)
        else:
            partial_cands.append(cand)

    all_cands.sort(key=lambda c: (-c.score, c.current_day_hours, c.teacher_name))
    partial_cands.sort(key=lambda c: (-len(c.available_global_slots), -c.score, c.teacher_name))
    return all_cands, partial_cands


def leave_classes_without_replacement(
    date_str: str,
    class_names: set[str],
    absent_teachers: set[str],
    effective_lessons: list[ScheduledLesson],
    rooms: list[Room],
) -> tuple[list[DailyOverride], list[str]]:
    """
    Cancel affected lessons of `absent_teachers` for selected `class_names` without replacing them:
      - If a lesson is split and only ONE subgroup's teacher is absent, keep the healthy subgroup!
      - Compact each affected class day where possible without creating collisions.
    """
    sim_lessons = [l.model_copy(deep=True) for l in effective_lessons]
    overrides: list[DailyOverride] = []
    notes: list[str] = []

    target_affected = [
        l for l in find_affected_lessons(sim_lessons, absent_teachers)
        if not class_names or l.class_name in class_names
    ]
    touched_classes: set[str] = set()

    for les in target_affected:
        touched_classes.add(les.class_name)
        t1_abs = les.teacher_1 in absent_teachers
        t2_abs = bool(les.is_split and les.teacher_2 and les.teacher_2 in absent_teachers)
        if les.is_split and les.teacher_2 and (t1_abs != t2_abs):
            c_grp = 1 if t1_abs else 2
            overrides.append(
                build_cancel_override(
                    date_str,
                    les,
                    reason=f"Оставлен без замены ({c_grp} гр. отменена, 2-я учится)",
                    cancelled_group=c_grp,
                )
            )
            # Update sim_lessons so healthy subgroup keeps its room/teacher during compaction
            for idx, sl in enumerate(sim_lessons):
                if sl.class_name == les.class_name and sl.global_slot == les.global_slot:
                    if c_grp == 1:
                        sim_lessons[idx] = ScheduledLesson(
                            day=sl.day,
                            global_slot=sl.global_slot,
                            class_name=sl.class_name,
                            subject=sl.subject_2 or sl.subject,
                            teacher_1=sl.teacher_2 or sl.teacher_1,
                            room_1=sl.room_2 or sl.room_1,
                            is_split=False,
                        )
                    else:
                        sim_lessons[idx] = ScheduledLesson(
                            day=sl.day,
                            global_slot=sl.global_slot,
                            class_name=sl.class_name,
                            subject=sl.subject,
                            teacher_1=sl.teacher_1,
                            room_1=sl.room_1,
                            is_split=False,
                        )
                    break
            notes.append(f"⚠️ {les.class_name} ур.{les.global_slot}: отменена только {c_grp} гр., вторая подгруппа остаётся.")
        else:
            overrides.append(build_cancel_override(date_str, les, reason="Оставлен без замены"))
            sim_lessons = [x for x in sim_lessons if not (x.class_name == les.class_name and x.global_slot == les.global_slot)]
            notes.append(f"❌ {les.class_name} ур.{les.global_slot} {les.subject}: отменён без замены.")

    for cls_name in sorted(touched_classes):
        comp_ovs, comp_notes = compact_class_day(date_str, cls_name, sim_lessons, rooms)
        overrides.extend(comp_ovs)
        notes.extend(comp_notes)
        for ov in comp_ovs:
            if ov.action == "move_out":
                sim_lessons = [x for x in sim_lessons if not (x.class_name == ov.class_name and x.global_slot == ov.global_slot)]
            elif ov.action == "move_in":
                sim_lessons.append(
                    ScheduledLesson(
                        day=ov.day,
                        global_slot=ov.global_slot,
                        class_name=ov.class_name,
                        subject=ov.subject or "",
                        subject_2=ov.subject_2,
                        is_split=ov.is_split,
                        teacher_1=ov.new_teacher_1 or "",
                        room_1=ov.new_room_1 or "",
                        teacher_2=ov.new_teacher_2,
                        room_2=ov.new_room_2,
                    )
                )

    return overrides, notes


def validate_and_build_swap(
    date_str: str,
    class_name: str,
    slot_a: int,
    slot_b: int,
    effective_lessons: list[ScheduledLesson],
    rooms: list[Room],
    teachers: list[Teacher] | None = None,
) -> tuple[bool, list[DailyOverride], list[str]]:
    """
    Swap two lessons (`slot_a` <-> `slot_b`) of `class_name` on `date_str`.
    Checks teacher and room availability across the entire school before allowing the swap.
    """
    if slot_a == slot_b:
        return False, [], ["Выберите два разных урока для обмена местами."]

    les_a = next((l for l in effective_lessons if l.class_name == class_name and l.global_slot == slot_a), None)
    les_b = next((l for l in effective_lessons if l.class_name == class_name and l.global_slot == slot_b), None)
    if not les_a or not les_b:
        return False, [], ["Один из выбранных уроков не найден в расписании класса на эту дату."]

    others = [
        l for l in effective_lessons
        if not (l.class_name == class_name and l.global_slot in (slot_a, slot_b))
    ]

    conflicts: list[str] = []
    shift = get_shift_for_grade(parse_grade_from_class_name(class_name))
    loc_a = slot_a if shift == 1 else (slot_a - 7)
    loc_b = slot_b if shift == 1 else (slot_b - 7)
    teacher_map = {t.name: t for t in teachers} if teachers else {}

    def _check_teacher_at_slot(
        teacher_name: str | None,
        busy_set: set[str],
        day_idx: int,
        target_slot: int,
        target_loc: int,
    ) -> None:
        if not teacher_name:
            return
        if teacher_name in busy_set:
            conflicts.append(f"{teacher_name} занят на {target_loc}-м уроке")
            return
        t_obj = teacher_map.get(teacher_name)
        if t_obj is not None and (
            day_idx in t_obj.unavailable_days or f"{day_idx}:{target_slot}" in t_obj.unavailable_slots
        ):
            conflicts.append(f"{teacher_name} недоступен на {target_loc}-м уроке")

    busy_b = _busy_teachers_at_slot(others, slot_b)
    _check_teacher_at_slot(les_a.teacher_1, busy_b, les_a.day, slot_b, loc_b)
    if les_a.is_split and les_a.teacher_2:
        _check_teacher_at_slot(les_a.teacher_2, busy_b, les_a.day, slot_b, loc_b)

    busy_a = _busy_teachers_at_slot(others, slot_a)
    _check_teacher_at_slot(les_b.teacher_1, busy_a, les_b.day, slot_a, loc_a)
    if les_b.is_split and les_b.teacher_2:
        _check_teacher_at_slot(les_b.teacher_2, busy_a, les_b.day, slot_a, loc_a)

    ra_1 = pick_free_room_for_slot(les_a.subject, les_a.room_1, others, slot_b, rooms)
    ra_2 = (
        pick_free_room_for_slot(les_a.subject_2 or les_a.subject, les_a.room_2, others, slot_b, rooms, exclude_rooms={ra_1} if ra_1 else None)
        if (les_a.is_split and les_a.teacher_2)
        else None
    )
    if not ra_1 or (les_a.is_split and les_a.teacher_2 and not ra_2):
        conflicts.append(f"нет свободного кабинета для «{les_a.subject}» на {loc_b}-м уроке")

    rb_1 = pick_free_room_for_slot(les_b.subject, les_b.room_1, others, slot_a, rooms)
    rb_2 = (
        pick_free_room_for_slot(les_b.subject_2 or les_b.subject, les_b.room_2, others, slot_a, rooms, exclude_rooms={rb_1} if rb_1 else None)
        if (les_b.is_split and les_b.teacher_2)
        else None
    )
    if not rb_1 or (les_b.is_split and les_b.teacher_2 and not rb_2):
        conflicts.append(f"нет свободного кабинета для «{les_b.subject}» на {loc_a}-м уроке")

    if conflicts:
        return False, [], conflicts

    ov_at_b = DailyOverride(
        date_str=date_str,
        class_name=class_name,
        day=les_a.day,
        global_slot=slot_b,
        action="move_in",
        subject=les_a.subject,
        subject_2=les_a.subject_2,
        is_split=les_a.is_split,
        new_teacher_1=les_a.teacher_1,
        new_room_1=ra_1,
        new_teacher_2=les_a.teacher_2,
        new_room_2=ra_2,
        original_slot=slot_a,
        reason=f"Обмен с {loc_b} ур.",
    )
    ov_at_a = DailyOverride(
        date_str=date_str,
        class_name=class_name,
        day=les_b.day,
        global_slot=slot_a,
        action="move_in",
        subject=les_b.subject,
        subject_2=les_b.subject_2,
        is_split=les_b.is_split,
        new_teacher_1=les_b.teacher_1,
        new_room_1=rb_1,
        new_teacher_2=les_b.teacher_2,
        new_room_2=rb_2,
        original_slot=slot_b,
        reason=f"Обмен с {loc_a} ур.",
    )
    return True, [ov_at_a, ov_at_b], [f"{class_name}: {les_a.subject} ({loc_a} ур.) ↔ {les_b.subject} ({loc_b} ур.)"]
