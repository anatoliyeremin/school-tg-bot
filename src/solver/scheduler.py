from __future__ import annotations

import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from ortools.sat.python import cp_model

from src.domain.constants import (
    MAX_GLOBAL_SLOTS,
    get_allowed_slots_for_shift,
    get_required_room_type,
    is_hard_specialized_room_type,
    is_hard_subject,
)
from src.domain.models import (
    CurriculumItem,
    Room,
    ScheduledLesson,
    SchoolClass,
    SolveMetrics,
    SolveResult,
    SolverSettings,
    Teacher,
)
from src.services.canteen import build_canteen_schedule
from src.solver.validator import validate_school_data


def solve_schedule(
    classes: list[SchoolClass],
    rooms: list[Room],
    teachers: list[Teacher],
    curriculum: list[CurriculumItem],
    settings: SolverSettings | None = None,
    *,
    preserve_days_from: list[ScheduledLesson] | None = None,
) -> SolveResult:
    """
    Two-stage OR-Tools CP-SAT solver:
      Stage 1: Exact weekly timetable + teacher assignment + zero student gaps +
               balanced daily load + required rooms + optional day preservation +
               room-pool capacities + soft ergonomic/spacing/preference optimization.
      Stage 2: Per-(day, slot) exact room assignment maximizing home_room matches.
    """
    settings = settings or SolverSettings()
    report = validate_school_data(classes, rooms, teachers, curriculum)
    if not report.is_valid:
        return SolveResult(success=False, errors=report.errors, warnings=report.warnings)

    t0 = time.perf_counter()

    canteen_assignments, canteen_warnings = build_canteen_schedule(classes, settings.canteen_tables)
    all_warnings = list(report.warnings) + canteen_warnings
    canteen_by_class = {c.class_name: c for c in canteen_assignments}

    class_map = {c.name: c for c in classes}
    teacher_map = {t.name: t for t in teachers}

    # Index curriculum items
    items = list(curriculum)
    items_by_class: dict[str, list[int]] = defaultdict(list)
    items_by_teacher: dict[str, list[int]] = defaultdict(list)
    items_by_class_subject: dict[tuple[str, str], list[int]] = defaultdict(list)
    class_total_hours: dict[str, int] = defaultdict(int)

    for idx, item in enumerate(items):
        items_by_class[item.class_name].append(idx)
        items_by_teacher[item.teacher_1].append(idx)
        if item.is_split and item.teacher_2:
            items_by_teacher[item.teacher_2].append(idx)
        items_by_class_subject[(item.class_name, item.subject)].append(idx)
        class_total_hours[item.class_name] += item.hours_per_week

    model = cp_model.CpModel()

    # Decision vars: x[idx, day, slot]
    x: dict[tuple[int, int, int], cp_model.IntVar] = {}
    p: dict[tuple[int, int, int], cp_model.IntVar] = {}  # pair start vars

    for idx, item in enumerate(items):
        cls = class_map[item.class_name]
        allowed = get_allowed_slots_for_shift(cls.shift)
        t1_unavail_slots = set(teacher_map[item.teacher_1].unavailable_slots) if item.teacher_1 in teacher_map else set()
        t2_unavail_slots = (
            set(teacher_map[item.teacher_2].unavailable_slots)
            if (item.is_split and item.teacher_2 and item.teacher_2 in teacher_map)
            else set()
        )
        blocked_item_slots = t1_unavail_slots | t2_unavail_slots
        for d in range(5):
            for s in allowed:
                xv = model.NewBoolVar(f"x_{idx}_{d}_{s}")
                x[(idx, d, s)] = xv
                if f"{d}:{s}" in blocked_item_slots:
                    model.Add(xv == 0)

        # Exact weekly hours
        model.Add(sum(x[(idx, d, s)] for d in range(5) for s in allowed) == item.hours_per_week)

        # Fixed slot pinning
        if item.fixed_day is not None and item.fixed_slot is not None:
            model.Add(x[(idx, item.fixed_day, item.fixed_slot)] == 1)

        # Mandatory paired lessons (e.g. 2 consecutive Труд(техн))
        if item.is_paired and item.hours_per_week >= 2:
            pair_vars_all: list[cp_model.IntVar] = []
            for d in range(5):
                day_pairs: list[cp_model.IntVar] = []
                for pos in range(len(allowed) - 1):
                    s = allowed[pos]
                    pv = model.NewBoolVar(f"p_{idx}_{d}_{s}")
                    p[(idx, d, s)] = pv
                    pair_vars_all.append(pv)
                    day_pairs.append(pv)
                    model.Add(x[(idx, d, s)] >= pv)
                    model.Add(x[(idx, d, s + 1)] >= pv)
                # Prevent overlapping pairs on same day (unless max_per_day >= 4)
                if item.max_per_day <= 2:
                    model.Add(sum(day_pairs) <= 1)
                    # If pair is placed on day d and hours_per_week is even, x must match pair
            pairs_needed = item.hours_per_week // 2
            model.Add(sum(pair_vars_all) == pairs_needed)
            if item.hours_per_week % 2 == 0:
                for d in range(5):
                    for pos, s in enumerate(allowed):
                        covering = []
                        if (idx, d, s) in p:
                            covering.append(p[(idx, d, s)])
                        if pos > 0 and (idx, d, allowed[pos - 1]) in p:
                            covering.append(p[(idx, d, allowed[pos - 1])])
                        model.Add(x[(idx, d, s)] == sum(covering))

    # Max identical subject per day per class
    for (cls_name, subj), sub_indices in items_by_class_subject.items():
        cls = class_map[cls_name]
        allowed = get_allowed_slots_for_shift(cls.shift)
        max_day = max(items[i].max_per_day for i in sub_indices)
        for d in range(5):
            model.Add(sum(x[(i, d, s)] for i in sub_indices for s in allowed) <= max_day)

    # Class constraints: <=1 lesson/slot, <= max_daily_lessons, ZERO GAPS, canteen presence
    active: dict[tuple[str, int, int], cp_model.IntVar] = {}
    penalties: list[cp_model.LinearExpr] = []

    for cls in classes:
        allowed = get_allowed_slots_for_shift(cls.shift)
        c_indices = items_by_class[cls.name]
        tot_cls = class_total_hours[cls.name]
        min_target = tot_cls // 5
        max_target = (tot_cls + 4) // 5
        fixed_on_day = [0, 0, 0, 0, 0]
        avail_cap_on_day = [0, 0, 0, 0, 0]
        has_paired_cls = False
        for i in c_indices:
            it = items[i]
            if it.fixed_day is not None and it.fixed_slot is not None and 0 <= it.fixed_day <= 4:
                fixed_on_day[it.fixed_day] += 1
            if it.is_paired and it.hours_per_week >= 2:
                has_paired_cls = True
            t1_unavail = set(teacher_map[it.teacher_1].unavailable_days) if it.teacher_1 in teacher_map else set()
            t2_unavail = (
                set(teacher_map[it.teacher_2].unavailable_days)
                if (it.is_split and it.teacher_2 and it.teacher_2 in teacher_map)
                else set()
            )
            t1_unavail_s = set(teacher_map[it.teacher_1].unavailable_slots) if it.teacher_1 in teacher_map else set()
            t2_unavail_s = (
                set(teacher_map[it.teacher_2].unavailable_slots)
                if (it.is_split and it.teacher_2 and it.teacher_2 in teacher_map)
                else set()
            )
            item_blocked_s = t1_unavail_s | t2_unavail_s
            blocked_days = t1_unavail | t2_unavail
            cap = min(it.max_per_day, it.hours_per_week)
            if not item_blocked_s:
                if allowed:
                    for dd in range(5):
                        if dd not in blocked_days:
                            avail_cap_on_day[dd] += cap
            else:
                for dd in range(5):
                    if dd not in blocked_days and any(f"{dd}:{s}" not in item_blocked_s for s in allowed):
                        avail_cap_on_day[dd] += cap

        enforce_hard_balance = (
            preserve_days_from is None
            and tot_cls >= 5
            and max(fixed_on_day) <= max_target
            and (not has_paired_cls or max_target >= 2)
            and all(avail_cap_on_day[dd] >= min_target for dd in range(5))
        )

        for d in range(5):
            day_active: list[cp_model.IntVar] = []
            for s in allowed:
                act = model.NewBoolVar(f"act_{cls.name}_{d}_{s}")
                active[(cls.name, d, s)] = act
                day_active.append(act)
                if c_indices:
                    model.Add(sum(x[(i, d, s)] for i in c_indices) == act)
                else:
                    model.Add(act == 0)

            # Daily lesson limit (5-6 -> 6, 7-9 -> 7, 10-11 -> 8)
            model.Add(sum(day_active) <= cls.max_lessons_per_day)

            # Zero student gaps: at most 1 contiguous block start per day
            starts: list[cp_model.IntVar] = []
            for pos, s in enumerate(allowed):
                st = model.NewBoolVar(f"st_{cls.name}_{d}_{s}")
                starts.append(st)
                if pos == 0:
                    model.Add(st >= active[(cls.name, d, s)])
                else:
                    model.Add(st >= active[(cls.name, d, s)] - active[(cls.name, d, allowed[pos - 1])])
            model.Add(sum(starts) <= 1)

            # Shift 1 ALWAYS starts at lesson 1 (slot 1) on every day the class has lessons
            if cls.shift == 1 and (cls.name, d, 1) in active:
                day_worked = model.NewBoolVar(f"s1w_{cls.name}_{d}")
                model.AddMaxEquality(day_worked, day_active)
                model.Add(active[(cls.name, d, 1)] == day_worked)

            if cls.shift == 1 and (cls.name, d, 8) in active:
                penalties.append(600 * active[(cls.name, d, 8)])

            # Balanced daily class load: keep day load within [floor(tot/5), ceil(tot/5)] (max diff <= 1)
            if enforce_hard_balance:
                day_sum = sum(day_active)
                model.Add(day_sum >= min_target)
                model.Add(day_sum <= max_target)
            elif preserve_days_from is None and tot_cls >= 5:
                day_cnt_cls = model.NewIntVar(0, cls.max_lessons_per_day, f"dc_cls_{cls.name}_{d}")
                model.Add(day_cnt_cls == sum(day_active))
                over_target = model.NewIntVar(0, cls.max_lessons_per_day, f"over_cls_{cls.name}_{d}")
                under_target = model.NewIntVar(0, cls.max_lessons_per_day, f"under_cls_{cls.name}_{d}")
                model.Add(over_target >= day_cnt_cls - max_target)
                model.Add(under_target >= min_target - day_cnt_cls)
                penalties.append(1800 * (over_target + under_target))

            # Shift 2 prefers starting at >= 8 (penalize slot 7 = 0th lesson)
            if cls.shift == 2 and (cls.name, d, 7) in active:
                penalties.append(400 * active[(cls.name, d, 7)])

            # Canteen coverage for full-week schedules (>= 15 hrs/week)
            if class_total_hours[cls.name] >= 15 and cls.name in canteen_by_class:
                brk = canteen_by_class[cls.name].break_number
                canteen_slot = brk if cls.shift == 1 else (7 + brk)
                if (cls.name, d, canteen_slot) in active:
                    model.Add(active[(cls.name, d, canteen_slot)] == 1)

    # Teacher constraints: <=1 lesson/slot across ALL classes & shifts, unavailable days, max/day,
    # soft penalties for cross-shift splits, teacher gaps, preferred day off, light days, preferred shift.
    t_busy: dict[tuple[str, int, int], cp_model.IntVar] = {}
    for t in teachers:
        t_indices = items_by_teacher[t.name]
        t_unavail_slots = set(t.unavailable_slots)
        for d in range(5):
            day_slots: list[cp_model.IntVar] = []
            for s in range(1, MAX_GLOBAL_SLOTS + 1):
                relevant = [x[(i, d, s)] for i in t_indices if (i, d, s) in x]
                bvar = model.NewBoolVar(f"tb_{t.name}_{d}_{s}")
                t_busy[(t.name, d, s)] = bvar
                day_slots.append(bvar)
                if relevant:
                    model.Add(sum(relevant) == bvar)
                else:
                    model.Add(bvar == 0)

            if d in t.unavailable_days:
                for bvar in day_slots:
                    model.Add(bvar == 0)
            elif t_unavail_slots:
                for s_idx, bvar in enumerate(day_slots, start=1):
                    if f"{d}:{s_idx}" in t_unavail_slots:
                        model.Add(bvar == 0)

            day_total = model.NewIntVar(0, MAX_GLOBAL_SLOTS, f"ttot_{t.name}_{d}")
            model.Add(day_total == sum(day_slots))
            model.Add(day_total <= t.max_hours_per_day)

            # Day worked indicator
            worked = model.NewBoolVar(f"twork_{t.name}_{d}")
            model.AddMaxEquality(worked, day_slots)

            # Preferred day off (soft)
            if t.preferred_day_off == d:
                penalties.append(1200 * worked)
                penalties.append(100 * day_total)

            # Preferred light day (<= 3 lessons)
            if d in t.preferred_light_days:
                excess = model.NewIntVar(0, MAX_GLOBAL_SLOTS, f"tlight_{t.name}_{d}")
                model.Add(excess >= day_total - 3)
                penalties.append(350 * excess)

            # Preferred shift penalty
            if t.preferred_shift == 1:
                for s in range(9, 14):
                    penalties.append(250 * t_busy[(t.name, d, s)])
            elif t.preferred_shift == 2:
                for s in range(1, 7):
                    penalties.append(250 * t_busy[(t.name, d, s)])

            # Cross-shift split penalty: having lessons in BOTH early shift 1 (1..6) AND late shift 2 (9..13)
            has_early = model.NewBoolVar(f"tearly_{t.name}_{d}")
            has_late = model.NewBoolVar(f"tlate_{t.name}_{d}")
            model.AddMaxEquality(has_early, [t_busy[(t.name, d, s)] for s in range(1, 7)])
            model.AddMaxEquality(has_late, [t_busy[(t.name, d, s)] for s in range(9, 14)])
            cross_split = model.NewBoolVar(f"tcross_{t.name}_{d}")
            model.Add(cross_split >= has_early + has_late - 1)
            penalties.append(5000 * cross_split)

            # Minimize teacher gaps (extra contiguous blocks on same day)
            t_starts: list[cp_model.IntVar] = []
            for s in range(1, MAX_GLOBAL_SLOTS + 1):
                st = model.NewBoolVar(f"tst_{t.name}_{d}_{s}")
                t_starts.append(st)
                if s == 1:
                    model.Add(st >= t_busy[(t.name, d, 1)])
                else:
                    model.Add(st >= t_busy[(t.name, d, s)] - t_busy[(t.name, d, s - 1)])
            extra_blocks = model.NewIntVar(0, 7, f"tgap_{t.name}_{d}")
            model.Add(extra_blocks >= sum(t_starts) - 1)
            penalties.append(600 * extra_blocks)

            # Span tightness: penalize empty gap slots between first and last lesson of teacher
            # Using direct indicator sum: slot s is inside [first, last] iff prefix_worked[s] and suffix_worked[s]
            prefix = []
            suffix = []
            for s in range(1, MAX_GLOBAL_SLOTS + 1):
                p_var = model.NewBoolVar(f"tp_{t.name}_{d}_{s}")
                model.AddMaxEquality(p_var, [t_busy[(t.name, d, k)] for k in range(1, s + 1)])
                prefix.append(p_var)
                s_var = model.NewBoolVar(f"ts_{t.name}_{d}_{s}")
                model.AddMaxEquality(s_var, [t_busy[(t.name, d, k)] for k in range(s, MAX_GLOBAL_SLOTS + 1)])
                suffix.append(s_var)
            for idx_s in range(MAX_GLOBAL_SLOTS):
                s = idx_s + 1
                gap_here = model.NewBoolVar(f"tgap_slot_{t.name}_{d}_{s}")
                model.Add(gap_here >= prefix[idx_s] + suffix[idx_s] - t_busy[(t.name, d, s)] - 1)
                penalties.append(150 * gap_here)

    # Room pool capacities & pinned required_room capacities at every (day, global_slot)
    room_map_obj = {r.number: r for r in rooms}
    pinned_items_by_room: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for idx, item in enumerate(items):
        if item.required_room_1:
            pinned_items_by_room[item.required_room_1].append((idx, 1))
        if item.is_split and item.required_room_2:
            pinned_items_by_room[item.required_room_2].append((idx, 1))

    total_room_cap = sum(r.capacity for r in rooms)
    hard_types = ("gym", "chemistry", "physics", "informatics", "technology")
    cap_by_hard_type = {rt: sum(r.capacity for r in rooms if r.supports_type(rt)) for rt in hard_types}

    # Check if any pair of hard types shares a room so combined demand never exceeds union capacity
    shared_hard_groups: list[tuple[tuple[str, ...], int]] = []
    for i_a in range(len(hard_types)):
        for i_b in range(i_a + 1, len(hard_types)):
            rt_a, rt_b = hard_types[i_a], hard_types[i_b]
            rooms_union = [r for r in rooms if r.supports_type(rt_a) or r.supports_type(rt_b)]
            rooms_overlap = [r for r in rooms if r.supports_type(rt_a) and r.supports_type(rt_b)]
            if rooms_overlap:
                shared_hard_groups.append(((rt_a, rt_b), sum(r.capacity for r in rooms_union)))

    for d in range(5):
        for s in range(1, MAX_GLOBAL_SLOTS + 1):
            all_terms = []
            hard_terms: dict[str, list[cp_model.LinearExpr]] = defaultdict(list)
            for idx, item in enumerate(items):
                if (idx, d, s) not in x:
                    continue
                mult = 2 if item.is_split else 1
                term = mult * x[(idx, d, s)]
                all_terms.append(term)
                req_1 = get_required_room_type(item.subject)
                if is_hard_specialized_room_type(req_1):
                    hard_terms[req_1].append(x[(idx, d, s)])
                if item.is_split:
                    req_2 = get_required_room_type(item.subject_2 or item.subject)
                    if is_hard_specialized_room_type(req_2):
                        hard_terms[req_2].append(x[(idx, d, s)])

            if all_terms:
                model.Add(sum(all_terms) <= total_room_cap)
            for rt, terms in hard_terms.items():
                if terms:
                    model.Add(sum(terms) <= cap_by_hard_type[rt])
            for group_rts, union_cap in shared_hard_groups:
                combined = [t for rt in group_rts for t in hard_terms.get(rt, [])]
                if combined:
                    model.Add(sum(combined) <= union_cap)
            for r_num, pairs_in_room in pinned_items_by_room.items():
                rm_obj = room_map_obj.get(r_num)
                if not rm_obj:
                    continue
                p_terms = [mult * x[(idx, d, s)] for idx, mult in pairs_in_room if (idx, d, s) in x]
                if p_terms:
                    model.Add(sum(p_terms) <= rm_obj.capacity)

    # Preserve existing day distribution if recalculating with preserve_days_from
    if preserve_days_from:
        id_to_idx: dict[int, int] = {item.id: idx for idx, item in enumerate(items) if item.id is not None}
        sig_to_indices: dict[tuple[str, str, str, str | None], list[int]] = defaultdict(list)
        for idx, item in enumerate(items):
            sig_to_indices[(item.class_name, item.subject, item.teacher_1, item.teacher_2)].append(idx)

        preserved_counts: dict[int, list[int]] = {idx: [0, 0, 0, 0, 0] for idx in range(len(items))}
        for les in preserve_days_from:
            matched_idx: int | None = None
            if les.curriculum_id is not None and les.curriculum_id in id_to_idx:
                matched_idx = id_to_idx[les.curriculum_id]
            else:
                cand_list = sig_to_indices.get((les.class_name, les.subject, les.teacher_1, les.teacher_2), [])
                for c_idx in cand_list:
                    if sum(preserved_counts[c_idx]) < items[c_idx].hours_per_week:
                        matched_idx = c_idx
                        break
            if matched_idx is not None and 0 <= les.day <= 4:
                preserved_counts[matched_idx][les.day] += 1

        for idx, item in enumerate(items):
            day_cnts = preserved_counts[idx]
            if sum(day_cnts) == item.hours_per_week:
                allowed = get_allowed_slots_for_shift(class_map[item.class_name].shift)
                for d in range(5):
                    model.Add(sum(x[(idx, d, s)] for s in allowed) == day_cnts[d])

    # Weekly subject spacing + optional SanPiN
    for idx, item in enumerate(items):
        cls = class_map[item.class_name]
        allowed = get_allowed_slots_for_shift(cls.shift)

        if not item.is_paired:
            day_used: list[cp_model.IntVar] = []
            for d in range(5):
                cnt = model.NewIntVar(0, item.max_per_day, f"dcnt_{idx}_{d}")
                model.Add(cnt == sum(x[(idx, d, s)] for s in allowed))
                used = model.NewBoolVar(f"dused_{idx}_{d}")
                model.Add(cnt >= used)
                model.Add(cnt <= item.max_per_day * used)
                day_used.append(used)

                # Penalize >=2 lessons of same subject on same day when hours <= 3
                if item.hours_per_week <= 3:
                    extra = model.NewIntVar(0, item.max_per_day, f"dext_{idx}_{d}")
                    model.Add(extra >= cnt - 1)
                    penalties.append(500 * extra)
                elif item.hours_per_week <= 5:
                    extra = model.NewIntVar(0, item.max_per_day, f"dext_{idx}_{d}")
                    model.Add(extra >= cnt - 1)
                    penalties.append(120 * extra)

            # For 2 or 3 hours per week, avoid adjacent days -> 3 hrs goes Mon-Wed-Fri!
            if item.hours_per_week in (2, 3):
                for d in range(4):
                    adj = model.NewBoolVar(f"adj_{idx}_{d}")
                    model.Add(adj >= day_used[d] + day_used[d + 1] - 1)
                    penalties.append(380 * adj)

        # Optional SanPiN: hard subjects ideally on shift-local lessons 2..4
        hard_subj = is_hard_subject(item.subject) or bool(
            item.is_split and item.subject_2 and is_hard_subject(item.subject_2)
        )
        if settings.sanpin_enabled and hard_subj:
            for d in range(5):
                for s in allowed:
                    local_pos = s if cls.shift == 1 else (s - 7)
                    if local_pos not in (2, 3, 4):
                        penalties.append(40 * x[(idx, d, s)])

    if penalties:
        model.Minimize(sum(penalties))

    solver = cp_model.CpSolver()
    elapsed_build = time.perf_counter() - t0
    solver.parameters.max_time_in_seconds = max(1.0, float(settings.solver_time_limit) - elapsed_build)
    solver.parameters.num_search_workers = 8

    status = solver.Solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return SolveResult(
            success=False,
            errors=[
                f"Решатель не смог найти допустимое расписание (статус: {solver.StatusName(status)}). "
                "Проверьте нагрузку учителей и нехватку профильных кабинетов."
            ],
            warnings=all_warnings,
        )

    # Extract Stage 1 lessons without rooms
    raw_lessons_by_slot: dict[tuple[int, int], list[tuple[int, CurriculumItem]]] = defaultdict(list)
    for idx, item in enumerate(items):
        cls = class_map[item.class_name]
        for d in range(5):
            for s in get_allowed_slots_for_shift(cls.shift):
                if solver.Value(x[(idx, d, s)]) == 1:
                    raw_lessons_by_slot[(d, s)].append((idx, item))

    # Stage 2: Exact Room Assignment per (day, global_slot)
    scheduled_lessons: list[ScheduledLesson] = []
    home_room_hits = 0
    total_room_demands = 0

    sorted_slots = sorted(raw_lessons_by_slot.items())
    if len(sorted_slots) > 4:
        with ThreadPoolExecutor(max_workers=min(8, len(sorted_slots))) as executor:
            slot_results = list(
                executor.map(
                    lambda item: _assign_rooms_for_slot(item[0][0], item[0][1], item[1], rooms, teacher_map),
                    sorted_slots,
                )
            )
    else:
        slot_results = [
            _assign_rooms_for_slot(d, s, slot_items, rooms, teacher_map)
            for (d, s), slot_items in sorted_slots
        ]

    for assigned, hits, demands in slot_results:
        scheduled_lessons.extend(assigned)
        home_room_hits += hits
        total_room_demands += demands

    # Compute quality metrics
    teacher_gaps = 0
    cross_shift_days = 0
    shift2_zero_lessons = 0

    for t in teachers:
        for d in range(5):
            busy_slots = [s for s in range(1, MAX_GLOBAL_SLOTS + 1) if solver.Value(t_busy[(t.name, d, s)]) == 1]
            if not busy_slots:
                continue
            if any(s <= 6 for s in busy_slots) and any(s >= 9 for s in busy_slots):
                cross_shift_days += 1
            teacher_gaps += (busy_slots[-1] - busy_slots[0] + 1) - len(busy_slots)

    for les in scheduled_lessons:
        cls = class_map[les.class_name]
        if cls.shift == 2 and les.global_slot == 7:
            shift2_zero_lessons += 1

    elapsed = round(time.perf_counter() - t0, 2)
    home_pct = round(100.0 * home_room_hits / total_room_demands, 1) if total_room_demands else 100.0

    metrics = SolveMetrics(
        status=solver.StatusName(status),
        solve_time_sec=elapsed,
        total_lessons=len(scheduled_lessons),
        teacher_gaps=teacher_gaps,
        cross_shift_days=cross_shift_days,
        shift2_zero_lessons=shift2_zero_lessons,
        home_room_match_pct=home_pct,
        hard_violations=0,
        warnings=all_warnings,
    )

    return SolveResult(
        success=True,
        lessons=scheduled_lessons,
        canteen_assignments=canteen_assignments,
        metrics=metrics,
        warnings=all_warnings,
    )


