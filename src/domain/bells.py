from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BellSlot:
    global_slot: int
    start: str
    end: str
    shift1_lesson: int | None
    shift2_lesson: int | None
    note: str = ""

    @property
    def time_range(self) -> str:
        return f"{self.start}–{self.end}"


# Exact 2026-2027 bell schedule from the school bell photo.
# Global grid 1..13 aligns 1st shift (1..8) and 2nd shift (7..13).
# Slot 7 (13:00-13:40) is 7th lesson for 1st shift and 0th lesson for 2nd shift.
# Slot 8 (14:00-14:40) is 8th lesson for 1st shift and 1st lesson for 2nd shift.
_TUE_FRI_BELLS: tuple[BellSlot, ...] = (
    BellSlot(1, "08:00", "08:40", 1, None),
    BellSlot(2, "08:45", "09:25", 2, None),
    BellSlot(3, "09:40", "10:20", 3, None),
    BellSlot(4, "10:35", "11:15", 4, None),
    BellSlot(5, "11:25", "12:05", 5, None),
    BellSlot(6, "12:15", "12:55", 6, None),
    BellSlot(7, "13:00", "13:40", 7, 0),
    BellSlot(8, "14:00", "14:40", 8, 1),
    BellSlot(9, "14:55", "15:35", None, 2),
    BellSlot(10, "15:50", "16:30", None, 3),
    BellSlot(11, "16:40", "17:20", None, 4),
    BellSlot(12, "17:30", "18:10", None, 5),
    BellSlot(13, "18:15", "18:55", None, 6),
)

# Monday includes "ВД Разговоры о важном":
# - 1st shift: slot 1 (08:00-08:40) before regular 2nd lesson (08:45-09:25)
# - 2nd shift: slot 8 (14:00-14:40) as 1st lesson slot, then 14:55-15:35 is 2nd shift lesson #1
_MONDAY_BELLS: tuple[BellSlot, ...] = (
    BellSlot(1, "08:00", "08:40", 1, None, note="ВД Разговоры о важном (1 смена)"),
    BellSlot(2, "08:45", "09:25", 2, None),
    BellSlot(3, "09:40", "10:20", 3, None),
    BellSlot(4, "10:35", "11:15", 4, None),
    BellSlot(5, "11:25", "12:05", 5, None),
    BellSlot(6, "12:15", "12:55", 6, None),
    BellSlot(7, "13:00", "13:40", 7, 0),
    BellSlot(8, "14:00", "14:40", 8, 1, note="ВД Разговоры о важном (2 смена)"),
    BellSlot(9, "14:55", "15:35", None, 2),
    BellSlot(10, "15:50", "16:30", None, 3),
    BellSlot(11, "16:40", "17:20", None, 4),
    BellSlot(12, "17:30", "18:10", None, 5),
    BellSlot(13, "18:15", "18:55", None, 6),
)

BELL_SCHEDULES: dict[int, tuple[BellSlot, ...]] = {
    0: _MONDAY_BELLS,
    1: _TUE_FRI_BELLS,
    2: _TUE_FRI_BELLS,
    3: _TUE_FRI_BELLS,
    4: _TUE_FRI_BELLS,
}

SATURDAY_BELLS: tuple[tuple[int, str, str], ...] = (
    (1, "08:00", "08:35"),
    (2, "08:40", "09:15"),
    (3, "09:20", "09:55"),
    (4, "10:00", "10:35"),
    (5, "10:40", "11:15"),
    (6, "11:20", "11:55"),
    (7, "12:00", "12:35"),
    (8, "12:40", "13:15"),
    (9, "13:20", "13:55"),
)


def _minutes_to_hhmm(total_minutes: int) -> str:
    hours, mins = divmod(total_minutes, 60)
    return f"{hours:02d}:{mins:02d}"


