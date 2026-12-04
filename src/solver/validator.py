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

    # Warn on unknown home rooms
    for t in teachers:
        if t.home_room and t.home_room not in room_map:
            report.warnings.append(f"У учителя {t.name} указан закрепленный кабинет '{t.home_room}', которого нет в фонде кабинетов.")

    class_hours: dict[str, int] = defaultdict(int)
    teacher_hours: dict[str, int] = defaultdict(int)
    spec_demand_by_shift: dict[tuple[int, str], int] = defaultdict(int)
    fixed_teacher_slots: dict[tuple[str, int, int], list[str]] = defaultdict(list)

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
        if item.is_split and item.teacher_2:
            teacher_hours[item.teacher_2] += item.hours_per_week

        if item.fixed_day is not None and item.fixed_slot is not None:
            fixed_teacher_slots[(item.teacher_1, item.fixed_day, item.fixed_slot)].append(item.class_name)
            if item.is_split and item.teacher_2:
                fixed_teacher_slots[(item.teacher_2, item.fixed_day, item.fixed_slot)].append(item.class_name)

        req_type = get_required_room_type(item.subject)
        if is_hard_specialized_room_type(req_type):
            demand_mult = 2 if item.is_split else 1
            spec_demand_by_shift[(cls.shift, req_type)] += item.hours_per_week * demand_mult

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
        active_days = 5 - len(t.unavailable_days)
        max_cap = active_days * min(t.max_hours_per_day, 13)
        if teacher_hours[t.name] > max_cap:
            report.errors.append(
                f"Учитель {t.name}: нагрузка {teacher_hours[t.name]} ч/нед превышает доступную ({max_cap} ч)."
            )

    # Fixed slot teacher conflict check
    for (t_name, f_day, f_slot), cls_list in fixed_teacher_slots.items():
        if len(cls_list) > 1:
            report.errors.append(
                f"Учитель {t_name} поставлен в фиксированный слот (день {f_day}, слот {f_slot}) сразу для нескольких классов: "
                f"{', '.join(cls_list)}."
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

    # Split lessons need at least 2 total room slots of required type (or general)
    for idx, item in enumerate(curriculum, start=1):
        if item.is_split:
            req_type = get_required_room_type(item.subject)
            if is_hard_specialized_room_type(req_type):
                count_rooms = sum(r.capacity for r in rooms if r.supports_type(req_type))
                if count_rooms < 2:
                    label = ROOM_TYPE_LABELS_RU.get(req_type, req_type)
                    report.errors.append(
                        f"Строка {idx} ({item.class_name} {item.subject}): деление на 2 группы требует минимум "
                        f"2 кабинета типа «{label}» (сейчас {count_rooms})."
                    )

    return report