def _assign_rooms_for_slot(
    day: int,
    slot: int,
    slot_items: list[tuple[int, CurriculumItem]],
    rooms: list[Room],
    teacher_map: dict[str, Teacher],
) -> tuple[list[ScheduledLesson], int, int]:
    """
    Assign exact rooms to every group in a single (day, slot) via micro-CP-SAT.
    Guarantees:
      - Hard specialized subjects go only to matching rooms
      - Room capacity is never exceeded
      - Split lessons get 2 distinct rooms (or 2 zones of gym if gym split)
      - Maximizes home_room matches and soft profile matches
    """
    # Build group demands: (item_pos, group_idx 0|1, item, teacher_name, req_type, required_room)
    demands: list[tuple[int, int, CurriculumItem, str, str, str | None]] = []
    for pos, (_, item) in enumerate(slot_items):
        req_1 = get_required_room_type(item.subject)
        demands.append((pos, 0, item, item.teacher_1, req_1, item.required_room_1))
        if item.is_split and item.teacher_2:
            req_2 = get_required_room_type(item.subject_2 or item.subject)
            demands.append((pos, 1, item, item.teacher_2, req_2, item.required_room_2))

    sub_model = cp_model.CpModel()
    y: dict[tuple[int, int], cp_model.IntVar] = {}
    obj_terms: list[cp_model.LinearExpr] = []

    for d_idx, (_, _, _, t_name, req_type, req_room) in enumerate(demands):
        t_obj = teacher_map.get(t_name)
        home_room = t_obj.home_room if t_obj else None
        hard_spec = is_hard_specialized_room_type(req_type)

        eligible_rooms: list[int] = []
        for r_idx, room in enumerate(rooms):
            if req_room and room.number != req_room:
                continue
            if not req_room and hard_spec and not room.supports_type(req_type):
                continue
            eligible_rooms.append(r_idx)
            var = sub_model.NewBoolVar(f"y_{d_idx}_{r_idx}")
            y[(d_idx, r_idx)] = var

            score = 0
            if home_room and room.number == home_room:
                score += 100
            if req_type != "general" and room.supports_type(req_type):
                score += 30
            if req_type == "general" and room.room_type == "general":
                score += 10
            if score:
                obj_terms.append(score * var)

        if not eligible_rooms:
            raise RuntimeError(f"Нет подходящего кабинета в слоте (день={day}, урок={slot}) для типа {req_type}")
        sub_model.Add(sum(y[(d_idx, r_idx)] for r_idx in eligible_rooms) == 1)

    # Room capacity constraints
    for r_idx, room in enumerate(rooms):
        vars_in_room = [y[(d_idx, r_idx)] for d_idx in range(len(demands)) if (d_idx, r_idx) in y]
        if vars_in_room:
            sub_model.Add(sum(vars_in_room) <= room.capacity)

    # Split groups of the same lesson must use distinct rooms (when possible, i.e., capacity=1 rooms or different rooms)
    demands_by_pos: dict[int, list[int]] = defaultdict(list)
    for d_idx, (pos, _, _, _, _, _) in enumerate(demands):
        demands_by_pos[pos].append(d_idx)
    for pos, d_indices in demands_by_pos.items():
        if len(d_indices) == 2:
            d0, d1 = d_indices
            for r_idx, room in enumerate(rooms):
                if room.capacity < 2 and (d0, r_idx) in y and (d1, r_idx) in y:
                    sub_model.Add(y[(d0, r_idx)] + y[(d1, r_idx)] <= 1)

    if obj_terms:
        sub_model.Maximize(sum(obj_terms))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 2.0
    solver.parameters.num_search_workers = 1
    status = solver.Solve(sub_model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise RuntimeError(f"Не удалось распределить кабинеты в слоте (день={day}, урок={slot})")

    chosen_room: dict[int, str] = {}
    home_hits = 0
    for d_idx, (_, _, _, t_name, _, _) in enumerate(demands):
        t_obj = teacher_map.get(t_name)
        home_room = t_obj.home_room if t_obj else None
        for r_idx, room in enumerate(rooms):
            if (d_idx, r_idx) in y and solver.Value(y[(d_idx, r_idx)]) == 1:
                chosen_room[d_idx] = room.number
                if home_room and room.number == home_room:
                    home_hits += 1
                break

    lessons_out: list[ScheduledLesson] = []
    for pos, (orig_idx, item) in enumerate(slot_items):
        d_indices = demands_by_pos[pos]
        r1 = chosen_room[d_indices[0]]
        r2 = chosen_room[d_indices[1]] if len(d_indices) == 2 else None
        lessons_out.append(
            ScheduledLesson(
                day=day,
                global_slot=slot,
                class_name=item.class_name,
                subject=item.subject,
                teacher_1=item.teacher_1,
                room_1=r1,
                is_split=item.is_split,
                subject_2=item.subject_2,
                teacher_2=item.teacher_2,
                room_2=r2,
                curriculum_id=item.id or orig_idx,
            )
        )

    return lessons_out, home_hits, len(demands)
