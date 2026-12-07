from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from .constants import (
    DEFAULT_CANTEEN_TABLES,
    ROOM_TYPES,
    get_max_daily_lessons,
    get_shift_for_grade,
    parse_grade_from_class_name,
)


class SchoolClass(BaseModel):
    name: str
    grade: int = 0
    shift: int = 0
    max_lessons_per_day: int = 0
    student_count: int = 25

    @model_validator(mode="after")
    def _enforce_axioms(self) -> "SchoolClass":
        self.name = self.name.strip()
        self.grade = parse_grade_from_class_name(self.name)
        # Immutable shift axiom & grade caps
        self.shift = get_shift_for_grade(self.grade)
        self.max_lessons_per_day = get_max_daily_lessons(self.grade)
        return self


class Room(BaseModel):
    number: str
    floor: int = 1
    room_type: str = "general"
    secondary_types: list[str] = Field(default_factory=list)
    capacity: int = 1
    description: str = ""

    @model_validator(mode="after")
    def _normalize(self) -> "Room":
        self.number = str(self.number).strip()
        if self.room_type not in ROOM_TYPES:
            self.room_type = "general"
        self.secondary_types = [t for t in self.secondary_types if t in ROOM_TYPES and t != self.room_type]
        if self.capacity < 1:
            self.capacity = 1
        return self

    def supports_type(self, req_type: str) -> bool:
        if req_type == "general":
            return True
        return self.room_type == req_type or req_type in self.secondary_types


class Teacher(BaseModel):
    name: str
    subjects: list[str] = Field(default_factory=list)
    home_room: str | None = None
    max_hours_per_day: int = 7
    max_hours_per_week: int | None = None
    homeroom_class: str | None = None
    preferred_day_off: int | None = None
    preferred_light_days: list[int] = Field(default_factory=list)
    unavailable_days: list[int] = Field(default_factory=list)
    unavailable_slots: list[str] = Field(default_factory=list)
    preferred_shift: int | None = None  # 1, 2, or None

    @model_validator(mode="after")
    def _normalize(self) -> "Teacher":
        self.name = self.name.strip()
        if self.home_room is not None:
            self.home_room = str(self.home_room).strip() or None
        if self.homeroom_class is not None:
            self.homeroom_class = str(self.homeroom_class).strip() or None
        if self.max_hours_per_week is not None and self.max_hours_per_week < 1:
            self.max_hours_per_week = None
        self.preferred_light_days = sorted({d for d in self.preferred_light_days if 0 <= d <= 4})
        self.unavailable_days = sorted({d for d in self.unavailable_days if 0 <= d <= 4})
        norm_slots: set[tuple[int, int]] = set()
        for raw in self.unavailable_slots:
            text = str(raw).strip()
            if ":" not in text:
                continue
            d_part, s_part = text.split(":", 1)
            try:
                d_val = int(d_part.strip())
                s_val = int(s_part.strip())
            except ValueError:
                continue
            if 0 <= d_val <= 4 and 1 <= s_val <= 13:
                norm_slots.add((d_val, s_val))
        self.unavailable_slots = [f"{d}:{s}" for d, s in sorted(norm_slots)]
        if self.preferred_day_off is not None and not (0 <= self.preferred_day_off <= 4):
            self.preferred_day_off = None
        if self.preferred_shift not in (1, 2):
            self.preferred_shift = None
        return self


class PlannedAbsence(BaseModel):
    id: int | None = None
    teacher_name: str
    date_from: str
    date_to: str
    reason: str = "Отпуск"
    created_at: str = ""

    @model_validator(mode="after")
    def _validate_dates(self) -> "PlannedAbsence":
        self.teacher_name = self.teacher_name.strip()
        self.date_from = self.date_from.strip()
        self.date_to = self.date_to.strip()
        self.reason = self.reason.strip() or "Отпуск"
        self.created_at = self.created_at.strip()
        try:
            d_from = date.fromisoformat(self.date_from)
            d_to = date.fromisoformat(self.date_to)
        except ValueError as exc:
            raise ValueError(
                f"Некорректный формат даты (ожидается YYYY-MM-DD): {self.date_from}..{self.date_to}"
            ) from exc
        if self.date_from != d_from.isoformat() or self.date_to != d_to.isoformat():
            raise ValueError(
                f"Некорректный формат даты (ожидается YYYY-MM-DD): {self.date_from}..{self.date_to}"
            )
        if d_from > d_to:
            raise ValueError(f"Дата начала ({self.date_from}) больше даты окончания ({self.date_to})")
        return self


