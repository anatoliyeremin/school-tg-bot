from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass

from ortools.sat.python import cp_model

from src.domain.bells import global_to_shift_lesson
from src.domain.constants import (
    MAX_GLOBAL_SLOTS,
    get_allowed_slots_for_shift,
    get_required_room_type,
    get_shift_for_grade,
    is_hard_specialized_room_type,
    parse_grade_from_class_name,
)
from src.domain.models import (
    DailyOverride,
    Room,
    ScheduledLesson,
    SchoolClass,
    Teacher,
)


@dataclass
class DayPlanResult:
    success: bool
    lessons: list[ScheduledLesson]
    overrides: list[DailyOverride]
    stats: dict[str, int | float]
    notes: list[str]
    errors: list[str]


def _subject_matches(subj: str, teacher_subjects: list[str]) -> bool:
    if not teacher_subjects:
        return False
    s_norm = subj.strip().lower()
    return any(s_norm == ts.strip().lower() for ts in teacher_subjects)


def _format_local_slot(class_name: str, global_slot: int, class_map: dict[str, SchoolClass]) -> int:
    cls = class_map.get(class_name)
    shift = cls.shift if cls else get_shift_for_grade(parse_grade_from_class_name(class_name))
    return global_to_shift_lesson(global_slot, shift)


def _fmt_day_subject(subject: str, subject_2: str | None) -> str:
    s2 = subject_2.strip() if subject_2 else ""
    if s2 and s2 != subject:
        return f"{subject} / {s2}"
    return subject


def build_day_schedule(
    date_str: str,
    master_day_lessons: list[ScheduledLesson],
    absent_teachers: set[str],
    classes: list[SchoolClass],
    rooms: list[Room],
    teachers: list[Teacher],
    *,
    time_limit_sec: float = 8.0,
    forbidden_substitutes: set[str] | None = None,
    cancel_slots: set[tuple[str, int]] | None = None,
    pinned_substitutes: dict[tuple[str, int, int], str] | None = None,
) -> DayPlanResult:
    """
    Single-day 2-stage CP-SAT planner:
      - Keeps every class's weekday curriculum set from `master_day_lessons` (no cross-day moves).
      - Reorders lessons within the day if needed so substitute specialists and specialized rooms fit.
      - Respects optional day nuances: forbidden_substitutes, cancel_slots, pinned_substitutes.
      - Guarantees 0 student gaps, <=1 lesson/slot per teacher, and room pool capacities.
      - Enforces shift-1 start at lesson 1 with an automatic soft-penalty fallback if infeasible.
      - Outputs a minimal list of `DailyOverride` entries against `master_day_lessons`.
    """
    t0 = time.perf_counter()
    res = _build_day_schedule_attempt(
        date_str,
        master_day_lessons,
        absent_teachers,
        classes,
        rooms,
        teachers,
        time_limit_sec=time_limit_sec,
        forbidden_substitutes=forbidden_substitutes,
        cancel_slots=cancel_slots,
        pinned_substitutes=pinned_substitutes,
        hard_shift1_first_slot=True,
    )
    if res.success or not master_day_lessons:
        return res

    fallback = _build_day_schedule_attempt(
        date_str,
        master_day_lessons,
        absent_teachers,
        classes,
        rooms,
        teachers,
        time_limit_sec=time_limit_sec,
        forbidden_substitutes=forbidden_substitutes,
        cancel_slots=cancel_slots,
        pinned_substitutes=pinned_substitutes,
        hard_shift1_first_slot=False,
    )
    if fallback.success:
        fallback.stats["solve_time_sec"] = round(time.perf_counter() - t0, 2)
        fallback.notes = [
            "⚠️ Для части классов 1-й смены не удалось сохранить начало дня с 1-го урока — применён мягкий сдвиг.",
            *fallback.notes,
        ][:30]
    return fallback


