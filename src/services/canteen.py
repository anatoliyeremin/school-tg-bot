from __future__ import annotations

import re

from src.domain.constants import DEFAULT_CANTEEN_TABLES
from src.domain.models import CanteenAssignment, SchoolClass


def _class_sort_key(cls: SchoolClass) -> tuple[int, str]:
    match = re.match(r"^\s*\d+\s*(.*)$", cls.name)
    suffix = match.group(1).strip() if match else cls.name
    return (cls.grade, suffix)


def build_canteen_schedule(
    classes: list[SchoolClass],
    tables_count: int = DEFAULT_CANTEEN_TABLES,
) -> tuple[list[CanteenAssignment], list[str]]:
    """
    Pack classes into canteen breaks per shift, strictly ordered from younger grades
    to older grades:
      - Shift 1 (5, 9, 10, 11): breaks 2, 3, 4
      - Shift 2 (6, 7, 8): breaks 1, 2, 3
    Each break fits at most `tables_count` classes (default 8 tables).
    """
    assignments: list[CanteenAssignment] = []
    warnings: list[str] = []

    if tables_count < 1:
        tables_count = DEFAULT_CANTEEN_TABLES

    for shift in (1, 2):
        breaks = (2, 3, 4) if shift == 1 else (1, 2, 3)
        shift_classes = sorted([c for c in classes if c.shift == shift], key=_class_sort_key)
        capacity = len(breaks) * tables_count
        if len(shift_classes) > capacity:
            warnings.append(
                f"В {shift}-й смене {len(shift_classes)} классов, а за 3 перемены при {tables_count} столах "
                f"умещается {capacity}. Лишние классы распределены вторым потоком на {breaks[-1]}-й перемене."
            )

        for idx, cls in enumerate(shift_classes):
            slot_idx = idx // tables_count
            if slot_idx < len(breaks):
                brk = breaks[slot_idx]
                table_num = (idx % tables_count) + 1
            else:
                brk = breaks[-1]
                table_num = (idx % tables_count) + 1
            assignments.append(
                CanteenAssignment(
                    shift=shift,
                    break_number=brk,
                    class_name=cls.name,
                    grade=cls.grade,
                    table_number=table_num,
                )
            )

    return assignments, warnings