class CurriculumItem(BaseModel):
    id: int | None = None
    class_name: str
    subject: str
    hours_per_week: int
    teacher_1: str
    is_split: bool = False
    teacher_2: str | None = None
    subject_2: str | None = None
    is_paired: bool = False
    max_per_day: int = 2
    fixed_day: int | None = None
    fixed_slot: int | None = None  # global slot 1..13
    required_room_1: str | None = None
    required_room_2: str | None = None

    @model_validator(mode="after")
    def _normalize(self) -> "CurriculumItem":
        self.class_name = self.class_name.strip()
        self.subject = self.subject.strip()
        self.teacher_1 = self.teacher_1.strip()
        if self.teacher_2 is not None:
            self.teacher_2 = self.teacher_2.strip() or None
        if self.subject_2 is not None:
            self.subject_2 = self.subject_2.strip() or None
        if self.is_split and not self.subject_2:
            self.subject_2 = self.subject
        if self.required_room_1 is not None:
            self.required_room_1 = str(self.required_room_1).strip() or None
        if self.required_room_2 is not None:
            self.required_room_2 = str(self.required_room_2).strip() or None
        if self.max_per_day < 1:
            self.max_per_day = 1
        return self


class ScheduledLesson(BaseModel):
    id: int | None = None
    day: int
    global_slot: int
    class_name: str
    subject: str
    teacher_1: str
    room_1: str
    is_split: bool = False
    subject_2: str | None = None
    teacher_2: str | None = None
    room_2: str | None = None
    curriculum_id: int | None = None
    is_substituted: bool = False
    substitution_note: str | None = None


class DailyOverride(BaseModel):
    id: int | None = None
    date_str: str  # YYYY-MM-DD
    class_name: str
    day: int
    global_slot: int
    action: Literal["replace", "cancel", "move_in", "move_out"]
    subject: str | None = None
    subject_2: str | None = None
    is_split: bool = False
    new_teacher_1: str | None = None
    new_teacher_2: str | None = None
    new_room_1: str | None = None
    new_room_2: str | None = None
    original_slot: int | None = None
    cancelled_group: int | None = None  # 1 or 2 when only one subgroup is cancelled
    reason: str = ""


class ShortenedDayConfig(BaseModel):
    date_str: str  # YYYY-MM-DD
    lesson_minutes: int = 30
    max_lessons: int = 4
    break_minutes: int = 10


class CanteenAssignment(BaseModel):
    shift: int
    break_number: int  # 2, 3, or 4
    class_name: str
    grade: int
    table_number: int


class SolverSettings(BaseModel):
    sanpin_enabled: bool = False
    canteen_tables: int = DEFAULT_CANTEEN_TABLES
    solver_time_limit: int = 25


class SolveMetrics(BaseModel):
    status: str
    solve_time_sec: float
    total_lessons: int
    teacher_gaps: int
    cross_shift_days: int
    shift2_zero_lessons: int
    home_room_match_pct: float
    hard_violations: int = 0
    warnings: list[str] = Field(default_factory=list)


class SolveResult(BaseModel):
    success: bool
    lessons: list[ScheduledLesson] = Field(default_factory=list)
    canteen_assignments: list[CanteenAssignment] = Field(default_factory=list)
    metrics: SolveMetrics | None = None
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class BotUser(BaseModel):
    user_id: int
    username: str | None = None
    full_name: str | None = None
    role: Literal["admin", "teacher", "student"] = "student"
    class_name: str | None = None
    teacher_name: str | None = None
    is_admin: bool = False
    notifications_enabled: bool = True


class FeedbackItem(BaseModel):
    id: int | None = None
    created_at: str
    user_id: int
    username: str | None = None
    user_name: str = ""
    user_role: str = "student"
    category: Literal["feature", "ui", "bug", "question"] = "feature"
    priority: Literal["low", "normal", "high"] = "normal"
    screen_context: str = ""
    title: str
    details: str = ""
    status: Literal["new", "planned", "done", "rejected"] = "new"
    admin_note: str = ""
    photo_path: str = ""


class BellPresetSlot(BaseModel):
    global_slot: int
    start: str
    end: str
    shift1_lesson: int | None = None
    shift2_lesson: int | None = None
    note: str = ""


class BellPreset(BaseModel):
    id: str
    name: str
    description: str = ""
    is_builtin: bool = False
    slots: list[BellPresetSlot] = Field(default_factory=list)
    created_at: str = ""


class KtpTopic(BaseModel):
    id: int | None = None
    class_name: str
    subject: str
    order_idx: int
    topic: str
    hours: int = 1
    homework: str = ""