def build_shortened_bells(
    lesson_minutes: int = 30,
    break_minutes: int = 10,
    max_lessons: int = 4,
) -> tuple[BellSlot, ...]:
    """
    Build shortened bell schedule for both shifts.
    1st shift starts at 08:00 (global slots 1..max_lessons).
    2nd shift starts after 1st shift ends + 20-min gap (or at 13:00 if earlier),
    placed at global slots 8..(8 + max_lessons - 1) so shift-local numbering stays intuitive.
    """
    slots: list[BellSlot] = []
    # 1st shift: slots 1..max_lessons starting at 08:00
    cur = 8 * 60
    for i in range(1, max_lessons + 1):
        start = _minutes_to_hhmm(cur)
        end = _minutes_to_hhmm(cur + lesson_minutes)
        slots.append(
            BellSlot(
                global_slot=i,
                start=start,
                end=end,
                shift1_lesson=i,
                shift2_lesson=None,
                note=f"Сокр. {lesson_minutes} мин",
            )
        )
        cur += lesson_minutes + break_minutes

    shift1_finish = cur - break_minutes
    # 2nd shift starts at max(11:30, shift1_finish + 20 min)
    shift2_start = max(11 * 60 + 30, shift1_finish + 20)
    cur2 = shift2_start
    # If global slot 7 was used as 0-th lesson in master, keep slot 7 for 0-th if needed,
    # otherwise map shortened 2nd shift lessons onto global slots 8..8+max_lessons-1
    for j in range(1, max_lessons + 1):
        g_slot = 7 + j
        start = _minutes_to_hhmm(cur2)
        end = _minutes_to_hhmm(cur2 + lesson_minutes)
        slots.append(
            BellSlot(
                global_slot=g_slot,
                start=start,
                end=end,
                shift1_lesson=None,
                shift2_lesson=j,
                note=f"Сокр. {lesson_minutes} мин",
            )
        )
        cur2 += lesson_minutes + break_minutes

    return tuple(slots)


def get_day_bells(
    day: int,
    lesson_minutes: int | None = None,
    break_minutes: int = 10,
    max_lessons: int | None = None,
) -> dict[int, BellSlot]:
    """Return mapping global_slot -> BellSlot for regular or shortened day."""
    if lesson_minutes is not None and max_lessons is not None:
        return {slot.global_slot: slot for slot in build_shortened_bells(lesson_minutes, break_minutes, max_lessons)}
    base = BELL_SCHEDULES.get(day, _TUE_FRI_BELLS)
    return {slot.global_slot: slot for slot in base}


def global_to_shift_lesson(global_slot: int, shift: int) -> int:
    """Convert global slot (1..13) to shift-local lesson number (1..8 for S1, 0..6 for S2)."""
    if shift == 1:
        if 1 <= global_slot <= 8:
            return global_slot
        raise ValueError(f"Слот {global_slot} вне 1-й смены (1..8)")
    if shift == 2:
        if 7 <= global_slot <= 13:
            return global_slot - 7
        raise ValueError(f"Слот {global_slot} вне 2-й смены (7..13)")
    raise ValueError(f"Неверная смена: {shift}")


def shift_lesson_to_global(lesson_num: int, shift: int) -> int:
    """Convert shift-local lesson number to global slot (1..13)."""
    if shift == 1:
        if 1 <= lesson_num <= 8:
            return lesson_num
        raise ValueError(f"Урок {lesson_num} вне 1-й смены (1..8)")
    if shift == 2:
        if 0 <= lesson_num <= 6:
            return lesson_num + 7
        raise ValueError(f"Урок {lesson_num} вне 2-й смены (0..6)")
    raise ValueError(f"Неверная смена: {shift}")


def format_slot_label(global_slot: int, shift: int, day: int = 1, bells_map: dict[int, BellSlot] | None = None) -> str:
    """Format e.g. '2 ур. (08:45–09:25)'."""
    local_num = global_to_shift_lesson(global_slot, shift)
    bmap = bells_map or get_day_bells(day)
    slot_info = bmap.get(global_slot)
    if slot_info:
        return f"{local_num} ур. ({slot_info.time_range})"
    return f"{local_num} ур. (слот {global_slot})"
