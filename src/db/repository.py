from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
import json
import logging
from pathlib import Path
from typing import AsyncIterator, Iterable
from uuid import uuid4

import aiosqlite

from src.domain.bells import (
    BellSlot,
    get_builtin_bell_presets,
    get_day_bells,
    preset_slots_to_bells_map,
)
from src.domain.models import (
    BellPreset,
    BellPresetSlot,
    BotUser,
    CanteenAssignment,
    CurriculumItem,
    DailyOverride,
    FeedbackItem,
    KtpTopic,
    PlannedAbsence,
    Room,
    ScheduledLesson,
    SchoolClass,
    ShortenedDayConfig,
    SolverSettings,
    Teacher,
)

logger = logging.getLogger(__name__)


class SchoolRepository:
    """Async SQLite repository for all school timetable data, overrides, and users."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._db: aiosqlite.Connection | None = None
        self._db_loop: asyncio.AbstractEventLoop | None = None
        self._db_lock = asyncio.Lock()

    @staticmethod
    def _stop_connection_sync(db: aiosqlite.Connection) -> None:
        """Stop an aiosqlite worker thread without touching a potentially closed event loop."""
        log = logger
        if log is None and logging is not None:
            log = logging.getLogger(__name__)
        tx = getattr(db, "_tx", None)
        sentinel = getattr(getattr(aiosqlite, "core", None), "_STOP_RUNNING_SENTINEL", None)
        if tx is not None and sentinel is not None:
            db._running = False

            def _close_and_stop() -> object:
                if getattr(db, "_connection", None) is not None:
                    try:
                        db._connection.close()
                    except Exception as exc:
                        if log is not None:
                            log.debug("Failed to close SQLite connection during sync stop: %s", exc)
                    db._connection = None
                return sentinel

            try:
                tx.put_nowait((None, _close_and_stop))
                return
            except Exception as exc:
                if log is not None:
                    log.debug("Failed to enqueue SQLite stop callback: %s", exc)
        try:
            db.stop()
        except Exception as exc:
            if log is not None:
                log.debug("Failed to stop aiosqlite connection thread: %s", exc)

    def __del__(self) -> None:
        db = getattr(self, "_db", None)
        if db is None:
            return
        self._db = None
        self._db_loop = None
        self._stop_connection_sync(db)

    async def _close_locked(self) -> None:
        db = self._db
        self._db = None
        self._db_loop = None
        if db is None:
            return
        try:
            await db.close()
        except Exception as exc:
            logger.debug("Failed to close SQLite connection cleanly: %s", exc)
        finally:
            if getattr(db, "_running", False) or getattr(db, "_connection", None) is not None:
                self._stop_connection_sync(db)

    async def close(self) -> None:
        """Close the persistent SQLite connection if open."""
        async with self._db_lock:
            await self._close_locked()

    @asynccontextmanager
    async def _conn(self) -> AsyncIterator[aiosqlite.Connection]:
        """Yield the single lazy persistent SQLite connection serialized by _db_lock."""
        async with self._db_lock:
            loop = asyncio.get_running_loop()
            if self._db is not None and (
                self._db_loop is not loop
                or not getattr(self._db, "_running", False)
                or getattr(self._db, "_connection", None) is None
            ):
                await self._close_locked()

            if self._db is None:
                if self.db_path != ":memory:":
                    parent = Path(self.db_path).parent
                    if str(parent) and str(parent) != ".":
                        parent.mkdir(parents=True, exist_ok=True)
                conn = aiosqlite.connect(self.db_path)
                # Ensure worker thread never blocks interpreter/pytest shutdown if close() wasn't awaited.
                if hasattr(conn, "_thread") and conn._thread is not None:
                    conn._thread.daemon = True
                if hasattr(conn, "daemon"):
                    conn.daemon = True
                try:
                    await conn
                    conn.row_factory = aiosqlite.Row
                    await conn.executescript(
                        """
                        PRAGMA busy_timeout = 5000;
                        PRAGMA foreign_keys = ON;
                        PRAGMA journal_mode = WAL;
                        PRAGMA synchronous = NORMAL;
                        PRAGMA temp_store = MEMORY;
                        PRAGMA cache_size = -8000;
                        """
                    )
                except BaseException:
                    try:
                        await conn.close()
                    except Exception as exc:
                        logger.debug("Failed to close SQLite connection after init error: %s", exc)
                    finally:
                        if getattr(conn, "_running", False) or getattr(conn, "_connection", None) is not None:
                            self._stop_connection_sync(conn)
                    raise
                self._db = conn
                self._db_loop = loop

            db = self._db
            try:
                yield db
            except BaseException:
                if self._db is db:
                    try:
                        await db.rollback()
                    except Exception:
                        await self._close_locked()
                raise

    async def init_db(self) -> None:
        async with self._conn() as db:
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
                    unavailable_slots TEXT NOT NULL DEFAULT '[]',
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
                CREATE INDEX IF NOT EXISTS idx_curriculum_class ON curriculum(class_name);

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
                CREATE INDEX IF NOT EXISTS idx_master_teacher1 ON master_schedule(teacher_1, day);
                CREATE INDEX IF NOT EXISTS idx_master_teacher2 ON master_schedule(teacher_2, day);
                CREATE INDEX IF NOT EXISTS idx_master_room1 ON master_schedule(room_1, day);
                CREATE INDEX IF NOT EXISTS idx_master_room2 ON master_schedule(room_2, day);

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

                CREATE TABLE IF NOT EXISTS teacher_planned_absences (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    teacher_name TEXT NOT NULL,
                    date_from TEXT NOT NULL,
                    date_to TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT 'Отпуск',
                    created_at TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_planned_absences_dates
                    ON teacher_planned_absences(date_from, date_to);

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
                    admin_note TEXT NOT NULL DEFAULT '',
                    photo_path TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_feedback_status ON feedback_items(status, id DESC);

                CREATE TABLE IF NOT EXISTS bell_presets (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    is_builtin INTEGER DEFAULT 0,
                    slots_json TEXT NOT NULL,
                    created_at TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS daily_bell_presets (
                    date_str TEXT PRIMARY KEY,
                    preset_id TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ktp_topics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    class_name TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    order_idx INTEGER NOT NULL,
                    topic TEXT NOT NULL,
                    hours INTEGER DEFAULT 1,
                    homework TEXT DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_ktp_class_subj ON ktp_topics(class_name, subject, order_idx);
                """
            )
            migrations = [
                ("teachers", "max_hours_per_week", "INTEGER"),
                ("teachers", "homeroom_class", "TEXT"),
                ("teachers", "unavailable_slots", "TEXT NOT NULL DEFAULT '[]'"),
                ("curriculum", "required_room_1", "TEXT"),
                ("curriculum", "required_room_2", "TEXT"),
                ("daily_overrides", "cancelled_group", "INTEGER"),
                ("feedback_items", "photo_path", "TEXT NOT NULL DEFAULT ''"),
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
        async with self._conn() as db:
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
                    preferred_day_off, preferred_light_days, unavailable_days, unavailable_slots, preferred_shift)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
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
                        json.dumps(t.unavailable_slots),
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
        async with self._conn() as db:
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
        async with self._conn() as db:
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
        async with self._conn() as db:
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
                unavailable_slots=json.loads(r["unavailable_slots"] or "[]"),
                preferred_shift=r["preferred_shift"],
            )
            for r in rows
        ]

    async def get_teacher(self, name: str) -> Teacher | None:
        async with self._conn() as db:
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
            unavailable_slots=json.loads(r["unavailable_slots"] or "[]"),
            preferred_shift=r["preferred_shift"],
        )

    async def update_teacher_preferences(
        self,
        teacher_name: str,
        preferred_day_off: int | None,
        preferred_light_days: list[int] | None = None,
    ) -> None:
        async with self._conn() as db:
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
        async with self._conn() as db:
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
        async with self._conn() as db:
            await db.execute(
                """INSERT OR REPLACE INTO classes (name, grade, shift, max_lessons_per_day, student_count)
                   VALUES (?, ?, ?, ?, ?)""",
                (cls.name, cls.grade, cls.shift, cls.max_lessons_per_day, cls.student_count),
            )
            await db.commit()

    async def delete_class(self, name: str) -> None:
        async with self._conn() as db:
            await db.execute("DELETE FROM classes WHERE name = ?", (name,))
            await db.execute("DELETE FROM curriculum WHERE class_name = ?", (name,))
            await db.commit()

    async def upsert_room(self, room: Room) -> None:
        async with self._conn() as db:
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
        async with self._conn() as db:
            await db.execute("DELETE FROM rooms WHERE number = ?", (number,))
            await db.commit()

    async def upsert_teacher(self, teacher: Teacher, old_name: str | None = None) -> None:
        async with self._conn() as db:
            if old_name and old_name != teacher.name:
                await db.execute("DELETE FROM teachers WHERE name = ?", (old_name,))
                await db.execute("UPDATE curriculum SET teacher_1 = ? WHERE teacher_1 = ?", (teacher.name, old_name))
                await db.execute("UPDATE curriculum SET teacher_2 = ? WHERE teacher_2 = ?", (teacher.name, old_name))
            await db.execute(
                """INSERT OR REPLACE INTO teachers
                   (name, subjects, home_room, max_hours_per_day, max_hours_per_week, homeroom_class,
                    preferred_day_off, preferred_light_days, unavailable_days, unavailable_slots, preferred_shift)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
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
                    json.dumps(teacher.unavailable_slots),
                    teacher.preferred_shift,
                ),
            )
            await db.commit()

    async def delete_teacher(self, name: str) -> None:
        async with self._conn() as db:
            await db.execute("DELETE FROM teachers WHERE name = ?", (name,))
            await db.commit()

    async def upsert_curriculum_item(self, item: CurriculumItem) -> int:
        async with self._conn() as db:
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
        async with self._conn() as db:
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
        async with self._conn() as db:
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
        async with self._conn() as db:
            async with db.execute(sql, params) as cur:
                rows = await cur.fetchall()
        return [self._row_to_lesson(r) for r in rows]

    async def count_master_lessons(self) -> int:
        async with self._conn() as db:
            async with db.execute("SELECT COUNT(*) FROM master_schedule") as cur:
                row = await cur.fetchone()
        return int(row[0]) if row is not None else 0

    async def update_master_lesson_room(
        self,
        day: int,
        global_slot: int,
        class_name: str,
        *,
        room_1: str | None = None,
        room_2: str | None = None,
    ) -> bool:
        sets: list[str] = []
        params: list[object] = []
        if room_1 is not None:
            sets.append("room_1 = ?")
            params.append(room_1)
        if room_2 is not None:
            sets.append("room_2 = ?")
            params.append(room_2)
        if not sets:
            return False
        params.extend([day, global_slot, class_name])
        sql = f"UPDATE master_schedule SET {', '.join(sets)} WHERE day = ? AND global_slot = ? AND class_name = ?"
        async with self._conn() as db:
            cur = await db.execute(sql, params)
            await db.commit()
            return (cur.rowcount or 0) > 0

    async def update_master_lesson_teacher(
        self,
        class_name: str,
        day: int,
        global_slot: int,
        *,
        new_teacher_1: str | None = None,
        new_teacher_2: str | None = None,
    ) -> bool:
        sets: list[str] = []
        params: list[object] = []
        if new_teacher_1 is not None:
            sets.append("teacher_1 = ?")
            params.append(new_teacher_1)
        if new_teacher_2 is not None:
            sets.append("teacher_2 = ?")
            params.append(new_teacher_2)
        if not sets:
            return False
        params.extend([day, global_slot, class_name])
        sql = f"UPDATE master_schedule SET {', '.join(sets)} WHERE day = ? AND global_slot = ? AND class_name = ?"
        async with self._conn() as db:
            cur = await db.execute(sql, params)
            await db.commit()
            return (cur.rowcount or 0) > 0

    async def swap_master_lessons(
        self,
        class_name: str,
        day_a: int,
        slot_a: int,
        day_b: int,
        slot_b: int,
        *,
        new_room_a1: str | None = None,
        new_room_a2: str | None = None,
        new_room_b1: str | None = None,
        new_room_b2: str | None = None,
    ) -> bool:
        async with self._conn() as db:
            async with db.execute(
                "SELECT id, room_1, room_2 FROM master_schedule WHERE day = ? AND global_slot = ? AND class_name = ? LIMIT 1",
                (day_a, slot_a, class_name),
            ) as cur:
                row_a = await cur.fetchone()
            if row_a is None:
                return False

            room_a1 = new_room_a1 if new_room_a1 is not None else row_a["room_1"]
            room_a2 = new_room_a2 if new_room_a2 is not None else row_a["room_2"]

            if day_a == day_b and slot_a == slot_b:
                if new_room_a1 is not None or new_room_a2 is not None:
                    await db.execute(
                        "UPDATE master_schedule SET room_1 = ?, room_2 = ? WHERE id = ?",
                        (room_a1, room_a2, row_a["id"]),
                    )
                    await db.commit()
                return True

            async with db.execute(
                "SELECT id, room_1, room_2 FROM master_schedule WHERE day = ? AND global_slot = ? AND class_name = ? LIMIT 1",
                (day_b, slot_b, class_name),
            ) as cur:
                row_b = await cur.fetchone()

            await db.execute(
                "UPDATE master_schedule SET day = ?, global_slot = ?, room_1 = ?, room_2 = ? WHERE id = ?",
                (day_b, slot_b, room_a1, room_a2, row_a["id"]),
            )
            if row_b is not None:
                room_b1 = new_room_b1 if new_room_b1 is not None else row_b["room_1"]
                room_b2 = new_room_b2 if new_room_b2 is not None else row_b["room_2"]
                await db.execute(
                    "UPDATE master_schedule SET day = ?, global_slot = ?, room_1 = ?, room_2 = ? WHERE id = ?",
                    (day_a, slot_a, room_b1, room_b2, row_b["id"]),
                )
            await db.commit()
            return True

    async def get_canteen_schedule(self) -> list[CanteenAssignment]:
        async with self._conn() as db:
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
        async with self._conn() as db:
            await db.execute(
                "INSERT OR REPLACE INTO teacher_absences (date_str, teacher_name, reason) VALUES (?, ?, ?)",
                (date_str, teacher_name, reason),
            )
            await db.commit()

    async def remove_teacher_absence(self, date_str: str, teacher_name: str) -> None:
        async with self._conn() as db:
            await db.execute(
                "DELETE FROM teacher_absences WHERE date_str = ? AND teacher_name = ?",
                (date_str, teacher_name),
            )
            await db.commit()

    async def get_direct_absent_teachers(self, date_str: str) -> list[str]:
        async with self._conn() as db:
            async with db.execute(
                "SELECT teacher_name FROM teacher_absences WHERE date_str = ? ORDER BY teacher_name",
                (date_str,),
            ) as cur:
                rows = await cur.fetchall()
        return [r[0] for r in rows]

    async def get_absent_teachers(self, date_str: str) -> list[str]:
        async with self._conn() as db:
            async with db.execute(
                "SELECT teacher_name FROM teacher_absences WHERE date_str = ?",
                (date_str,),
            ) as cur:
                direct = {r[0] for r in await cur.fetchall()}
            async with db.execute(
                "SELECT teacher_name FROM teacher_planned_absences WHERE date_from <= ? AND date_to >= ?",
                (date_str, date_str),
            ) as cur:
                planned = {r[0] for r in await cur.fetchall()}
        return sorted(direct | planned)

    async def add_planned_absence(self, pa: PlannedAbsence) -> int:
        created_at = pa.created_at or datetime.now().isoformat(timespec="seconds")
        async with self._conn() as db:
            cur = await db.execute(
                """INSERT INTO teacher_planned_absences (teacher_name, date_from, date_to, reason, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (pa.teacher_name, pa.date_from, pa.date_to, pa.reason, created_at),
            )
            await db.commit()
            return cur.lastrowid or 0

    async def list_planned_absences(
        self,
        teacher_name: str | None = None,
        on_date: str | None = None,
    ) -> list[PlannedAbsence]:
        clauses: list[str] = []
        params: list[object] = []
        if teacher_name is not None:
            clauses.append("teacher_name = ?")
            params.append(teacher_name)
        if on_date is not None:
            clauses.append("date_from <= ? AND date_to >= ?")
            params.extend([on_date, on_date])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM teacher_planned_absences {where} ORDER BY date_from, date_to, teacher_name, id"
        async with self._conn() as db:
            async with db.execute(sql, params) as cur:
                rows = await cur.fetchall()
        return [
            PlannedAbsence(
                id=r["id"],
                teacher_name=r["teacher_name"],
                date_from=r["date_from"],
                date_to=r["date_to"],
                reason=r["reason"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    async def delete_planned_absence(self, absence_id: int) -> None:
        async with self._conn() as db:
            await db.execute("DELETE FROM teacher_planned_absences WHERE id = ?", (absence_id,))
            await db.commit()

    async def save_daily_override(self, ov: DailyOverride) -> int:
        async with self._conn() as db:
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
        async with self._conn() as db:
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
        async with self._conn() as db:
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
        async with self._conn() as db:
            await db.execute("DELETE FROM daily_overrides WHERE date_str = ?", (date_str,))
            await db.execute("DELETE FROM teacher_absences WHERE date_str = ?", (date_str,))
            await db.commit()

    async def clear_daily_overrides_only(self, date_str: str) -> None:
        async with self._conn() as db:
            await db.execute("DELETE FROM daily_overrides WHERE date_str = ?", (date_str,))
            await db.commit()

    async def delete_daily_override(self, date_str: str, class_name: str, global_slot: int) -> None:
        async with self._conn() as db:
            await db.execute(
                "DELETE FROM daily_overrides WHERE date_str = ? AND class_name = ? AND global_slot = ?",
                (date_str, class_name, global_slot),
            )
            await db.commit()

    async def clear_day_all(self, date_str: str) -> None:
        async with self._conn() as db:
            await db.execute("DELETE FROM daily_overrides WHERE date_str = ?", (date_str,))
            await db.execute("DELETE FROM teacher_absences WHERE date_str = ?", (date_str,))
            await db.execute("DELETE FROM shortened_days WHERE date_str = ?", (date_str,))
            await db.commit()

    async def set_shortened_day(self, cfg: ShortenedDayConfig) -> None:
        async with self._conn() as db:
            await db.execute(
                """INSERT OR REPLACE INTO shortened_days (date_str, lesson_minutes, max_lessons, break_minutes)
                   VALUES (?, ?, ?, ?)""",
                (cfg.date_str, cfg.lesson_minutes, cfg.max_lessons, cfg.break_minutes),
            )
            await db.commit()

    async def get_shortened_day(self, date_str: str) -> ShortenedDayConfig | None:
        async with self._conn() as db:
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
        async with self._conn() as db:
            await db.execute("DELETE FROM shortened_days WHERE date_str = ?", (date_str,))
            await db.commit()

    # ------------------------------------------------------------------
    # Bot Users & Settings
    # ------------------------------------------------------------------
    async def upsert_user(self, user: BotUser) -> None:
        async with self._conn() as db:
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
        async with self._conn() as db:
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
        async with self._conn() as db:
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

    async def count_users(self) -> int:
        async with self._conn() as db:
            async with db.execute("SELECT COUNT(*) FROM bot_users") as cur:
                row = await cur.fetchone()
        return int(row[0]) if row is not None else 0

    async def get_settings(self) -> SolverSettings:
        async with self._conn() as db:
            async with db.execute("SELECT value FROM settings WHERE key = 'solver_settings'") as cur:
                r = await cur.fetchone()
        if not r:
            return SolverSettings()
        return SolverSettings.model_validate_json(r[0])

    async def save_settings(self, settings: SolverSettings) -> None:
        async with self._conn() as db:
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
        keys = set(r.keys())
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
            photo_path=str(r["photo_path"] or "") if "photo_path" in keys else "",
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
        async with self._conn() as db:
            cur = await db.execute(
                """INSERT INTO feedback_items
                   (created_at, user_id, username, user_name, user_role, category, priority, screen_context, title, details, status, admin_note, photo_path)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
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
                    item.photo_path,
                ),
            )
            item_id = cur.lastrowid
            await db.commit()
        saved = item.model_copy(update={"id": item_id})
        await self._sync_feedback_jsonl()
        return saved

    async def get_feedback_item(self, item_id: int) -> FeedbackItem | None:
        async with self._conn() as db:
            async with db.execute("SELECT * FROM feedback_items WHERE id = ?", (item_id,)) as cur:
                r = await cur.fetchone()
        return self._row_to_feedback(r) if r else None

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
        async with self._conn() as db:
            async with db.execute(sql, tuple(params)) as cur:
                rows = await cur.fetchall()
        return [self._row_to_feedback(r) for r in rows]

    async def update_feedback_status(
        self,
        item_id: int,
        status: str,
        admin_note: str | None = None,
    ) -> FeedbackItem | None:
        async with self._conn() as db:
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

    # ------------------------------------------------------------------
    # Bell Presets, Day Activity Summary & KTP Topics
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_bell_preset(r: aiosqlite.Row) -> BellPreset:
        raw_slots: list[dict] = []
        if r["slots_json"]:
            try:
                parsed = json.loads(r["slots_json"])
                if isinstance(parsed, list):
                    raw_slots = parsed
            except json.JSONDecodeError as exc:
                logger.debug("Invalid slots_json for bell preset %s: %s", r["id"], exc)
        return BellPreset(
            id=r["id"],
            name=r["name"],
            description=r["description"] or "",
            is_builtin=bool(r["is_builtin"]),
            slots=[BellPresetSlot(**s) for s in raw_slots],
            created_at=r["created_at"] or "",
        )

    async def get_bell_presets(self) -> list[BellPreset]:
        builtins = [BellPreset(**b) for b in get_builtin_bell_presets()]
        builtin_ids = {b.id for b in builtins}
        async with self._conn() as db:
            async with db.execute("SELECT * FROM bell_presets ORDER BY created_at, name, id") as cur:
                rows = await cur.fetchall()
        custom = [self._row_to_bell_preset(r) for r in rows if r["id"] not in builtin_ids]
        return builtins + custom

    async def get_bell_preset(self, preset_id: str) -> BellPreset | None:
        for b in get_builtin_bell_presets():
            if b["id"] == preset_id:
                return BellPreset(**b)
        async with self._conn() as db:
            async with db.execute("SELECT * FROM bell_presets WHERE id = ?", (preset_id,)) as cur:
                r = await cur.fetchone()
        return self._row_to_bell_preset(r) if r else None

    async def save_bell_preset(self, preset: BellPreset) -> BellPreset:
        pid = (preset.id or "").strip() or f"custom_{uuid4().hex[:8]}"
        builtin_ids = {b["id"] for b in get_builtin_bell_presets()}
        if pid.startswith("builtin_") or pid in builtin_ids:
            raise ValueError(f"Built-in bell preset '{pid}' cannot be overwritten")
        saved = preset.model_copy(
            update={
                "id": pid,
                "is_builtin": False,
                "created_at": preset.created_at or datetime.now().isoformat(timespec="seconds"),
            }
        )
        slots_json = json.dumps([s.model_dump() for s in saved.slots], ensure_ascii=False)
        async with self._conn() as db:
            await db.execute(
                """INSERT OR REPLACE INTO bell_presets
                   (id, name, description, is_builtin, slots_json, created_at)
                   VALUES (?, ?, ?, 0, ?, ?)""",
                (saved.id, saved.name, saved.description, slots_json, saved.created_at),
            )
            await db.commit()
        return saved

    async def delete_bell_preset(self, preset_id: str) -> bool:
        builtin_ids = {b["id"] for b in get_builtin_bell_presets()}
        if preset_id.startswith("builtin_") or preset_id in builtin_ids:
            return False
        async with self._conn() as db:
            cur = await db.execute("DELETE FROM bell_presets WHERE id = ?", (preset_id,))
            deleted = (cur.rowcount or 0) > 0
            await db.execute("DELETE FROM daily_bell_presets WHERE preset_id = ?", (preset_id,))
            await db.execute(
                "DELETE FROM settings WHERE key IN ('bell_default_mon', 'bell_default_regular') AND value = ?",
                (preset_id,),
            )
            await db.commit()
        return deleted

    async def get_default_bell_preset_ids(self) -> dict[str, str]:
        async with self._conn() as db:
            async with db.execute(
                "SELECT key, value FROM settings WHERE key IN ('bell_default_mon', 'bell_default_regular')"
            ) as cur:
                rows = await cur.fetchall()
        mapping = {r["key"]: r["value"] for r in rows}
        return {
            "mon": mapping.get("bell_default_mon") or "builtin_mon",
            "regular": mapping.get("bell_default_regular") or "builtin_regular",
        }

    async def set_default_bell_preset(self, kind: str, preset_id: str) -> dict[str, str]:
        if kind not in ("mon", "regular"):
            raise ValueError(f"Invalid bell preset kind: {kind!r}")
        key = f"bell_default_{kind}"
        async with self._conn() as db:
            await db.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                (key, preset_id),
            )
            await db.commit()
            async with db.execute(
                "SELECT key, value FROM settings WHERE key IN ('bell_default_mon', 'bell_default_regular')"
            ) as cur:
                rows = await cur.fetchall()
        mapping = {r["key"]: r["value"] for r in rows}
        return {
            "mon": mapping.get("bell_default_mon") or "builtin_mon",
            "regular": mapping.get("bell_default_regular") or "builtin_regular",
        }

    async def get_daily_bell_preset_id(self, date_str: str) -> str | None:
        async with self._conn() as db:
            async with db.execute(
                "SELECT preset_id FROM daily_bell_presets WHERE date_str = ?",
                (date_str,),
            ) as cur:
                r = await cur.fetchone()
        return r["preset_id"] if r else None

    async def set_daily_bell_preset(self, date_str: str, preset_id: str | None) -> None:
        async with self._conn() as db:
            if not preset_id:
                await db.execute("DELETE FROM daily_bell_presets WHERE date_str = ?", (date_str,))
            else:
                await db.execute(
                    "INSERT OR REPLACE INTO daily_bell_presets (date_str, preset_id) VALUES (?, ?)",
                    (date_str, preset_id),
                )
            await db.commit()

    async def list_daily_bell_presets(self) -> dict[str, str]:
        async with self._conn() as db:
            async with db.execute("SELECT date_str, preset_id FROM daily_bell_presets ORDER BY date_str") as cur:
                rows = await cur.fetchall()
        return {r["date_str"]: r["preset_id"] for r in rows}

    async def resolve_bells_for_date(
        self,
        date_str: str | None,
        day: int,
        shortened: ShortenedDayConfig | None = None,
    ) -> tuple[dict[int, BellSlot], str | None]:
        builtins = {b["id"]: b["slots"] for b in get_builtin_bell_presets()}
        daily_preset_id: str | None = None
        custom_rows: list[aiosqlite.Row] = []

        async with self._conn() as db:
            if date_str:
                async with db.execute(
                    "SELECT preset_id FROM daily_bell_presets WHERE date_str = ?",
                    (date_str,),
                ) as cur:
                    r = await cur.fetchone()
                if r:
                    daily_preset_id = r["preset_id"]

            async with db.execute(
                "SELECT key, value FROM settings WHERE key IN ('bell_default_mon', 'bell_default_regular')"
            ) as cur:
                settings_rows = await cur.fetchall()
            settings_map = {r["key"]: r["value"] for r in settings_rows}
            default_preset_id = (
                (settings_map.get("bell_default_mon") or "builtin_mon")
                if day == 0
                else (settings_map.get("bell_default_regular") or "builtin_regular")
            )

            candidate_ids = [
                pid for pid in {daily_preset_id, default_preset_id} if pid and pid not in builtins
            ]
            if candidate_ids:
                placeholders = ", ".join("?" for _ in candidate_ids)
                async with db.execute(
                    f"SELECT * FROM bell_presets WHERE id IN ({placeholders})",
                    candidate_ids,
                ) as cur:
                    custom_rows = await cur.fetchall()

        custom_map = {r["id"]: self._row_to_bell_preset(r) for r in custom_rows}

        def _lookup(pid: str | None) -> dict[int, BellSlot] | None:
            if not pid:
                return None
            if pid in builtins:
                return preset_slots_to_bells_map(builtins[pid])
            if pid in custom_map:
                return preset_slots_to_bells_map(custom_map[pid].slots)
            return None

        if daily_preset_id:
            daily_bells = _lookup(daily_preset_id)
            if daily_bells:
                return daily_bells, daily_preset_id

        if shortened is not None:
            return (
                get_day_bells(
                    day,
                    shortened.lesson_minutes,
                    shortened.break_minutes,
                    shortened.max_lessons,
                ),
                "builtin_short_custom",
            )

        default_bells = _lookup(default_preset_id)
        if default_bells:
            return default_bells, default_preset_id

        return get_day_bells(day), None

    async def list_dates_with_day_activity(self) -> dict[str, list[str]]:
        activity: dict[str, list[str]] = {}
        queries = (
            ("overrides", "SELECT DISTINCT date_str FROM daily_overrides"),
            ("absences", "SELECT DISTINCT date_str FROM teacher_absences"),
            ("shortened", "SELECT DISTINCT date_str FROM shortened_days"),
            ("bells", "SELECT DISTINCT date_str FROM daily_bell_presets"),
        )
        async with self._conn() as db:
            for tag, sql in queries:
                async with db.execute(sql) as cur:
                    rows = await cur.fetchall()
                for r in rows:
                    d = r["date_str"]
                    if d:
                        activity.setdefault(d, []).append(tag)
        return {d: activity[d] for d in sorted(activity)}

    @staticmethod
    def _row_to_ktp_topic(r: aiosqlite.Row) -> KtpTopic:
        return KtpTopic(
            id=r["id"],
            class_name=r["class_name"],
            subject=r["subject"],
            order_idx=r["order_idx"],
            topic=r["topic"],
            hours=r["hours"],
            homework=r["homework"] or "",
        )

    async def get_ktp_topics(
        self,
        class_name: str | None = None,
        subject: str | None = None,
    ) -> list[KtpTopic]:
        clauses: list[str] = []
        params: list[object] = []
        if class_name is not None:
            clauses.append("class_name = ?")
            params.append(class_name)
        if subject is not None:
            clauses.append("subject = ?")
            params.append(subject)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM ktp_topics {where} ORDER BY class_name, subject, order_idx, id"
        async with self._conn() as db:
            async with db.execute(sql, params) as cur:
                rows = await cur.fetchall()
        return [self._row_to_ktp_topic(r) for r in rows]

    async def replace_ktp_topics(
        self,
        class_name: str,
        subject: str,
        topics: list[KtpTopic],
    ) -> list[KtpTopic]:
        async with self._conn() as db:
            await db.execute(
                "DELETE FROM ktp_topics WHERE class_name = ? AND subject = ?",
                (class_name, subject),
            )
            rows_to_insert = [
                (
                    class_name,
                    subject,
                    idx,
                    t.topic,
                    max(1, int(t.hours)),
                    t.homework or "",
                )
                for idx, t in enumerate(topics, start=1)
            ]
            if rows_to_insert:
                await db.executemany(
                    """INSERT INTO ktp_topics
                       (class_name, subject, order_idx, topic, hours, homework)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    rows_to_insert,
                )
            await db.commit()
            async with db.execute(
                "SELECT * FROM ktp_topics WHERE class_name = ? AND subject = ? ORDER BY order_idx, id",
                (class_name, subject),
            ) as cur:
                saved_rows = await cur.fetchall()
        return [self._row_to_ktp_topic(r) for r in saved_rows]

    async def delete_ktp_topics(self, class_name: str, subject: str) -> int:
        async with self._conn() as db:
            cur = await db.execute(
                "DELETE FROM ktp_topics WHERE class_name = ? AND subject = ?",
                (class_name, subject),
            )
            await db.commit()
            return cur.rowcount or 0

    async def list_ktp_summary(self) -> list[dict]:
        async with self._conn() as db:
            async with db.execute(
                """SELECT class_name, subject, COUNT(*) AS topics_count, COALESCE(SUM(hours), 0) AS total_hours
                   FROM ktp_topics
                   GROUP BY class_name, subject
                   ORDER BY class_name, subject"""
            ) as cur:
                rows = await cur.fetchall()
        return [
            {
                "class_name": r["class_name"],
                "subject": r["subject"],
                "topics_count": int(r["topics_count"]),
                "total_hours": int(r["total_hours"]),
            }
            for r in rows
        ]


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