def _build_day_schedule_attempt(
    date_str: str,
    master_day_lessons: list[ScheduledLesson],
    absent_teachers: set[str],
    classes: list[SchoolClass],
    rooms: list[Room],
    teachers: list[Teacher],
    *,
    time_limit_sec: float = 8.0,
    forbidden_substitutes: set[str] | None = None,
    cancel_slots: set[tuple[str, int]] | None = None,
    pinned_substitutes: dict[tuple[str, int, int], str] | None = None,
    hard_shift1_first_slot: bool = True,
) -> DayPlanResult:
    if not master_day_lessons:
        return DayPlanResult(
            success=False,
            lessons=[],
            overrides=[],
            stats={},
            notes=[],
            errors=["Основное расписание на этот день пустое."],
        )

    t0 = time.perf_counter()
    forbidden_subs = forbidden_substitutes or set()
    cancel_set = cancel_slots or set()
    pinned_map = pinned_substitutes or {}

    wd = master_day_lessons[0].day
    class_map: dict[str, SchoolClass] = {c.name: c for c in classes}
    for les in master_day_lessons:
        if les.class_name not in class_map:
            class_map[les.class_name] = SchoolClass(name=les.class_name)
    teacher_map: dict[str, Teacher] = {t.name: t for t in teachers}

    # Fast path when no absent teacher or manual day nuance is involved on this weekday
    has_affected = bool(cancel_set or pinned_map) or any(
        les.teacher_1 in absent_teachers
        or (les.is_split and les.teacher_2 and les.teacher_2 in absent_teachers)
        for les in master_day_lessons
    )
    if not has_affected:
        copied = [l.model_copy(deep=True) for l in sorted(master_day_lessons, key=lambda l: (l.global_slot, l.class_name))]
        return DayPlanResult(
            success=True,
            lessons=copied,
            overrides=[],
            stats={
                "replaced": 0,
                "moved": 0,
                "partial_cancelled": 0,
                "cancelled": 0,
                "room_changed": 0,
                "unchanged": len(copied),
                "total_lessons": len(copied),
                "solve_time_sec": 0.0,
            },
            notes=["Отсутствующих учителей нет — действует основное расписание."],
            errors=[],
        )

    # Precompute baseline metrics from master_day_lessons
    orig_teacher_load: dict[str, int] = defaultdict(int)
    orig_teacher_slots: dict[str, list[int]] = defaultdict(list)
    orig_class_slots: dict[str, list[int]] = defaultdict(list)
    for les in master_day_lessons:
        orig_teacher_load[les.teacher_1] += 1
        orig_teacher_slots[les.teacher_1].append(les.global_slot)
        if les.is_split and les.teacher_2:
            orig_teacher_load[les.teacher_2] += 1
            orig_teacher_slots[les.teacher_2].append(les.global_slot)
        orig_class_slots[les.class_name].append(les.global_slot)

    orig_teacher_cross_shift: dict[str, bool] = {}
    for t_name, slots in orig_teacher_slots.items():
        orig_teacher_cross_shift[t_name] = any(s <= 6 for s in slots) and any(s >= 9 for s in slots)

    orig_class_has_slot7: dict[str, bool] = {c: (7 in s_list) for c, s_list in orig_class_slots.items()}
    orig_class_has_slot8: dict[str, bool] = {c: (8 in s_list) for c, s_list in orig_class_slots.items()}
    classes_with_cancel = {c for c, _ in cancel_set}
    teacher_unavail_slots: dict[str, set[str]] = {t.name: set(t.unavailable_slots) for t in teachers}

    def _candidate_pool(
        subj: str,
        cls_shift: int,
        exclude_teacher: str | None,
        pinned_teacher: str | None = None,
    ) -> list[tuple[str, bool]]:
        if pinned_teacher and pinned_teacher not in absent_teachers and pinned_teacher != exclude_teacher:
            return [(pinned_teacher, True)]

        allowed_set = set(get_allowed_slots_for_shift(cls_shift))
        profile: list[tuple[str, bool]] = []
        non_profile: list[tuple[tuple[int, int, str], str]] = []
        for t in teachers:
            if t.name in absent_teachers or t.name in forbidden_subs or t.name == exclude_teacher:
                continue
            if wd in t.unavailable_days:
                continue
            if _subject_matches(subj, t.subjects):
                profile.append((t.name, True))
            else:
                works_shift = (
                    t.preferred_shift == cls_shift
                    or any(s in allowed_set for s in orig_teacher_slots.get(t.name, []))
                )
                non_profile.append(((0 if works_shift else 1, orig_teacher_load[t.name], t.name), t.name))
        non_profile.sort(key=lambda item: item[0])
        return profile + [(name, False) for _, name in non_profile[:15]]

    # Stage 1: CP-SAT day slot & substitute teacher model
    model = cp_model.CpModel()
    penalties: list[cp_model.LinearExpr] = []

    x: dict[tuple[int, int], cp_model.IntVar] = {}
    sub: dict[tuple[int, int, str, int], cp_model.IntVar] = {}
    drop_vars: dict[int, cp_model.IntVar] = {}
    part_cancel_single: dict[int, cp_model.IntVar] = {}
    part_cancel_both: dict[tuple[int, int, int], cp_model.IntVar] = {}

    lessons_by_class: dict[str, list[int]] = defaultdict(list)
    teacher_busy_terms: dict[tuple[str, int], list[cp_model.LinearExpr]] = defaultdict(list)
    room_demand_terms: dict[int, list[tuple[str, cp_model.LinearExpr]]] = defaultdict(list)
    lesson_modes: dict[int, str] = {}
    lesson_abs_grp: dict[int, int] = {}

    for i, les in enumerate(master_day_lessons):
        cls = class_map[les.class_name]
        allowed = get_allowed_slots_for_shift(cls.shift)
        lessons_by_class[cls.name].append(i)
        move_base = 10 if cls.name in classes_with_cancel else 60

        for s in allowed:
            xv = model.NewBoolVar(f"x_{i}_{s}")
            x[(i, s)] = xv
            if s != les.global_slot:
                penalties.append((move_base + 5 * abs(s - les.global_slot)) * xv)

        is_explicit_cancel = (les.class_name, les.global_slot) in cancel_set
        pin_t1 = pinned_map.get((les.class_name, les.global_slot, 1))
        pin_t2 = pinned_map.get((les.class_name, les.global_slot, 2)) if (les.is_split and les.teacher_2) else None
        t1_abs = (les.teacher_1 in absent_teachers) or (pin_t1 is not None and pin_t1 != les.teacher_1)
        t2_abs = bool(
            les.is_split
            and les.teacher_2
            and ((les.teacher_2 in absent_teachers) or (pin_t2 is not None and pin_t2 != les.teacher_2))
        )

        if is_explicit_cancel and not (les.is_split and les.teacher_2 and (t1_abs != t2_abs)):
            lesson_modes[i] = "explicit_cancel"
            for s in allowed:
                model.Add(x[(i, s)] == 0)

        elif not t1_abs and not t2_abs:
            lesson_modes[i] = "healthy"
            model.Add(sum(x[(i, s)] for s in allowed) == 1)
            req1 = get_required_room_type(les.subject)
            req2 = get_required_room_type(les.subject_2 or les.subject) if (les.is_split and les.teacher_2) else None
            for s in allowed:
                xv = x[(i, s)]
                if s != les.global_slot and (
                    f"{wd}:{s}" in teacher_unavail_slots.get(les.teacher_1, set())
                    or (
                        les.is_split
                        and les.teacher_2
                        and f"{wd}:{s}" in teacher_unavail_slots.get(les.teacher_2, set())
                    )
                ):
                    model.Add(xv == 0)
                teacher_busy_terms[(les.teacher_1, s)].append(xv)
                room_demand_terms[s].append((req1, xv))
                if les.is_split and les.teacher_2:
                    teacher_busy_terms[(les.teacher_2, s)].append(xv)
                    room_demand_terms[s].append((req2 or req1, xv))

        elif les.is_split and les.teacher_2 and (t1_abs != t2_abs):
            lesson_modes[i] = "split_one_abs"
            abs_grp = 1 if t1_abs else 2
            lesson_abs_grp[i] = abs_grp
            healthy_teacher = les.teacher_2 if abs_grp == 1 else les.teacher_1
            healthy_subj = (les.subject_2 or les.subject) if abs_grp == 1 else les.subject
            abs_subj = les.subject if abs_grp == 1 else (les.subject_2 or les.subject)

            model.Add(sum(x[(i, s)] for s in allowed) == 1)
            pc = model.NewBoolVar(f"pc_{i}")
            part_cancel_single[i] = pc
            if is_explicit_cancel:
                model.Add(pc == 1)
            else:
                penalties.append(4000 * pc)

            cands = _candidate_pool(abs_subj, cls.shift, healthy_teacher, pin_t1 if abs_grp == 1 else pin_t2)
            all_sub_vars_for_lesson: list[cp_model.IntVar] = []
            req_h = get_required_room_type(healthy_subj)
            req_a = get_required_room_type(abs_subj)

            for s in allowed:
                xv = x[(i, s)]
                if s != les.global_slot and f"{wd}:{s}" in teacher_unavail_slots.get(healthy_teacher, set()):
                    model.Add(xv == 0)
                teacher_busy_terms[(healthy_teacher, s)].append(xv)
                room_demand_terms[s].append((req_h, xv))

                slot_sub_vars: list[cp_model.IntVar] = []
                for t_name, is_prof in cands:
                    if f"{wd}:{s}" in teacher_unavail_slots.get(t_name, set()):
                        continue
                    sv = model.NewBoolVar(f"sub_{i}_{abs_grp}_{t_name}_{s}")
                    sub[(i, abs_grp, t_name, s)] = sv
                    slot_sub_vars.append(sv)
                    all_sub_vars_for_lesson.append(sv)
                    teacher_busy_terms[(t_name, s)].append(sv)
                    if not is_prof:
                        penalties.append(300 * sv)
                if slot_sub_vars:
                    sub_sum = sum(slot_sub_vars)
                    model.Add(sub_sum <= xv)
                    room_demand_terms[s].append((req_a, sub_sum))

            model.Add(sum(all_sub_vars_for_lesson) + pc == 1)

        elif not les.is_split and t1_abs:
            lesson_modes[i] = "single_abs"
            dv = model.NewBoolVar(f"drop_{i}")
            drop_vars[i] = dv
            penalties.append(10000 * dv)
            model.Add(sum(x[(i, s)] for s in allowed) + dv == 1)

            cands = _candidate_pool(les.subject, cls.shift, None, pin_t1)
            req1 = get_required_room_type(les.subject)
            for s in allowed:
                xv = x[(i, s)]
                slot_sub_vars = []
                for t_name, is_prof in cands:
                    if f"{wd}:{s}" in teacher_unavail_slots.get(t_name, set()):
                        continue
                    sv = model.NewBoolVar(f"sub_{i}_1_{t_name}_{s}")
                    sub[(i, 1, t_name, s)] = sv
                    slot_sub_vars.append(sv)
                    teacher_busy_terms[(t_name, s)].append(sv)
                    if not is_prof:
                        penalties.append(300 * sv)
                if slot_sub_vars:
                    model.Add(sum(slot_sub_vars) == xv)
                else:
                    model.Add(xv == 0)
                room_demand_terms[s].append((req1, xv))

        else:
            # Split with both teachers absent
            lesson_modes[i] = "split_both_abs"
            dv = model.NewBoolVar(f"drop_{i}")
            drop_vars[i] = dv
            penalties.append(10000 * dv)
            model.Add(sum(x[(i, s)] for s in allowed) + dv == 1)

            subj1 = les.subject
            subj2 = les.subject_2 or les.subject
            req1 = get_required_room_type(subj1)
            req2 = get_required_room_type(subj2)
            cands1 = _candidate_pool(subj1, cls.shift, None, pin_t1)
            cands2 = _candidate_pool(subj2, cls.shift, None, pin_t2)

            for s in allowed:
                xv = x[(i, s)]
                pc1 = model.NewBoolVar(f"pc2_{i}_1_{s}")
                pc2 = model.NewBoolVar(f"pc2_{i}_2_{s}")
                part_cancel_both[(i, 1, s)] = pc1
                part_cancel_both[(i, 2, s)] = pc2
                penalties.append(4000 * (pc1 + pc2))

                s_vars_1: dict[str, cp_model.IntVar] = {}
                for t_name, is_prof in cands1:
                    if f"{wd}:{s}" in teacher_unavail_slots.get(t_name, set()):
                        continue
                    sv = model.NewBoolVar(f"sub_{i}_1_{t_name}_{s}")
                    sub[(i, 1, t_name, s)] = sv
                    s_vars_1[t_name] = sv
                    teacher_busy_terms[(t_name, s)].append(sv)
                    if not is_prof:
                        penalties.append(300 * sv)

                s_vars_2: dict[str, cp_model.IntVar] = {}
                for t_name, is_prof in cands2:
                    if f"{wd}:{s}" in teacher_unavail_slots.get(t_name, set()):
                        continue
                    sv = model.NewBoolVar(f"sub_{i}_2_{t_name}_{s}")
                    sub[(i, 2, t_name, s)] = sv
                    s_vars_2[t_name] = sv
                    teacher_busy_terms[(t_name, s)].append(sv)
                    if not is_prof:
                        penalties.append(300 * sv)

                sum1 = sum(s_vars_1.values()) if s_vars_1 else 0
                sum2 = sum(s_vars_2.values()) if s_vars_2 else 0
                model.Add(sum1 + pc1 == xv)
                model.Add(sum2 + pc2 == xv)
                model.Add(pc1 + pc2 <= xv)

                for t_name in set(s_vars_1) & set(s_vars_2):
                    model.Add(s_vars_1[t_name] + s_vars_2[t_name] <= 1)

                if s_vars_1:
                    room_demand_terms[s].append((req1, sum1))
                if s_vars_2:
                    room_demand_terms[s].append((req2, sum2))

    # Class constraints: <=1 lesson per slot, 0 student gaps, preserve shift start style
    for cls_name, c_indices in lessons_by_class.items():
        cls = class_map[cls_name]
        allowed = get_allowed_slots_for_shift(cls.shift)
        day_active: dict[int, cp_model.IntVar] = {}
        for s in allowed:
            act = model.NewBoolVar(f"act_{cls_name}_{s}")
            day_active[s] = act
            model.Add(sum(x[(i, s)] for i in c_indices) == act)

        starts: list[cp_model.IntVar] = []
        for pos, s in enumerate(allowed):
            st = model.NewBoolVar(f"st_{cls_name}_{s}")
            starts.append(st)
            if pos == 0:
                model.Add(st >= day_active[s])
            else:
                model.Add(st >= day_active[s] - day_active[allowed[pos - 1]])
        model.Add(sum(starts) <= 1)

        if cls.shift == 1 and 1 in day_active:
            cls_worked = model.NewBoolVar(f"cwork_{cls_name}")
            model.AddMaxEquality(cls_worked, list(day_active.values()))
            if hard_shift1_first_slot:
                model.Add(day_active[1] == cls_worked)
            else:
                late = model.NewIntVar(0, 1, f"clate_{cls_name}")
                model.Add(late >= cls_worked - day_active[1])
                penalties.append(1500 * late)
        if cls.shift == 1 and not orig_class_has_slot8.get(cls_name, False) and 8 in day_active:
            penalties.append(500 * day_active[8])
        elif cls.shift == 2 and not orig_class_has_slot7.get(cls_name, False) and 7 in day_active:
            penalties.append(350 * day_active[7])

    # Teacher constraints: <=1 lesson/slot, daily load cap, cross-shift & gap penalties
    all_teacher_names = sorted(
        set(teacher_map.keys())
        | {l.teacher_1 for l in master_day_lessons}
        | {l.teacher_2 for l in master_day_lessons if l.teacher_2}
    )
    for t_name in all_teacher_names:
        if t_name in absent_teachers:
            continue
        t_obj = teacher_map.get(t_name)
        max_day_cap = max(t_obj.max_hours_per_day if t_obj else 7, orig_teacher_load.get(t_name, 0))
        t_slots: list[cp_model.IntVar] = []
        for s in range(1, MAX_GLOBAL_SLOTS + 1):
            terms = teacher_busy_terms.get((t_name, s), [])
            bv = model.NewBoolVar(f"tb_{t_name}_{s}")
            t_slots.append(bv)
            if terms:
                model.Add(sum(terms) == bv)
            else:
                model.Add(bv == 0)

        model.Add(sum(t_slots) <= max_day_cap)

        if not orig_teacher_cross_shift.get(t_name, False):
            has_early = model.NewBoolVar(f"tearly_{t_name}")
            has_late = model.NewBoolVar(f"tlate_{t_name}")
            model.AddMaxEquality(has_early, t_slots[0:6])
            model.AddMaxEquality(has_late, t_slots[8:13])
            cross = model.NewBoolVar(f"tcross_{t_name}")
            model.Add(cross >= has_early + has_late - 1)
            penalties.append(400 * cross)

        t_starts: list[cp_model.IntVar] = []
        for idx_s in range(MAX_GLOBAL_SLOTS):
            st = model.NewBoolVar(f"tst_{t_name}_{idx_s}")
            t_starts.append(st)
            if idx_s == 0:
                model.Add(st >= t_slots[0])
            else:
                model.Add(st >= t_slots[idx_s] - t_slots[idx_s - 1])
        extra_blocks = model.NewIntVar(0, 7, f"tgap_{t_name}")
        model.Add(extra_blocks >= sum(t_starts) - 1)
        penalties.append(60 * extra_blocks)

    # Room pool capacities per slot
    total_room_cap = sum(r.capacity for r in rooms)
    hard_types = ("gym", "chemistry", "physics", "informatics", "technology")
    cap_by_hard_type = {rt: sum(r.capacity for r in rooms if r.supports_type(rt)) for rt in hard_types}
    shared_hard_groups: list[tuple[tuple[str, ...], int]] = []
    for i_a in range(len(hard_types)):
        for i_b in range(i_a + 1, len(hard_types)):
            rt_a, rt_b = hard_types[i_a], hard_types[i_b]
            rooms_overlap = [r for r in rooms if r.supports_type(rt_a) and r.supports_type(rt_b)]
            if rooms_overlap:
                rooms_union = [r for r in rooms if r.supports_type(rt_a) or r.supports_type(rt_b)]
                shared_hard_groups.append(((rt_a, rt_b), sum(r.capacity for r in rooms_union)))

    for s in range(1, MAX_GLOBAL_SLOTS + 1):
        slot_demands = room_demand_terms.get(s, [])
        if not slot_demands:
            continue
        model.Add(sum(expr for _, expr in slot_demands) <= total_room_cap)
        hard_by_rt: dict[str, list[cp_model.LinearExpr]] = defaultdict(list)
        for rt, expr in slot_demands:
            if is_hard_specialized_room_type(rt):
                hard_by_rt[rt].append(expr)
        for rt, exprs in hard_by_rt.items():
            model.Add(sum(exprs) <= cap_by_hard_type[rt])
        for group_rts, union_cap in shared_hard_groups:
            combined = [e for rt in group_rts for e in hard_by_rt.get(rt, [])]
            if combined:
                model.Add(sum(combined) <= union_cap)

    if penalties:
        model.Minimize(sum(penalties))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(time_limit_sec)
    solver.parameters.num_search_workers = 8
    status = solver.Solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return DayPlanResult(
            success=False,
            lessons=[],
            overrides=[],
            stats={},
            notes=[],
            errors=[f"Планировщик дня не смог подобрать расписание (статус: {solver.StatusName(status)})."],
        )

    # Extract solved Stage 1 slot placements
    # Entry: (orig_les, final_is_split, subj_1, t1, orig_r1, t1_ch, subj_2, t2, orig_r2, t2_ch, cancelled_group)
    slot_entries: dict[int, list[tuple[ScheduledLesson, bool, str, str, str, bool, str | None, str | None, str | None, bool, int | None]]] = defaultdict(list)

    for i, les in enumerate(master_day_lessons):
        cls = class_map[les.class_name]
        allowed = get_allowed_slots_for_shift(cls.shift)
        chosen_slot: int | None = None
        for s in allowed:
            if solver.Value(x[(i, s)]) == 1:
                chosen_slot = s
                break
        if chosen_slot is None:
            continue

        mode = lesson_modes[i]
        if mode == "healthy":
            slot_entries[chosen_slot].append((
                les, les.is_split, les.subject, les.teacher_1, les.room_1, False,
                les.subject_2, les.teacher_2, les.room_2, False, None,
            ))
        elif mode == "single_abs":
            new_t1 = next(
                t_name for (li, g, t_name, s_v), sv in sub.items()
                if li == i and g == 1 and s_v == chosen_slot and solver.Value(sv) == 1
            )
            slot_entries[chosen_slot].append((
                les, False, les.subject, new_t1, les.room_1, True,
                None, None, None, False, None,
            ))
        elif mode == "split_one_abs":
            abs_grp = lesson_abs_grp[i]
            if solver.Value(part_cancel_single[i]) == 1:
                if abs_grp == 1:
                    slot_entries[chosen_slot].append((
                        les, False, les.subject_2 or les.subject, les.teacher_2 or "", les.room_2 or les.room_1, False,
                        None, None, None, False, 1,
                    ))
                else:
                    slot_entries[chosen_slot].append((
                        les, False, les.subject, les.teacher_1, les.room_1, False,
                        None, None, None, False, 2,
                    ))
            else:
                new_t = next(
                    t_name for (li, g, t_name, s_v), sv in sub.items()
                    if li == i and g == abs_grp and s_v == chosen_slot and solver.Value(sv) == 1
                )
                if abs_grp == 1:
                    slot_entries[chosen_slot].append((
                        les, True, les.subject, new_t, les.room_1, True,
                        les.subject_2, les.teacher_2, les.room_2, False, None,
                    ))
                else:
                    slot_entries[chosen_slot].append((
                        les, True, les.subject, les.teacher_1, les.room_1, False,
                        les.subject_2, new_t, les.room_2, True, None,
                    ))
        else:
            # split_both_abs
            pc1_val = solver.Value(part_cancel_both[(i, 1, chosen_slot)]) == 1
            pc2_val = solver.Value(part_cancel_both[(i, 2, chosen_slot)]) == 1
            new_t1 = None if pc1_val else next(
                t_name for (li, g, t_name, s_v), sv in sub.items()
                if li == i and g == 1 and s_v == chosen_slot and solver.Value(sv) == 1
            )
            new_t2 = None if pc2_val else next(
                t_name for (li, g, t_name, s_v), sv in sub.items()
                if li == i and g == 2 and s_v == chosen_slot and solver.Value(sv) == 1
            )
            if pc1_val:
                slot_entries[chosen_slot].append((
                    les, False, les.subject_2 or les.subject, new_t2 or "", les.room_2 or les.room_1, True,
                    None, None, None, False, 1,
                ))
            elif pc2_val:
                slot_entries[chosen_slot].append((
                    les, False, les.subject, new_t1 or "", les.room_1, True,
                    None, None, None, False, 2,
                ))
            else:
                slot_entries[chosen_slot].append((
                    les, True, les.subject, new_t1 or "", les.room_1, True,
                    les.subject_2, new_t2, les.room_2, True, None,
                ))

    # Stage 2: Exact room assignment per slot
    solved_lessons: list[ScheduledLesson] = []
    solved_meta: dict[tuple[str, int], tuple[ScheduledLesson, ScheduledLesson, int | None]] = {}

    for s, entries in sorted(slot_entries.items()):
        assigned = _assign_day_rooms_for_slot(wd, s, entries, rooms, teacher_map)
        for solved_les, (orig_les, _, _, _, _, _, _, _, _, _, c_grp) in zip(assigned, entries):
            solved_lessons.append(solved_les)
            solved_meta[(solved_les.class_name, s)] = (solved_les, orig_les, c_grp)

    solved_lessons.sort(key=lambda l: (l.global_slot, l.class_name))

    # Build minimal DailyOverride diff against master_day_lessons
    orig_by_key: dict[tuple[str, int], ScheduledLesson] = {
        (l.class_name, l.global_slot): l for l in master_day_lessons
    }
    new_slot_by_orig_id: dict[int, int] = {
        id(orig_les): solved_les.global_slot
        for solved_les, orig_les, _ in solved_meta.values()
    }

    overrides: list[DailyOverride] = []
    notes: list[str] = []
    stats: dict[str, int | float] = {
        "replaced": 0,
        "moved": 0,
        "partial_cancelled": 0,
        "cancelled": 0,
        "room_changed": 0,
        "unchanged": 0,
        "total_lessons": len(solved_lessons),
        "solve_time_sec": round(time.perf_counter() - t0, 2),
    }

    for key in sorted(set(orig_by_key.keys()) | set(solved_meta.keys()), key=lambda k: (k[1], k[0])):
        cls_name, slot = key
        orig_at_slot = orig_by_key.get(key)
        solved_pack = solved_meta.get(key)
        loc_slot = _format_local_slot(cls_name, slot, class_map)

        if solved_pack is None and orig_at_slot is not None:
            moved_to = new_slot_by_orig_id.get(id(orig_at_slot))
            if moved_to is None:
                stats["cancelled"] = int(stats["cancelled"]) + 1
                is_manual_cancel = (cls_name, slot) in cancel_set
                reason = "Снятие (правило дня)" if is_manual_cancel else "Снятие (нет замены)"
                overrides.append(
                    DailyOverride(
                        date_str=date_str,
                        class_name=cls_name,
                        day=wd,
                        global_slot=slot,
                        action="cancel",
                        reason=reason,
                    )
                )
                subj_label = _fmt_day_subject(orig_at_slot.subject, orig_at_slot.subject_2)
                notes.append(f"❌ {cls_name} {loc_slot} ур. {subj_label} — {reason.lower()}")
            else:
                loc_to = _format_local_slot(cls_name, moved_to, class_map)
                overrides.append(
                    DailyOverride(
                        date_str=date_str,
                        class_name=cls_name,
                        day=wd,
                        global_slot=slot,
                        action="move_out",
                        reason=f"Перенос на {loc_to} ур.",
                    )
                )
            continue

        if solved_pack is None:
            continue

        solved_les, orig_les, c_grp = solved_pack
        if orig_les.global_slot == slot:
            exact_same = (
                solved_les.is_split == orig_les.is_split
                and solved_les.subject == orig_les.subject
                and solved_les.teacher_1 == orig_les.teacher_1
                and solved_les.room_1 == orig_les.room_1
                and solved_les.subject_2 == orig_les.subject_2
                and solved_les.teacher_2 == orig_les.teacher_2
                and solved_les.room_2 == orig_les.room_2
            )
            if exact_same:
                stats["unchanged"] = int(stats["unchanged"]) + 1
                continue

            # Partial split cancellation in place with surviving subgroup unchanged
            if c_grp in (1, 2):
                surv_t = orig_les.teacher_2 if c_grp == 1 else orig_les.teacher_1
                surv_r = (orig_les.room_2 or orig_les.room_1) if c_grp == 1 else orig_les.room_1
                if solved_les.teacher_1 == surv_t and solved_les.room_1 == surv_r:
                    stats["partial_cancelled"] = int(stats["partial_cancelled"]) + 1
                    reason = f"{c_grp}-я подгруппа без замены (сохранена присутствующая)"
                    overrides.append(
                        DailyOverride(
                            date_str=date_str,
                            class_name=cls_name,
                            day=wd,
                            global_slot=slot,
                            action="cancel",
                            subject=orig_les.subject,
                            subject_2=orig_les.subject_2,
                            is_split=True,
                            cancelled_group=c_grp,
                            reason=reason,
                        )
                    )
                    subj_label = _fmt_day_subject(orig_les.subject, orig_les.subject_2)
                    notes.append(f"🌓 {cls_name} {loc_slot} ур. {subj_label}: {c_grp} гр. снята, {surv_t} (каб. {surv_r}) ведёт")
                    continue

            # In-place replacement / room change / partial drop + room change
            reason_parts: list[str] = []
            teacher_changed = False
            if c_grp in (1, 2):
                stats["partial_cancelled"] = int(stats["partial_cancelled"]) + 1
                reason_parts.append(f"{c_grp} гр. снята")
                old_surv_t = orig_les.teacher_2 if c_grp == 1 else orig_les.teacher_1
                if solved_les.teacher_1 != old_surv_t:
                    teacher_changed = True
                    reason_parts.append(f"замена: {old_surv_t} → {solved_les.teacher_1}")
            else:
                if solved_les.teacher_1 != orig_les.teacher_1:
                    teacher_changed = True
                    reason_parts.append(f"{orig_les.teacher_1} → {solved_les.teacher_1}")
                if solved_les.is_split and solved_les.teacher_2 != orig_les.teacher_2:
                    teacher_changed = True
                    reason_parts.append(f"{orig_les.teacher_2} → {solved_les.teacher_2}")
                if teacher_changed:
                    stats["replaced"] = int(stats["replaced"]) + 1
                else:
                    stats["room_changed"] = int(stats["room_changed"]) + 1
                    reason_parts.append(f"смена каб. {orig_les.room_1} → {solved_les.room_1}")

            reason = " · ".join(reason_parts) or "Замена"
            overrides.append(
                DailyOverride(
                    date_str=date_str,
                    class_name=cls_name,
                    day=wd,
                    global_slot=slot,
                    action="replace",
                    subject=solved_les.subject,
                    subject_2=solved_les.subject_2,
                    is_split=solved_les.is_split,
                    new_teacher_1=solved_les.teacher_1,
                    new_room_1=solved_les.room_1,
                    new_teacher_2=solved_les.teacher_2,
                    new_room_2=solved_les.room_2,
                    original_slot=slot,
                    reason=reason,
                )
            )
            subj_label = _fmt_day_subject(solved_les.subject, solved_les.subject_2)
            notes.append(f"🔄 {cls_name} {loc_slot} ур. {subj_label}: {reason}")
        else:
            # Moved from another slot on the same day
            loc_from = _format_local_slot(cls_name, orig_les.global_slot, class_map)
            stats["moved"] = int(stats["moved"]) + 1
            reason_parts = [f"Перенос с {loc_from} ур."]
            if c_grp in (1, 2):
                stats["partial_cancelled"] = int(stats["partial_cancelled"]) + 1
                reason_parts.append(f"{c_grp} гр. снята")
                old_surv_t = orig_les.teacher_2 if c_grp == 1 else orig_les.teacher_1
                if solved_les.teacher_1 != old_surv_t:
                    stats["replaced"] = int(stats["replaced"]) + 1
                    reason_parts.append(f"{old_surv_t} → {solved_les.teacher_1}")
            else:
                t_changed = solved_les.teacher_1 != orig_les.teacher_1 or (
                    solved_les.is_split and solved_les.teacher_2 != orig_les.teacher_2
                )
                if t_changed:
                    stats["replaced"] = int(stats["replaced"]) + 1
                    if solved_les.teacher_1 != orig_les.teacher_1:
                        reason_parts.append(f"{orig_les.teacher_1} → {solved_les.teacher_1}")
                    if solved_les.is_split and solved_les.teacher_2 != orig_les.teacher_2:
                        reason_parts.append(f"{orig_les.teacher_2} → {solved_les.teacher_2}")
            reason = " · ".join(reason_parts)
            overrides.append(
                DailyOverride(
                    date_str=date_str,
                    class_name=cls_name,
                    day=wd,
                    global_slot=slot,
                    action="move_in",
                    subject=solved_les.subject,
                    subject_2=solved_les.subject_2,
                    is_split=solved_les.is_split,
                    new_teacher_1=solved_les.teacher_1,
                    new_room_1=solved_les.room_1,
                    new_teacher_2=solved_les.teacher_2,
                    new_room_2=solved_les.room_2,
                    original_slot=orig_les.global_slot,
                    reason=reason,
                )
            )
            subj_label = _fmt_day_subject(solved_les.subject, solved_les.subject_2)
            notes.append(f"↕️ {cls_name} {loc_from}→{loc_slot} ур. {subj_label} ({solved_les.teacher_1}, каб. {solved_les.room_1})")

    return DayPlanResult(
        success=True,
        lessons=solved_lessons,
        overrides=overrides,
        stats=stats,
        notes=notes[:30],
        errors=[],
    )


