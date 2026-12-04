from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

import aiosqlite

from src.domain.models import (
    BotUser,
    CanteenAssignment,
    CurriculumItem,
    DailyOverride,
    FeedbackItem,
    Room,
    ScheduledLesson,
    SchoolClass,
    ShortenedDayConfig,
    SolverSettings,
    Teacher,
)


class SchoolRepository:
    """Async SQLite repository for all school timetable data, overrides, and users."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)

    async def init_db(self) -> None:
        parent = Path(self.db_path).parent
        if str(parent) and str(parent) != ".":
            parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.db_path) as db:
            await db.executescript(
                """
                PRAGMA foreign_keys = ON;

                CREATE TABLE IF NOT EXISTS classes (
                    name TEXT PRIMARY KEY,
                    grade INTEGER NOT NULL,
                    shift INTEGER NOT NULL,
                    max_lessons_per_day INTEGER NOT NULL,
                    student_count INTEGER NOT NULL DEFAULT 25
                );

                CREATE TABLE IF NOT EXISTS rooms (
                    number TEXT PRIMARY KEY,
                    floor INTEGER NOT NULL DEFAULT 1,
                    room_type TEXT NOT NULL DEFAULT 'general',
                    secondary_types TEXT NOT NULL DEFAULT '[]',
                    capacity INTEGER NOT NULL DEFAULT 1,
                    description TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS teachers (
                    name TEXT PRIMARY KEY,
                    subjects TEXT NOT NULL DEFAULT '[]',
                    home_room TEXT,
                    max_hours_per_day INTEGER NOT NULL DEFAULT 7,
                    max_hours_per_week INTEGER,
                    homeroom_class TEXT,
                    preferred_day_off INTEGER,
                    preferred_light_days TEXT NOT NULL DEFAULT '[]',
                    unavailable_days TEXT NOT NULL DEFAULT '[]',
                    preferred_shift INTEGER
                );

                CREATE TABLE IF NOT EXISTS curriculum (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    class_name TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    hours_per_week INTEGER NOT NULL,
                    teacher_1 TEXT NOT NULL,
                    is_split INTEGER NOT NULL DEFAULT 0,
                    teacher_2 TEXT,
                    subject_2 TEXT,
                    is_paired INTEGER NOT NULL DEFAULT 0,
                    max_per_day INTEGER NOT NULL DEFAULT 2,
                    fixed_day INTEGER,
                    fixed_slot INTEGER,
                    required_room_1 TEXT,
                    required_room_2 TEXT
                );

                CREATE TABLE IF NOT EXISTS master_schedule (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    day INTEGER NOT NULL,
                    global_slot INTEGER NOT NULL,
                    class_name TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    teacher_1 TEXT NOT NULL,
                    room_1 TEXT NOT NULL,
                    is_split INTEGER NOT NULL DEFAULT 0,
                    subject_2 TEXT,
                    teacher_2 TEXT,
                    room_2 TEXT,
                    curriculum_id INTEGER
                );
                CREATE INDEX IF NOT EXISTS idx_master_day_slot ON master_schedule(day, global_slot);
                CREATE INDEX IF NOT EXISTS idx_master_class ON master_schedule(class_name, day);

                CREATE TABLE IF NOT EXISTS daily_overrides (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    date_str TEXT NOT NULL,
                    class_name TEXT NOT NULL,
                    day INTEGER NOT NULL,
                    global_slot INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    subject TEXT,
                    subject_2 TEXT,
                    is_split INTEGER NOT NULL DEFAULT 0,
                    new_teacher_1 TEXT,
                    new_teacher_2 TEXT,
                    new_room_1 TEXT,
                    new_room_2 TEXT,
                    original_slot INTEGER,
                    cancelled_group INTEGER,
                    reason TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_overrides_date ON daily_overrides(date_str);

                CREATE TABLE IF NOT EXISTS teacher_absences (
                    date_str TEXT NOT NULL,
                    teacher_name TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT 'Болезнь',
                    PRIMARY KEY (date_str, teacher_name)
                );

                CREATE TABLE IF NOT EXISTS shortened_days (
                    date_str TEXT PRIMARY KEY,
                    lesson_minutes INTEGER NOT NULL DEFAULT 30,
                    max_lessons INTEGER NOT NULL DEFAULT 4,
                    break_minutes INTEGER NOT NULL DEFAULT 10
                );

                CREATE TABLE IF NOT EXISTS canteen_schedule (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    shift INTEGER NOT NULL,
                    break_number INTEGER NOT NULL,
                    class_name TEXT NOT NULL,
                    grade INTEGER NOT NULL,
                    table_number INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS bot_users (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    full_name TEXT,
                    role TEXT NOT NULL DEFAULT 'student',
                    class_name TEXT,
                    teacher_name TEXT,
                    is_admin INTEGER NOT NULL DEFAULT 0,
                    notifications_enabled INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS feedback_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    user_id INTEGER NOT NULL,
                    username TEXT,
                    user_name TEXT NOT NULL DEFAULT '',
                    user_role TEXT NOT NULL DEFAULT 'student',
                    category TEXT NOT NULL DEFAULT 'feature',
                    priority TEXT NOT NULL DEFAULT 'normal',
                    screen_context TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'new',
                    admin_note TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_feedback_status ON feedback_items(status, id DESC);
                """
            )
            migrations = [
                ("teachers", "max_hours_per_week", "INTEGER"),
                ("teachers", "homeroom_class", "TEXT"),
                ("curriculum", "required_room_1", "TEXT"),
                ("curriculum", "required_room_2", "TEXT"),
                ("daily_overrides", "cancelled_group", "INTEGER"),
            ]
            for tbl, col, col_type in migrations:
                async with db.execute(f"PRAGMA table_info({tbl})") as cur:
                    existing_cols = {row[1] for row in await cur.fetchall()}
                if col not in existing_cols:
                    await db.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {col_type}")
            await db.commit()

    # ------------------------------------------------------------------
    # Atomic bulk import / clear
    # ------------------------------------------------------------------
    async def replace_school_data(
        self,
        classes: Iterable[SchoolClass],
        rooms: Iterable[Room],
        teachers: Iterable[Teacher],
        curriculum: Iterable[CurriculumItem],
    ) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM curriculum")
            await db.execute("DELETE FROM teachers")
            await db.execute("DELETE FROM rooms")
            await db.execute("DELETE FROM classes")
            await db.execute("DELETE FROM master_schedule")
            await db.execute("DELETE FROM canteen_schedule")

            await db.executemany(
                "INSERT INTO classes (name, grade, shift, max_lessons_per_day, student_count) VALUES (?, ?, ?, ?, ?)",
                [(c.name, c.grade, c.shift, c.max_lessons_per_day, c.student_count) for c in classes],
            )
            await db.executemany(
                "INSERT INTO rooms (number, floor, room_type, secondary_types, capacity, description) VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (
                        r.number,
                        r.floor,
                        r.room_type,
                        json.dumps(r.secondary_types, ensure_ascii=False),
                        r.capacity,
                        r.description,
                    )
                    for r in rooms
                ],
            )
            await db.executemany(
                """INSERT INTO teachers
                   (name, subjects, home_room, max_hours_per_day, max_hours_per_week, homeroom_class,
                    preferred_day_off, preferred_light_days, unavailable_days, preferred_shift)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        t.name,
                        json.dumps(t.subjects, ensure_ascii=False),
                        t.home_room,
                        t.max_hours_per_day,
                        t.max_hours_per_week,
                        t.homeroom_class,
                        t.preferred_day_off,
                        json.dumps(t.preferred_light_days),
                        json.dumps(t.unavailable_days),
                        t.preferred_shift,
                    )
                    for t in teachers
                ],
            )
            await db.executemany(
                """INSERT INTO curriculum
                   (class_name, subject, hours_per_week, teacher_1, is_split, teacher_2, subject_2,
                    is_paired, max_per_day, fixed_day, fixed_slot, required_room_1, required_room_2)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        item.class_name,
                        item.subject,
                        item.hours_per_week,
                        item.teacher_1,
                        1 if item.is_split else 0,
                        item.teacher_2,
                        item.subject_2,
                        1 if item.is_paired else 0,
                        item.max_per_day,
                        item.fixed_day,
                        item.fixed_slot,
                        item.required_room_1,
                        item.required_room_2,
                    )
                    for item in curriculum
                ],
            )
            await db.commit()

    # ------------------------------------------------------------------
    # Readers for base entities
    # ------------------------------------------------------------------
    async def get_classes(self) -> list[SchoolClass]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM classes ORDER BY grade, name") as cur:
                rows = await cur.fetchall()
        return [
            SchoolClass(
                name=r["name"],
                grade=r["grade"],
                shift=r["shift"],
                max_lessons_per_day=r["max_lessons_per_day"],
                student_count=r["student_count"],
            )
            for r in rows
        ]

    async def get_rooms(self) -> list[Room]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM rooms ORDER BY floor, number") as cur:
                rows = await cur.fetchall()
        return [
            Room(
                number=r["number"],
                floor=r["floor"],
                room_type=r["room_type"],
                secondary_types=json.loads(r["secondary_types"]),
                capacity=r["capacity"],
                description=r["description"],
            )
            for r in rows
        ]

    async def get_teachers(self) -> list[Teacher]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM teachers ORDER BY name") as cur:
                rows = await cur.fetchall()
        return [
            Teacher(
                name=r["name"],
                subjects=json.loads(r["subjects"]),
                home_room=r["home_room"],
                max_hours_per_day=r["max_hours_per_day"],
                max_hours_per_week=r["max_hours_per_week"],
                homeroom_class=r["homeroom_class"],
                preferred_day_off=r["preferred_day_off"],
                preferred_light_days=json.loads(r["preferred_light_days"]),
                unavailable_days=json.loads(r["unavailable_days"]),
                preferred_shift=r["preferred_shift"],
            )
            for r in rows
        ]

    async def get_teacher(self, name: str) -> Teacher | None:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM teachers WHERE name = ?", (name,)) as cur:
                r = await cur.fetchone()
        if not r:
            return None
        return Teacher(
            name=r["name"],
            subjects=json.loads(r["subjects"]),
            home_room=r["home_room"],
            max_hours_per_day=r["max_hours_per_day"],
            max_hours_per_week=r["max_hours_per_week"],
            homeroom_class=r["homeroom_class"],
            preferred_day_off=r["preferred_day_off"],
            preferred_light_days=json.loads(r["preferred_light_days"]),
            unavailable_days=json.loads(r["unavailable_days"]),
            preferred_shift=r["preferred_shift"],
        )

    async def update_teacher_preferences(
        self,
        teacher_name: str,
        preferred_day_off: int | None,
        preferred_light_days: list[int] | None = None,
    ) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            if preferred_light_days is not None:
                await db.execute(
                    "UPDATE teachers SET preferred_day_off = ?, preferred_light_days = ? WHERE name = ?",
                    (preferred_day_off, json.dumps(preferred_light_days), teacher_name),
                )
            else:
                await db.execute(
                    "UPDATE teachers SET preferred_day_off = ? WHERE name = ?",
                    (preferred_day_off, teacher_name),
                )
            await db.commit()

    async def get_curriculum(self) -> list[CurriculumItem]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM curriculum ORDER BY id") as cur:
                rows = await cur.fetchall()
        return [
            CurriculumItem(
                id=r["id"],
                class_name=r["class_name"],
                subject=r["subject"],
                hours_per_week=r["hours_per_week"],
                teacher_1=r["teacher_1"],
                is_split=bool(r["is_split"]),
                teacher_2=r["teacher_2"],
                subject_2=r["subject_2"],
                is_paired=bool(r["is_paired"]),
                max_per_day=r["max_per_day"],
                fixed_day=r["fixed_day"],
                fixed_slot=r["fixed_slot"],
                required_room_1=r["required_room_1"],
                required_room_2=r["required_room_2"],
            )
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Single-entity CRUD for «Учебный год» admin editor
    # ------------------------------------------------------------------
    async def upsert_class(self, cls: SchoolClass) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT OR REPLACE INTO classes (name, grade, shift, max_lessons_per_day, student_count)
                   VALUES (?, ?, ?, ?, ?)""",
                (cls.name, cls.grade, cls.shift, cls.max_lessons_per_day, cls.student_count),
            )
            await db.commit()

    async def delete_class(self, name: str) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM classes WHERE name = ?", (name,))
            await db.execute("DELETE FROM curriculum WHERE class_name = ?", (name,))
            await db.commit()

    async def upsert_room(self, room: Room) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT OR REPLACE INTO rooms (number, floor, room_type, secondary_types, capacity, description)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    room.number,
                    room.floor,
                    room.room_type,
                    json.dumps(room.secondary_types, ensure_ascii=False),
                    room.capacity,
                    room.description,
                ),
            )
            await db.commit()

    async def delete_room(self, number: str) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM rooms WHERE number = ?", (number,))
            await db.commit()

    async def upsert_teacher(self, teacher: Teacher, old_name: str | None = None) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            if old_name and old_name != teacher.name:
                await db.execute("DELETE FROM teachers WHERE name = ?", (old_name,))
                await db.execute("UPDATE curriculum SET teacher_1 = ? WHERE teacher_1 = ?", (teacher.name, old_name))
                await db.execute("UPDATE curriculum SET teacher_2 = ? WHERE teacher_2 = ?", (teacher.name, old_name))
            await db.execute(
                """INSERT OR REPLACE INTO teachers
                   (name, subjects, home_room, max_hours_per_day, max_hours_per_week, homeroom_class,
                    preferred_day_off, preferred_light_days, unavailable_days, preferred_shift)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    teacher.name,
                    json.dumps(teacher.subjects, ensure_ascii=False),
                    teacher.home_room,
                    teacher.max_hours_per_day,
                    teacher.max_hours_per_week,
                    teacher.homeroom_class,
                    teacher.preferred_day_off,
                    json.dumps(teacher.preferred_light_days),
                    json.dumps(teacher.unavailable_days),
                    teacher.preferred_shift,
                ),
            )
            await db.commit()

    async def delete_teacher(self, name: str) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM teachers WHERE name = ?", (name,))
            await db.commit()

    async def upsert_curriculum_item(self, item: CurriculumItem) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            if item.id is not None:
                await db.execute(
                    """UPDATE curriculum SET
                       class_name=?, subject=?, hours_per_week=?, teacher_1=?, is_split=?,
                       teacher_2=?, subject_2=?, is_paired=?, max_per_day=?, fixed_day=?,
                       fixed_slot=?, required_room_1=?, required_room_2=?
                       WHERE id=?""",
                    (
                        item.class_name,
                        item.subject,
                        item.hours_per_week,
                        item.teacher_1,
                        1 if item.is_split else 0,
                        item.teacher_2,
                        item.subject_2,
                        1 if item.is_paired else 0,
                        item.max_per_day,
                        item.fixed_day,
                        item.fixed_slot,
                        item.required_room_1,
                        item.required_room_2,
                        item.id,
                    ),
                )
                await db.commit()
                return item.id
            cur = await db.execute(
                """INSERT INTO curriculum
                   (class_name, subject, hours_per_week, teacher_1, is_split, teacher_2, subject_2,
                    is_paired, max_per_day, fixed_day, fixed_slot, required_room_1, required_room_2)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    item.class_name,
                    item.subject,
                    item.hours_per_week,
                    item.teacher_1,
                    1 if item.is_split else 0,
                    item.teacher_2,
                    item.subject_2,
                    1 if item.is_paired else 0,
                    item.max_per_day,
                    item.fixed_day,
                    item.fixed_slot,
                    item.required_room_1,
                    item.required_room_2,
                ),
            )
            await db.commit()
            return cur.lastrowid or 0

    async def delete_curriculum_item(self, item_id: int) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM curriculum WHERE id = ?", (item_id,))
            await db.commit()

    # ------------------------------------------------------------------
    # Master Schedule & Canteen
    # ------------------------------------------------------------------
    async def save_master_schedule(
        self,
        lessons: Iterable[ScheduledLesson],
        canteen: Iterable[CanteenAssignment],
    ) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM master_schedule")
            await db.execute("DELETE FROM canteen_schedule")
            await db.executemany(
                """INSERT INTO master_schedule
                   (day, global_slot, class_name, subject, teacher_1, room_1, is_split, subject_2, teacher_2, room_2, curriculum_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        l.day,
                        l.global_slot,
                        l.class_name,
                        l.subject,
                        l.teacher_1,
                        l.room_1,
                        1 if l.is_split else 0,
                        l.subject_2,
                        l.teacher_2,
                        l.room_2,
                        l.curriculum_id,
                    )
                    for l in lessons
                ],
            )
            await db.executemany(
                """INSERT INTO canteen_schedule (shift, break_number, class_name, grade, table_number)
                   VALUES (?, ?, ?, ?, ?)""",
                [(c.shift, c.break_number, c.class_name, c.grade, c.table_number) for c in canteen],
            )
            await db.commit()

    @staticmethod
    def _row_to_lesson(r: aiosqlite.Row) -> ScheduledLesson:
        return ScheduledLesson(
            id=r["id"],
            day=r["day"],
            global_slot=r["global_slot"],
            class_name=r["class_name"],
            subject=r["subject"],
            teacher_1=r["teacher_1"],
            room_1=r["room_1"],
            is_split=bool(r["is_split"]),
            subject_2=r["subject_2"],
            teacher_2=r["teacher_2"],
            room_2=r["room_2"],
            curriculum_id=r["curriculum_id"],
        )

    async def get_master_schedule(
        self,
        *,
        day: int | None = None,
        class_name: str | None = None,
        teacher_name: str | None = None,
        room_number: str | None = None,
    ) -> list[ScheduledLesson]:
        clauses: list[str] = []
        params: list[object] = []
        if day is not None:
            clauses.append("day = ?")
            params.append(day)
        if class_name is not None:
            clauses.append("class_name = ?")
            params.append(class_name)
        if teacher_name is not None:
            clauses.append("(teacher_1 = ? OR teacher_2 = ?)")
            params.extend([teacher_name, teacher_name])
        if room_number is not None:
            clauses.append("(room_1 = ? OR room_2 = ?)")
            params.extend([room_number, room_number])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM master_schedule {where} ORDER BY day, global_slot, class_name"
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(sql, params) as cur:
                rows = await cur.fetchall()
        return [self._row_to_lesson(r) for r in rows]

    async def get_canteen_schedule(self) -> list[CanteenAssignment]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM canteen_schedule ORDER BY shift, break_number, table_number") as cur:
                rows = await cur.fetchall()
        return [
            CanteenAssignment(
                shift=r["shift"],
                break_number=r["break_number"],
                class_name=r["class_name"],
                grade=r["grade"],
                table_number=r["table_number"],
            )
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Daily Overrides, Teacher Absences & Shortened Days
    # ------------------------------------------------------------------
    async def add_teacher_absence(self, date_str: str, teacher_name: str, reason: str = "Болезнь") -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "INSERT OR REPLACE INTO teacher_absences (date_str, teacher_name, reason) VALUES (?, ?, ?)",
                (date_str, teacher_name, reason),
            )
            await db.commit()

    async def remove_teacher_absence(self, date_str: str, teacher_name: str) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "DELETE FROM teacher_absences WHERE date_str = ? AND teacher_name = ?",
                (date_str, teacher_name),
            )
            await db.commit()

    async def get_absent_teachers(self, date_str: str) -> list[str]:
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT teacher_name FROM teacher_absences WHERE date_str = ? ORDER BY teacher_name",
                (date_str,),
            ) as cur:
                rows = await cur.fetchall()
        return [r[0] for r in rows]

    async def save_daily_override(self, ov: DailyOverride) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            # Remove previous override on the same target slot for clean replacement
            await db.execute(
                "DELETE FROM daily_overrides WHERE date_str = ? AND class_name = ? AND global_slot = ?",
                (ov.date_str, ov.class_name, ov.global_slot),
            )
            cur = await db.execute(
                """INSERT INTO daily_overrides
                   (date_str, class_name, day, global_slot, action, subject, subject_2, is_split,
                    new_teacher_1, new_teacher_2, new_room_1, new_room_2, original_slot, cancelled_group, reason)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    ov.date_str,
                    ov.class_name,
                    ov.day,
                    ov.global_slot,
                    ov.action,
                    ov.subject,
                    ov.subject_2,
                    1 if ov.is_split else 0,
                    ov.new_teacher_1,
                    ov.new_teacher_2,
                    ov.new_room_1,
                    ov.new_room_2,
                    ov.original_slot,
                    ov.cancelled_group,
                    ov.reason,
                ),
            )
            await db.commit()
            return cur.lastrowid or 0

    async def save_daily_overrides_batch(self, overrides: Iterable[DailyOverride]) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            for ov in overrides:
                await db.execute(
                    "DELETE FROM daily_overrides WHERE date_str = ? AND class_name = ? AND global_slot = ?",
                    (ov.date_str, ov.class_name, ov.global_slot),
                )
                await db.execute(
                    """INSERT INTO daily_overrides
                       (date_str, class_name, day, global_slot, action, subject, subject_2, is_split,
                        new_teacher_1, new_teacher_2, new_room_1, new_room_2, original_slot, cancelled_group, reason)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        ov.date_str,
                        ov.class_name,
                        ov.day,
                        ov.global_slot,
                        ov.action,
                        ov.subject,
                        ov.subject_2,
                        1 if ov.is_split else 0,
                        ov.new_teacher_1,
                        ov.new_teacher_2,
                        ov.new_room_1,
                        ov.new_room_2,
                        ov.original_slot,
                        ov.cancelled_group,
                        ov.reason,
                    ),
                )
            await db.commit()

    async def get_daily_overrides(self, date_str: str, class_name: str | None = None) -> list[DailyOverride]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if class_name:
                sql = "SELECT * FROM daily_overrides WHERE date_str = ? AND class_name = ? ORDER BY global_slot"
                params = (date_str, class_name)
            else:
                sql = "SELECT * FROM daily_overrides WHERE date_str = ? ORDER BY class_name, global_slot"
                params = (date_str,)
            async with db.execute(sql, params) as cur:
                rows = await cur.fetchall()
        return [
            DailyOverride(
                id=r["id"],
                date_str=r["date_str"],
                class_name=r["class_name"],
                day=r["day"],
                global_slot=r["global_slot"],
                action=r["action"],
                subject=r["subject"],
                subject_2=r["subject_2"],
                is_split=bool(r["is_split"]),
                new_teacher_1=r["new_teacher_1"],
                new_teacher_2=r["new_teacher_2"],
                new_room_1=r["new_room_1"],
                new_room_2=r["new_room_2"],
                original_slot=r["original_slot"],
                cancelled_group=r["cancelled_group"],
                reason=r["reason"],
            )
            for r in rows
        ]

    async def clear_daily_overrides(self, date_str: str) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM daily_overrides WHERE date_str = ?", (date_str,))
            await db.execute("DELETE FROM teacher_absences WHERE date_str = ?", (date_str,))
            await db.commit()

    async def set_shortened_day(self, cfg: ShortenedDayConfig) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT OR REPLACE INTO shortened_days (date_str, lesson_minutes, max_lessons, break_minutes)
                   VALUES (?, ?, ?, ?)""",
                (cfg.date_str, cfg.lesson_minutes, cfg.max_lessons, cfg.break_minutes),
            )
            await db.commit()

    async def get_shortened_day(self, date_str: str) -> ShortenedDayConfig | None:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM shortened_days WHERE date_str = ?", (date_str,)) as cur:
                r = await cur.fetchone()
        if not r:
            return None
        return ShortenedDayConfig(
            date_str=r["date_str"],
            lesson_minutes=r["lesson_minutes"],
            max_lessons=r["max_lessons"],
            break_minutes=r["break_minutes"],
        )

    async def clear_shortened_day(self, date_str: str) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM shortened_days WHERE date_str = ?", (date_str,))
            await db.commit()

    # ------------------------------------------------------------------
    # Bot Users & Settings
    # ------------------------------------------------------------------
    async def upsert_user(self, user: BotUser) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT OR REPLACE INTO bot_users
                   (user_id, username, full_name, role, class_name, teacher_name, is_admin, notifications_enabled)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    user.user_id,
                    user.username,
                    user.full_name,
                    user.role,
                    user.class_name,
                    user.teacher_name,
                    1 if user.is_admin else 0,
                    1 if user.notifications_enabled else 0,
                ),
            )
            await db.commit()

    async def get_user(self, user_id: int) -> BotUser | None:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM bot_users WHERE user_id = ?", (user_id,)) as cur:
                r = await cur.fetchone()
        if not r:
            return None
        return BotUser(
            user_id=r["user_id"],
            username=r["username"],
            full_name=r["full_name"],
            role=r["role"],
            class_name=r["class_name"],
            teacher_name=r["teacher_name"],
            is_admin=bool(r["is_admin"]),
            notifications_enabled=bool(r["notifications_enabled"]),
        )

    async def get_all_users(self) -> list[BotUser]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM bot_users") as cur:
                rows = await cur.fetchall()
        return [
            BotUser(
                user_id=r["user_id"],
                username=r["username"],
                full_name=r["full_name"],
                role=r["role"],
                class_name=r["class_name"],
                teacher_name=r["teacher_name"],
                is_admin=bool(r["is_admin"]),
                notifications_enabled=bool(r["notifications_enabled"]),
            )
            for r in rows
        ]

    async def get_settings(self) -> SolverSettings:
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute("SELECT value FROM settings WHERE key = 'solver_settings'") as cur:
                r = await cur.fetchone()
        if not r:
            return SolverSettings()
        return SolverSettings.model_validate_json(r[0])

    async def save_settings(self, settings: SolverSettings) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES ('solver_settings', ?)",
                (settings.model_dump_json(),),
            )
            await db.commit()

    # ------------------------------------------------------------------
    # Feedback & Feature Requests Inbox
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_feedback(r: aiosqlite.Row) -> FeedbackItem:
        return FeedbackItem(
            id=r["id"],
            created_at=r["created_at"],
            user_id=r["user_id"],
            username=r["username"],
            user_name=r["user_name"],
            user_role=r["user_role"],
            category=r["category"],
            priority=r["priority"],
            screen_context=r["screen_context"],
            title=r["title"],
            details=r["details"],
            status=r["status"],
            admin_note=r["admin_note"],
        )

    async def _sync_feedback_jsonl(self) -> None:
        items = await self.list_feedback(limit=1000)
        inbox_path = Path(self.db_path).parent / "feedback_inbox.jsonl"
        try:
            inbox_path.parent.mkdir(parents=True, exist_ok=True)
            lines = [item.model_dump_json() for item in items]
            inbox_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        except OSError:
            pass

    async def add_feedback(self, item: FeedbackItem) -> FeedbackItem:
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                """INSERT INTO feedback_items
                   (created_at, user_id, username, user_name, user_role, category, priority, screen_context, title, details, status, admin_note)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    item.created_at,
                    item.user_id,
                    item.username,
                    item.user_name,
                    item.user_role,
                    item.category,
                    item.priority,
                    item.screen_context,
                    item.title,
                    item.details,
                    item.status,
                    item.admin_note,
                ),
            )
            item_id = cur.lastrowid
            await db.commit()
        saved = item.model_copy(update={"id": item_id})
        await self._sync_feedback_jsonl()
        return saved

    async def list_feedback(
        self,
        *,
        user_id: int | None = None,
        status: str | None = None,
        limit: int = 200,
    ) -> list[FeedbackItem]:
        clauses: list[str] = []
        params: list[object] = []
        if user_id is not None:
            clauses.append("user_id = ?")
            params.append(user_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"SELECT * FROM feedback_items {where} ORDER BY id DESC LIMIT ?"
        params.append(limit)
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(sql, tuple(params)) as cur:
                rows = await cur.fetchall()
        return [self._row_to_feedback(r) for r in rows]

    async def update_feedback_status(
        self,
        item_id: int,
        status: str,
        admin_note: str | None = None,
    ) -> FeedbackItem | None:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if admin_note is not None:
                await db.execute(
                    "UPDATE feedback_items SET status = ?, admin_note = ? WHERE id = ?",
                    (status, admin_note, item_id),
                )
            else:
                await db.execute(
                    "UPDATE feedback_items SET status = ? WHERE id = ?",
                    (status, item_id),
                )
            await db.commit()
            async with db.execute("SELECT * FROM feedback_items WHERE id = ?", (item_id,)) as cur:
                r = await cur.fetchone()
        await self._sync_feedback_jsonl()
        return self._row_to_feedback(r) if r else None


def format_feedback_markdown(items: list[FeedbackItem]) -> str:
    """Format stored feedback/feature items into clean Markdown for export or agent review."""
    cat_labels = {"feature": "Новая фича", "ui": "UI / UX", "bug": "Баг", "question": "Вопрос"}
    prio_labels = {"high": "Срочно", "normal": "Важно", "low": "Потом"}
    st_labels = {"new": "Новая", "planned": "В работе", "done": "Сделано", "rejected": "Отклонено"}
    lines = ["# Заметки и идеи из School-tg-bot", ""]
    if not items:
        lines.append("_Пока нет ни одной заметки._")
        return "\n".join(lines)
    for it in items:
        who = it.user_name or (f"@{it.username}" if it.username else f"id:{it.user_id}")
        if it.username and it.user_name:
            who = f"{it.user_name} (@{it.username})"
        lines.append(
            f"## #{it.id or 0} [{st_labels.get(it.status, it.status)}] "
            f"({cat_labels.get(it.category, it.category)} · {prio_labels.get(it.priority, it.priority)}) — {it.title}"
        )
        lines.append(f"- **Экран:** {it.screen_context or 'не указан'}")
        lines.append(f"- **Автор:** {who} ({it.user_role}) · **Дата:** {it.created_at}")
        if it.details:
            lines.append(f"- **Подробности:** {it.details}")
        if it.admin_note:
            lines.append(f"- **Заметка админа:** {it.admin_note}")
        lines.append("")
    return "\n".join(lines)
