from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from src.domain.constants import (
    ROOM_TYPE_LABELS_RU,
    get_allowed_slots_for_shift,
    get_required_room_type,
    is_hard_specialized_room_type,
)
from src.domain.models import CurriculumItem, Room, SchoolClass, Teacher


@dataclass
class ValidationReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return len(self.errors) == 0


def validate_school_data(
    classes: list[SchoolClass],
    rooms: list[Room],
    teachers: list[Teacher],
    curriculum: list[CurriculumItem],
) -> ValidationReport:
    """Run mathematical feasibility and consistency checks before CP-SAT."""
    report = ValidationReport()

    if not classes:
        report.errors.append("Список классов пуст. Загрузите классы через Excel.")
    if not rooms:
        report.errors.append("Список кабинетов пуст. Загрузите кабинеты через Excel.")
    if not teachers:
        report.errors.append("Список учителей пуст. Загрузите учителей через Excel.")
    if not curriculum:
        report.errors.append("Учебный план пуст. Загрузите учебный план через Excel.")
    if report.errors:
        return report

    class_map = {c.name: c for c in classes}
    teacher_map = {t.name: t for t in teachers}
    room_map = {r.number: r for r in rooms}

    # Warn on unknown home rooms or unknown homeroom_class
    for t in teachers:
        if t.home_room and t.home_room not in room_map:
            report.warnings.append(f"У учителя {t.name} указан закрепленный кабинет '{t.home_room}', которого нет в фонде кабинетов.")
        if t.homeroom_class and t.homeroom_class not in class_map:
            report.warnings.append(f"У учителя {t.name} указано классное руководство '{t.homeroom_class}', которого нет в списке классов.")

    class_hours: dict[str, int] = defaultdict(int)
    teacher_hours: dict[str, int] = defaultdict(int)
    teacher_shifts: dict[str, set[int]] = defaultdict(set)
    spec_demand_by_shift: dict[tuple[int, str], int] = defaultdict(int)
    fixed_teacher_slots: dict[tuple[str, int, int], list[str]] = defaultdict(list)
    fixed_room_slots: dict[tuple[str, int, int], int] = defaultdict(int)

    for idx, item in enumerate(curriculum, start=1):
        if item.class_name not in class_map:
            report.errors.append(f"Строка {idx}: неизвестный класс '{item.class_name}'.")
            continue
        cls = class_map[item.class_name]

        if item.hours_per_week <= 0:
            report.errors.append(f"Строка {idx} ({item.class_name} {item.subject}): часы в неделю должны быть > 0.")
            continue

        if item.teacher_1 not in teacher_map:
            report.errors.append(f"Строка {idx} ({item.class_name} {item.subject}): неизвестный учитель '{item.teacher_1}'.")

        if item.is_split:
            if not item.teacher_2:
                report.errors.append(f"Строка {idx} ({item.class_name} {item.subject}): для деления на подгруппы нужен 2-й учитель.")
            elif item.teacher_2 not in teacher_map:
                report.errors.append(f"Строка {idx} ({item.class_name} {item.subject}): неизвестный 2-й учитель '{item.teacher_2}'.")
            elif item.teacher_2 == item.teacher_1:
                report.errors.append(f"Строка {idx} ({item.class_name} {item.subject}): при делении учителя должны быть разными.")

        if item.is_paired and item.hours_per_week % 2 != 0:
            report.warnings.append(
                f"Строка {idx} ({item.class_name} {item.subject}): обязательная пара, но {item.hours_per_week} ч/нед (нечетное число)."
            )

        if item.fixed_day is not None and not (0 <= item.fixed_day <= 4):
            report.errors.append(f"Строка {idx} ({item.class_name} {item.subject}): неверный фиксированный день {item.fixed_day}.")

        if item.fixed_slot is not None:
            allowed = get_allowed_slots_for_shift(cls.shift)
            if item.fixed_slot not in allowed:
                report.errors.append(
                    f"Строка {idx} ({item.class_name} {item.subject}): фиксированный слот {item.fixed_slot} "
                    f"не подходит для {cls.shift}-й смены (допустимо {allowed[0]}..{allowed[-1]})."
                )

        if not item.is_paired and item.hours_per_week > 5 * item.max_per_day:
            report.errors.append(
                f"Строка {idx} ({item.class_name} {item.subject}): {item.hours_per_week} ч/нед не помещается "
                f"при макс. {item.max_per_day} ур./день."
            )

        class_hours[cls.name] += item.hours_per_week
        teacher_hours[item.teacher_1] += item.hours_per_week
        teacher_shifts[item.teacher_1].add(cls.shift)
        if item.is_split and item.teacher_2:
            teacher_hours[item.teacher_2] += item.hours_per_week
            teacher_shifts[item.teacher_2].add(cls.shift)

        if item.fixed_day is not None and item.fixed_slot is not None:
            fixed_key = f"{item.fixed_day}:{item.fixed_slot}"
            if item.teacher_1 in teacher_map and fixed_key in teacher_map[item.teacher_1].unavailable_slots:
                report.errors.append(
                    f"Строка {idx} ({item.class_name} {item.subject}): фиксированный слот ({fixed_key}) "
                    f"входит в недоступные слоты учителя '{item.teacher_1}'."
                )
            if (
                item.is_split
                and item.teacher_2
                and item.teacher_2 in teacher_map
                and fixed_key in teacher_map[item.teacher_2].unavailable_slots
            ):
                report.errors.append(
                    f"Строка {idx} ({item.class_name} {item.subject}): фиксированный слот ({fixed_key}) "
                    f"входит в недоступные слоты учителя '{item.teacher_2}'."
                )
            fixed_teacher_slots[(item.teacher_1, item.fixed_day, item.fixed_slot)].append(item.class_name)
            if item.is_split and item.teacher_2:
                fixed_teacher_slots[(item.teacher_2, item.fixed_day, item.fixed_slot)].append(item.class_name)
            if item.required_room_1:
                fixed_room_slots[(item.required_room_1, item.fixed_day, item.fixed_slot)] += 1
            if item.is_split and item.required_room_2:
                fixed_room_slots[(item.required_room_2, item.fixed_day, item.fixed_slot)] += 1

        req_1 = get_required_room_type(item.subject)
        req_2 = get_required_room_type(item.subject_2 or item.subject) if item.is_split else None
        room_checks = [(item.required_room_1, "1", req_1, item.subject)]
        if item.is_split:
            room_checks.append((item.required_room_2, "2", req_2 or req_1, item.subject_2 or item.subject))
        for req_room_num, grp_lbl, grp_req_type, grp_subj in room_checks:
            if not req_room_num:
                continue
            if req_room_num not in room_map:
                report.errors.append(
                    f"Строка {idx} ({item.class_name} {grp_subj}): обязательный кабинет (гр. {grp_lbl}) '{req_room_num}' не найден в справочнике."
                )
            elif is_hard_specialized_room_type(grp_req_type) and not room_map[req_room_num].supports_type(grp_req_type):
                report.errors.append(
                    f"Строка {idx} ({item.class_name} {grp_subj}): обязательный кабинет '{req_room_num}' не соответствует профилю предмета."
                )

        if item.is_split and item.required_room_1 and item.required_room_2 and item.required_room_1 == item.required_room_2:
            rm_obj = room_map.get(item.required_room_1)
            if rm_obj and rm_obj.capacity < 2:
                report.errors.append(
                    f"Строка {idx} ({item.class_name} {item.subject}): обеим подгруппам указан один и тот же кабинет '{item.required_room_1}' (вместимость {rm_obj.capacity})."
                )

        if is_hard_specialized_room_type(req_1):
            spec_demand_by_shift[(cls.shift, req_1)] += item.hours_per_week
        if item.is_split and req_2 and is_hard_specialized_room_type(req_2):
            spec_demand_by_shift[(cls.shift, req_2)] += item.hours_per_week

    # Class weekly capacity check
    for cls in classes:
        weekly_cap = 5 * cls.max_lessons_per_day
        if class_hours[cls.name] > weekly_cap:
            report.errors.append(
                f"Класс {cls.name} (лимит {cls.max_lessons_per_day} ур./день = {weekly_cap} ч/нед): "
                f"запланировано {class_hours[cls.name]} ч/нед."
            )

    # Teacher weekly capacity check
    for t in teachers:
        unavail_days = set(t.unavailable_days)
        unavail_slots = set(t.unavailable_slots)
        shifts = teacher_shifts.get(t.name)
        if shifts:
            shift_slots: set[int] = set()
            for sh in shifts:
                shift_slots.update(get_allowed_slots_for_shift(sh))
        else:
            shift_slots = set(range(1, 14))
        max_cap = 0
        for d in range(5):
            if d in unavail_days:
                continue
            blocked_in_shift = sum(1 for s in shift_slots if f"{d}:{s}" in unavail_slots)
            avail_slots_d = max(0, len(shift_slots) - blocked_in_shift)
            max_cap += min(t.max_hours_per_day, avail_slots_d)
        if t.max_hours_per_week is not None:
            max_cap = min(max_cap, t.max_hours_per_week)
        if teacher_hours[t.name] > max_cap:
            report.errors.append(
                f"Учитель {t.name}: нагрузка {teacher_hours[t.name]} ч/нед превышает лимит ({max_cap} ч)."
            )

    # Fixed slot teacher & room conflict check
    for (t_name, f_day, f_slot), cls_list in fixed_teacher_slots.items():
        if len(cls_list) > 1:
            report.errors.append(
                f"Учитель {t_name} поставлен в фиксированный слот (день {f_day}, слот {f_slot}) сразу для нескольких классов: "
                f"{', '.join(cls_list)}."
            )
    for (r_num, f_day, f_slot), cnt in fixed_room_slots.items():
        rm_obj = room_map.get(r_num)
        if rm_obj and cnt > rm_obj.capacity:
            report.errors.append(
                f"Обязательный кабинет {r_num} перегружен в фиксированном слоте (день {f_day}, слот {f_slot}): "
                f"{cnt} > вместимости {rm_obj.capacity}."
            )

    # Specialized room pool capacity check
    for (shift, rtype), demand in spec_demand_by_shift.items():
        slot_count = 5 * len(get_allowed_slots_for_shift(shift))
        cap_per_slot = sum(r.capacity for r in rooms if r.supports_type(rtype))
        label = ROOM_TYPE_LABELS_RU.get(rtype, rtype)
        if cap_per_slot == 0:
            report.errors.append(f"Нет ни одного кабинета типа «{label}», но по плану требуется {demand} ч. в {shift}-й смене.")
        elif demand > cap_per_slot * slot_count:
            report.errors.append(
                f"Нехватка кабинетов типа «{label}» в {shift}-й смене: требуется {demand} каб.-часов, "
                f"максимум доступно {cap_per_slot * slot_count}."
            )

    # Split lessons need >= 2 rooms of shared specialized type, or >= 1 room of each distinct type
    for idx, item in enumerate(curriculum, start=1):
        if item.is_split:
            req_1 = get_required_room_type(item.subject)
            req_2 = get_required_room_type(item.subject_2 or item.subject)
            if req_1 == req_2:
                if is_hard_specialized_room_type(req_1):
                    count_rooms = sum(r.capacity for r in rooms if r.supports_type(req_1))
                    if count_rooms < 2:
                        label = ROOM_TYPE_LABELS_RU.get(req_1, req_1)
                        report.errors.append(
                            f"Строка {idx} ({item.class_name} {item.subject}): деление на 2 группы требует минимум "
                            f"2 кабинета типа «{label}» (сейчас {count_rooms})."
                        )
            else:
                for rt, subj_name in ((req_1, item.subject), (req_2, item.subject_2 or item.subject)):
                    if is_hard_specialized_room_type(rt):
                        count_rooms = sum(r.capacity for r in rooms if r.supports_type(rt))
                        if count_rooms < 1:
                            label = ROOM_TYPE_LABELS_RU.get(rt, rt)
                            report.errors.append(
                                f"Строка {idx} ({item.class_name} {subj_name}): профильная подгруппа требует минимум "
                                f"1 кабинет типа «{label}» (сейчас {count_rooms})."
                            )

    return report