def _assign_day_rooms_for_slot(
    day: int,
    slot: int,
    entries: list[tuple[ScheduledLesson, bool, str, str, str, bool, str | None, str | None, str | None, bool, int | None]],
    rooms: list[Room],
    teacher_map: dict[str, Teacher],
) -> list[ScheduledLesson]:
    """Assign exact rooms for all lessons in a single (day, slot) via micro-CP-SAT."""
    # (entry_idx, grp_idx, subj, teacher_name, orig_room, teacher_changed, req_type)
    demands: list[tuple[int, int, str, str, str | None, bool, str]] = []
    for pos, (_, is_split, s1, t1, r1, t1_ch, s2, t2, r2, t2_ch, _) in enumerate(entries):
        demands.append((pos, 0, s1, t1, r1, t1_ch, get_required_room_type(s1)))
        if is_split and t2:
            subj2 = s2 or s1
            demands.append((pos, 1, subj2, t2, r2, t2_ch, get_required_room_type(subj2)))

    sub_model = cp_model.CpModel()
    y: dict[tuple[int, int], cp_model.IntVar] = {}
    obj_terms: list[cp_model.LinearExpr] = []

    for d_idx, (_, _, _, t_name, orig_room, t_changed, req_type) in enumerate(demands):
        t_obj = teacher_map.get(t_name)
        home_room = t_obj.home_room if t_obj else None
        hard_spec = is_hard_specialized_room_type(req_type)

        eligible: list[int] = []
        for r_idx, room in enumerate(rooms):
            if hard_spec and not room.supports_type(req_type):
                continue
            eligible.append(r_idx)
            var = sub_model.NewBoolVar(f"dy_{d_idx}_{r_idx}")
            y[(d_idx, r_idx)] = var

            score = 0
            if orig_room and room.number == orig_room:
                score += 80 if t_changed else 200
            if home_room and room.number == home_room:
                score += 100
            if req_type != "general" and room.supports_type(req_type):
                score += 30
            if req_type == "general" and room.room_type == "general":
                score += 10
            if score:
                obj_terms.append(score * var)

        if not eligible:
            raise RuntimeError(f"Нет подходящего кабинета в слоте (день={day}, урок={slot}) для типа {req_type}")
        sub_model.Add(sum(y[(d_idx, r_idx)] for r_idx in eligible) == 1)

    for r_idx, room in enumerate(rooms):
        vars_in_room = [y[(d_idx, r_idx)] for d_idx in range(len(demands)) if (d_idx, r_idx) in y]
        if vars_in_room:
            sub_model.Add(sum(vars_in_room) <= room.capacity)

    demands_by_pos: dict[int, list[int]] = defaultdict(list)
    for d_idx, (pos, _, _, _, _, _, _) in enumerate(demands):
        demands_by_pos[pos].append(d_idx)
    for d_indices in demands_by_pos.values():
        if len(d_indices) == 2:
            d0, d1 = d_indices
            for r_idx, room in enumerate(rooms):
                if room.capacity < 2 and (d0, r_idx) in y and (d1, r_idx) in y:
                    sub_model.Add(y[(d0, r_idx)] + y[(d1, r_idx)] <= 1)

    if obj_terms:
        sub_model.Maximize(sum(obj_terms))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 2.0
    status = solver.Solve(sub_model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise RuntimeError(f"Не удалось распределить кабинеты в слоте (день={day}, урок={slot})")

    chosen_room: dict[int, str] = {}
    for d_idx in range(len(demands)):
        for r_idx, room in enumerate(rooms):
            if (d_idx, r_idx) in y and solver.Value(y[(d_idx, r_idx)]) == 1:
                chosen_room[d_idx] = room.number
                break

    out: list[ScheduledLesson] = []
    for pos, (orig_les, is_split, s1, t1, _, _, s2, t2, _, _, _) in enumerate(entries):
        d_indices = demands_by_pos[pos]
        r1 = chosen_room[d_indices[0]]
        r2 = chosen_room[d_indices[1]] if len(d_indices) == 2 else None
        is_sub = (
            orig_les.global_slot != slot
            or is_split != orig_les.is_split
            or t1 != orig_les.teacher_1
            or r1 != orig_les.room_1
            or t2 != orig_les.teacher_2
            or r2 != orig_les.room_2
        )
        out.append(
            ScheduledLesson(
                day=day,
                global_slot=slot,
                class_name=orig_les.class_name,
                subject=s1,
                teacher_1=t1,
                room_1=r1,
                is_split=is_split,
                subject_2=s2,
                teacher_2=t2,
                room_2=r2,
                curriculum_id=orig_les.curriculum_id,
                is_substituted=is_sub,
            )
        )
    return out
