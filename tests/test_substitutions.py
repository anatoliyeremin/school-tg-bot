from __future__ import annotations

from collections import defaultdict
import asyncio
import json

from aiohttp.base_protocol import BaseProtocol
from aiohttp.streams import StreamReader
from aiohttp.test_utils import make_mocked_request

from src.config import Config
from src.data.school_seed import build_seed_data
from src.db.repository import SchoolRepository
from src.domain.bells import get_day_bells
from src.domain.constants import get_required_room_type, is_hard_specialized_room_type
from src.domain.models import BotUser, DailyOverride, Room, ScheduledLesson, SchoolClass, ShortenedDayConfig, Teacher
from src.services.schedule_view import (
    _format_lesson_lines,
    apply_overrides_and_shortened,
    format_parallel_day,
    format_substitutions_text,
)
from src.solver.day_planner import build_day_schedule
from src.solver.scheduler import solve_schedule
from src.webapp.auth import build_test_init_data
from src.webapp.server import create_webapp
from src.services.substitutions import (
    auto_resolve_absences,
    build_cancel_override,
    compact_class_day,
    find_affected_lessons,
    leave_classes_without_replacement,
    rank_candidates_for_lessons,
    rank_substitute_candidates,
    validate_and_build_swap,
)


def test_substitution_ranking_and_compaction() -> None:
    rooms = [
        Room(number="203", room_type="general"),
        Room(number="204", room_type="general"),
        Room(number="402", room_type="general"),
        Room(number="303", room_type="general"),
    ]
    teachers = [
        Teacher(name="Больной", subjects=["Матем."], home_room="402"),
        Teacher(name="Коллега_Матем", subjects=["Матем."], home_room="403"),
        Teacher(name="Историк_В_Смене", subjects=["История"], home_room="303"),
    ]
    # 5А has slots 1..4 on Monday (day=0):
    # 1: Больной (Матем.), 2: Больной (Матем.), 3: Историк_В_Смене (История), 4: Свободный учитель (Литерат.)
    # Wait: put Историк_В_Смене in 5Б at slot 2 so he's in the shift and free at slot 1
    day_lessons = [
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Матем.", teacher_1="Больной", room_1="402"),
        ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Матем.", teacher_1="Больной", room_1="402"),
        ScheduledLesson(day=0, global_slot=3, class_name="5А", subject="Рус.яз.", teacher_1="Русист", room_1="203"),
        ScheduledLesson(day=0, global_slot=4, class_name="5А", subject="Литерат.", teacher_1="Русист", room_1="203"),
        ScheduledLesson(day=0, global_slot=2, class_name="5Б", subject="История", teacher_1="Историк_В_Смене", room_1="303"),
    ]

    affected = find_affected_lessons(day_lessons, {"Больной"})
    assert len(affected) == 2

    cands = rank_substitute_candidates(affected[0], day_lessons, teachers, rooms, {"Больной"})
    assert cands[0].teacher_name == "Коллега_Матем"

    # Now simulate cancelling both math lessons (1 and 2) -> slots 3 and 4 remain -> compact should pull them to 1 and 2!
    cancels = [
        build_cancel_override("2026-12-07", affected[0]),
        build_cancel_override("2026-12-07", affected[1]),
    ]
    after_cancel, _ = apply_overrides_and_shortened(day_lessons, cancels, None, {"5А": SchoolClass(name="5А")})
    comp_ovs, notes = compact_class_day("2026-12-07", "5А", after_cancel, rooms)
    assert len(notes) >= 2

    final_lessons, _ = apply_overrides_and_shortened(day_lessons, cancels + comp_ovs, None, {"5А": SchoolClass(name="5А")})
    slots_5a = sorted(l.global_slot for l in final_lessons if l.class_name == "5А")
    assert slots_5a == [1, 2]


def test_auto_resolve_and_shortened_day_overlay() -> None:
    rooms = [Room(number="203", room_type="general"), Room(number="204", room_type="general")]
    teachers = [Teacher(name="Больной", subjects=["Рус.яз."], home_room="203")]
    master = [
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Рус.яз.", teacher_1="Больной", room_1="203"),
        ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Литерат.", teacher_1="Другой", room_1="204"),
        ScheduledLesson(day=0, global_slot=3, class_name="5А", subject="История", teacher_1="Другой2", room_1="203"),
        ScheduledLesson(day=0, global_slot=4, class_name="5А", subject="Матем.", teacher_1="Другой3", room_1="204"),
        ScheduledLesson(day=0, global_slot=5, class_name="5А", subject="Биология", teacher_1="Другой4", room_1="203"),
        ScheduledLesson(day=0, global_slot=6, class_name="5А", subject="Ф/К", teacher_1="Другой5", room_1="204"),
    ]
    # No substitutes available -> auto_resolve cancels slot 1 and compacts slots 2..6 up!
    ovs, _ = auto_resolve_absences("2026-12-07", {"Больной"}, master, teachers, rooms)
    shortened = ShortenedDayConfig(date_str="2026-12-07", lesson_minutes=30, max_lessons=4)
    eff, bells = apply_overrides_and_shortened(master, ovs, shortened, {"5А": SchoolClass(name="5А")})

    # Trimmed to at most 4 lessons, 30 min each, starting at slot 1
    assert len(eff) == 4
    assert [l.global_slot for l in eff] == [1, 2, 3, 4]
    assert bells[1].time_range == "08:00–08:30"
    assert bells[4].time_range == "10:00–10:30"
    # Master unchanged
    assert len(master) == 6


def test_grouped_candidates_partial_subgroup_and_swap() -> None:
    rooms = [
        Room(number="115", room_type="foreign_lang"),
        Room(number="117", room_type="foreign_lang"),
        Room(number="203", room_type="general"),
        Room(number="204", room_type="general"),
    ]
    teachers = [
        Teacher(name="Больной_Англ", subjects=["Ин.яз."], home_room="115"),
        Teacher(name="Мария_Англ", subjects=["Ин.яз."], home_room="117", max_hours_per_day=1),
        Teacher(name="Олег_Рус", subjects=["Рус.яз."], home_room="203", max_hours_per_day=6),
    ]
    day_lessons = [
        # Slot 1: split English (Больной_Англ + Мария_Англ busy here -> so Мария cannot take slot 1!)
        ScheduledLesson(
            day=0, global_slot=1, class_name="5А", subject="Ин.яз.",
            teacher_1="Больной_Англ", room_1="115",
            is_split=True, subject_2="Ин.яз.", teacher_2="Мария_Англ", room_2="117",
        ),
        # Slot 2: Больной_Англ teaches 5Б alone
        ScheduledLesson(day=0, global_slot=2, class_name="5Б", subject="Ин.яз.", teacher_1="Больной_Англ", room_1="115"),
        # Slot 3: Олег_Рус teaches 5А Рус.яз. (so he is free at slots 1 and 2!)
        ScheduledLesson(day=0, global_slot=3, class_name="5А", subject="Рус.яз.", teacher_1="Олег_Рус", room_1="203"),
    ]

    targets = [day_lessons[0], day_lessons[1]]
    all_cands, part_cands = rank_candidates_for_lessons(targets, day_lessons, teachers, rooms, {"Больной_Англ"})
    # Олег_Рус is free at both slots 1 and 2 -> in all_cands with non-blocking profile warning!
    assert [c.teacher_name for c in all_cands] == ["Олег_Рус"]
    assert "непрофильный предмет" in all_cands[0].warnings
    # Мария_Англ is busy at slot 1 -> in partial_cands for slot 2 ONLY, with limit warning (1 + 1 > 1)!
    assert [c.teacher_name for c in part_cands] == ["Мария_Англ"]
    assert part_cands[0].available_local_slots == [2]
    assert part_cands[0].exceeds_daily_limit is True

    # Leave 5А without replacement: slot 1 is split and only Больной_Англ is absent -> 2nd group (Мария_Англ) stays!
    no_rep_ovs, _ = leave_classes_without_replacement("2026-12-07", {"5А"}, {"Больной_Англ"}, day_lessons, rooms)
    eff_no_rep, _ = apply_overrides_and_shortened(day_lessons, no_rep_ovs, None, {"5А": SchoolClass(name="5А")})
    les_5a_s1 = next(l for l in eff_no_rep if l.class_name == "5А" and l.global_slot == 1)
    assert les_5a_s1.is_split is False
    assert les_5a_s1.teacher_1 == "Мария_Англ"

    # Swap slots 1 and 3 for 5А -> conflict because Мария_Англ has slot 1 (fine at 3) and Олег_Рус is busy? No, both free!
    ok_swap, swap_ovs, _ = validate_and_build_swap("2026-12-07", "5А", 1, 3, day_lessons, rooms)
    assert ok_swap is True and len(swap_ovs) == 2

    # Conflict test: add Олег_Рус teaching 5В at slot 1 -> swapping 5А slot 1 <-> slot 3 must fail!
    conflict_lessons = day_lessons + [
        ScheduledLesson(day=0, global_slot=1, class_name="5В", subject="Рус.яз.", teacher_1="Олег_Рус", room_1="204"),
    ]
    ok_bad, _, msgs = validate_and_build_swap("2026-12-07", "5А", 1, 3, conflict_lessons, rooms)
    assert ok_bad is False and any("Олег_Рус" in m for m in msgs)


def _lesson_signature(l: ScheduledLesson) -> tuple:
    return (
        l.day,
        l.global_slot,
        l.class_name,
        l.subject,
        l.teacher_1,
        l.room_1,
        l.is_split,
        l.subject_2,
        l.teacher_2,
        l.room_2,
    )


def test_day_planner_reorders_slots_to_use_subject_specialist() -> None:
    classes = [SchoolClass(name="9А"), SchoolClass(name="9Б")]
    rooms = [
        Room(number="201", room_type="general"),
        Room(number="202", room_type="general"),
        Room(number="203", room_type="general"),
        Room(number="204", room_type="general"),
    ]
    teachers = [
        Teacher(name="М1", subjects=["Матем."], home_room="201"),
        Teacher(name="М2", subjects=["Матем."], home_room="202"),
        Teacher(name="И1", subjects=["История"], home_room="203"),
        Teacher(name="Б1", subjects=["Биология"], home_room="204"),
    ]
    master_day = [
        ScheduledLesson(day=0, global_slot=1, class_name="9А", subject="Матем.", teacher_1="М1", room_1="201"),
        ScheduledLesson(day=0, global_slot=2, class_name="9А", subject="История", teacher_1="И1", room_1="203"),
        ScheduledLesson(day=0, global_slot=1, class_name="9Б", subject="Матем.", teacher_1="М2", room_1="202"),
    ]

    plan = build_day_schedule("2026-12-07", master_day, {"М1"}, classes, rooms, teachers)
    assert plan.success, plan.errors

    eff, _ = apply_overrides_and_shortened(master_day, plan.overrides, None, {c.name: c for c in classes})
    assert [_lesson_signature(l) for l in eff] == [_lesson_signature(l) for l in plan.lessons]

    lessons_9a = {l.global_slot: l for l in eff if l.class_name == "9А"}
    assert set(lessons_9a.keys()) == {1, 2}
    assert lessons_9a[1].subject == "История" and lessons_9a[1].teacher_1 == "И1"
    assert lessons_9a[2].subject == "Матем." and lessons_9a[2].teacher_1 == "М2"


def test_day_planner_full_45_class_school_with_absent_teachers() -> None:
    classes, rooms, teachers, curriculum = build_seed_data()
    res = solve_schedule(classes, rooms, teachers, curriculum)
    assert res.success, res.errors

    master_mon = [l for l in res.lessons if l.day == 0]
    counts_t: dict[str, int] = defaultdict(int)
    for l in master_mon:
        counts_t[l.teacher_1] += 1
    absent = {t for t, _ in sorted(counts_t.items(), key=lambda kv: (-kv[1], kv[0]))[:4]}

    plan = build_day_schedule("2026-12-07", master_mon, absent, classes, rooms, teachers, time_limit_sec=8.0)
    assert plan.success, plan.errors

    class_map = {c.name: c for c in classes}
    room_map = {r.number: r for r in rooms}
    eff, _ = apply_overrides_and_shortened(master_mon, plan.overrides, None, class_map)
    assert [_lesson_signature(l) for l in eff] == [_lesson_signature(l) for l in plan.lessons]

    cls_slots: dict[str, list[int]] = defaultdict(list)
    teacher_slot: dict[tuple[str, int], int] = defaultdict(int)
    room_slot: dict[tuple[str, int], int] = defaultdict(int)
    for l in eff:
        assert l.teacher_1 not in absent
        assert not (l.is_split and l.teacher_2 and l.teacher_2 in absent)
        cls_slots[l.class_name].append(l.global_slot)
        teacher_slot[(l.teacher_1, l.global_slot)] += 1
        room_slot[(l.room_1, l.global_slot)] += 1
        req1 = get_required_room_type(l.subject)
        if is_hard_specialized_room_type(req1):
            assert room_map[l.room_1].supports_type(req1)
        if l.is_split and l.teacher_2 and l.room_2:
            teacher_slot[(l.teacher_2, l.global_slot)] += 1
            room_slot[(l.room_2, l.global_slot)] += 1
            req2 = get_required_room_type(l.subject_2 or l.subject)
            if is_hard_specialized_room_type(req2):
                assert room_map[l.room_2].supports_type(req2)

    for c_name, slots in cls_slots.items():
        s_sorted = sorted(slots)
        assert len(s_sorted) == len(set(s_sorted)), f"Duplicate slot in {c_name}"
        assert (s_sorted[-1] - s_sorted[0] + 1) == len(s_sorted), f"Gap in {c_name}: {s_sorted}"
    assert all(cnt <= 1 for cnt in teacher_slot.values())
    assert all(cnt <= room_map[r_num].capacity for (r_num, _), cnt in room_slot.items())


async def test_day_planner_webapp_endpoint_and_preserves_absences(tmp_path) -> None:
    db_path = tmp_path / "dayplan.db"
    repo = SchoolRepository(db_path)
    await repo.init_db()
    classes = [SchoolClass(name="5А")]
    rooms = [Room(number="201", room_type="general"), Room(number="202", room_type="general")]
    teachers = [
        Teacher(name="Иванова", subjects=["Матем."], home_room="201"),
        Teacher(name="Петрова", subjects=["Рус.яз."], home_room="202"),
        Teacher(name="Сидорова", subjects=["Матем."], home_room="201"),
    ]
    await repo.replace_school_data(classes, rooms, teachers, [])
    await repo.save_master_schedule(
        [
            ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Матем.", teacher_1="Иванова", room_1="201"),
            ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Рус.яз.", teacher_1="Петрова", room_1="202"),
        ],
        [],
    )
    await repo.upsert_user(BotUser(user_id=101, username="admin", full_name="Admin", role="admin", is_admin=True))

    token = "123456:ABC-DEF"
    cfg = Config(bot_token=token, admin_ids={101}, db_path=db_path)
    app = create_webapp(repo, cfg)
    hdr = {"X-Telegram-Init-Data": build_test_init_data({"id": 101, "first_name": "Admin"}, token)}

    async def _post(path: str, body: dict):
        payload = json.dumps(body).encode("utf-8")
        loop = asyncio.get_running_loop()
        reader = StreamReader(BaseProtocol(loop), 2**16, loop=loop)
        reader.feed_data(payload)
        reader.feed_eof()
        req = make_mocked_request("POST", path, headers={**hdr, "Content-Type": "application/json"}, payload=reader, app=app)
        return await app._handle(req)

    r_abs1 = await _post("/api/admin/absence/toggle", {"date_str": "2026-12-07", "teacher_name": "Иванова"})
    assert r_abs1.status == 200

    r_build1 = await _post("/api/admin/day/build", {"date_str": "2026-12-07"})
    assert r_build1.status == 200
    d1 = json.loads(r_build1.text)
    assert d1["ok"] is True
    assert d1["absent_teachers"] == ["Иванова"]
    assert d1["stats"]["replaced"] == 1
    assert await repo.get_absent_teachers("2026-12-07") == ["Иванова"]

    r_abs2 = await _post("/api/admin/absence/toggle", {"date_str": "2026-12-07", "teacher_name": "Петрова"})
    assert r_abs2.status == 200

    r_build2 = await _post("/api/admin/day/build", {"date_str": "2026-12-07"})
    assert r_build2.status == 200
    d2 = json.loads(r_build2.text)
    assert d2["ok"] is True
    assert d2["absent_teachers"] == ["Иванова", "Петрова"]
    assert await repo.get_absent_teachers("2026-12-07") == ["Иванова", "Петрова"]


def test_day_planner_forbidden_cancel_slots_and_pinned_substitutes() -> None:
    classes = [SchoolClass(name="5А"), SchoolClass(name="5Б")]
    class_map = {c.name: c for c in classes}
    rooms = [
        Room(number="201", room_type="general"),
        Room(number="202", room_type="general"),
        Room(number="203", room_type="general"),
        Room(number="115", room_type="foreign_lang"),
        Room(number="117", room_type="foreign_lang"),
    ]
    teachers = [
        Teacher(name="М1", subjects=["Матем."], home_room="201"),
        Teacher(name="М2", subjects=["Матем."], home_room="202"),
        Teacher(name="Р1", subjects=["Рус.яз."], home_room="203"),
        Teacher(name="И1", subjects=["История"], home_room="201"),
        Teacher(name="Англ1", subjects=["Ин.яз."], home_room="115"),
        Teacher(name="Англ2", subjects=["Ин.яз."], home_room="117"),
        Teacher(name="Англ3", subjects=["Ин.яз."], home_room="115"),
        Teacher(name="Н1", subjects=["Ин.яз."], home_room="117"),
    ]

    # 1. forbidden_substitutes prevents specialist М2 from being chosen -> falls back to Р1
    master_forb = [
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Матем.", teacher_1="М1", room_1="201"),
        ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Рус.яз.", teacher_1="Р1", room_1="203"),
    ]
    forb_teachers = [t for t in teachers if t.name in {"М1", "М2", "Р1"}]
    plan_allow = build_day_schedule(
        "2026-12-07",
        master_forb,
        {"М1"},
        classes,
        rooms,
        forb_teachers,
    )
    assert plan_allow.success, plan_allow.errors
    s1_allow = next(l for l in plan_allow.lessons if l.class_name == "5А" and l.global_slot == 1)
    assert s1_allow.teacher_1 == "М2"

    plan_forb = build_day_schedule(
        "2026-12-07",
        master_forb,
        {"М1"},
        classes,
        rooms,
        forb_teachers,
        forbidden_substitutes={"М2"},
    )
    assert plan_forb.success, plan_forb.errors
    s1_forb = next(l for l in plan_forb.lessons if l.class_name == "5А" and l.global_slot == 1)
    assert s1_forb.teacher_1 == "Р1"

    # 2. cancel_slots: full lesson cancel in 5А compacts slots 2..3 -> 1..2;
    #    split lesson with 1 absent teacher in 5Б cancels only absent subgroup even when Англ3 is free
    master_cancel = [
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Матем.", teacher_1="М1", room_1="201"),
        ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Рус.яз.", teacher_1="Р1", room_1="203"),
        ScheduledLesson(day=0, global_slot=3, class_name="5А", subject="История", teacher_1="И1", room_1="202"),
        ScheduledLesson(
            day=0, global_slot=1, class_name="5Б", subject="Ин.яз.",
            teacher_1="Англ1", room_1="115",
            is_split=True, subject_2="Ин.яз.", teacher_2="Англ2", room_2="117",
        ),
    ]
    plan_cancel = build_day_schedule(
        "2026-12-07",
        master_cancel,
        {"Англ1"},
        classes,
        rooms,
        teachers,
        cancel_slots={("5А", 1), ("5Б", 1)},
    )
    assert plan_cancel.success, plan_cancel.errors
    eff_cancel, _ = apply_overrides_and_shortened(master_cancel, plan_cancel.overrides, None, class_map)
    assert [_lesson_signature(l) for l in eff_cancel] == [_lesson_signature(l) for l in plan_cancel.lessons]

    lessons_5a = sorted([l for l in eff_cancel if l.class_name == "5А"], key=lambda l: l.global_slot)
    assert [l.global_slot for l in lessons_5a] == [1, 2]
    assert {l.subject for l in lessons_5a} == {"Рус.яз.", "История"}
    ov_5a_s1 = next(o for o in plan_cancel.overrides if o.class_name == "5А" and o.global_slot == 1)
    assert ov_5a_s1.action == "move_in" and ov_5a_s1.cancelled_group is None
    ov_5a_s3 = next(o for o in plan_cancel.overrides if o.class_name == "5А" and o.global_slot == 3)
    assert ov_5a_s3.action == "move_out" and ov_5a_s3.cancelled_group is None

    lessons_5b = [l for l in eff_cancel if l.class_name == "5Б"]
    assert len(lessons_5b) == 1
    assert lessons_5b[0].is_split is False
    assert lessons_5b[0].teacher_1 == "Англ2"
    ov_5b_cancel = next(o for o in plan_cancel.overrides if o.class_name == "5Б" and o.global_slot == 1)
    assert ov_5b_cancel.action == "cancel" and ov_5b_cancel.cancelled_group == 1

    # 3. pinned_substitutes forces exact teachers for single & split subgroup 2
    master_pin = [
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Матем.", teacher_1="М1", room_1="201"),
        ScheduledLesson(
            day=0, global_slot=2, class_name="5А", subject="Ин.яз.",
            teacher_1="Англ1", room_1="115",
            is_split=True, subject_2="Ин.яз.", teacher_2="Англ2", room_2="117",
        ),
    ]
    plan_pin = build_day_schedule(
        "2026-12-07",
        master_pin,
        {"М1", "Англ2"},
        classes,
        rooms,
        teachers,
        pinned_substitutes={("5А", 1, 1): "И1", ("5А", 2, 2): "Н1"},
    )
    assert plan_pin.success, plan_pin.errors
    eff_pin, _ = apply_overrides_and_shortened(master_pin, plan_pin.overrides, None, class_map)
    assert [_lesson_signature(l) for l in eff_pin] == [_lesson_signature(l) for l in plan_pin.lessons]
    pin_s1 = next(l for l in eff_pin if l.global_slot == 1)
    pin_s2 = next(l for l in eff_pin if l.global_slot == 2)
    assert pin_s1.teacher_1 == "И1"
    assert pin_s2.is_split is True and pin_s2.teacher_1 == "Англ1" and pin_s2.teacher_2 == "Н1"


async def test_repository_delete_single_override_and_clear_scopes(tmp_path) -> None:
    db_path = tmp_path / "repo_day_clear.db"
    repo = SchoolRepository(db_path)
    await repo.init_db()

    date_a = "2026-12-07"
    date_b = "2026-12-08"
    await repo.save_daily_overrides_batch(
        [
            DailyOverride(date_str=date_a, class_name="5А", day=0, global_slot=1, action="cancel", subject="Матем."),
            DailyOverride(date_str=date_a, class_name="5А", day=0, global_slot=2, action="replace", subject="Рус.яз.", new_teacher_1="Петрова", new_room_1="202"),
            DailyOverride(date_str=date_b, class_name="5А", day=1, global_slot=1, action="cancel", subject="История"),
        ]
    )
    await repo.add_teacher_absence(date_a, "Иванова")
    await repo.set_shortened_day(ShortenedDayConfig(date_str=date_a, lesson_minutes=30, max_lessons=4))

    # delete_daily_override removes only targeted (date, class, slot)
    await repo.delete_daily_override(date_a, "5А", 1)
    rem_a = await repo.get_daily_overrides(date_a)
    assert [(o.class_name, o.global_slot) for o in rem_a] == [("5А", 2)]
    assert len(await repo.get_daily_overrides(date_b)) == 1

    # clear_daily_overrides_only clears overrides but keeps absences & shortened day
    await repo.clear_daily_overrides_only(date_a)
    assert await repo.get_daily_overrides(date_a) == []
    assert await repo.get_absent_teachers(date_a) == ["Иванова"]
    assert (await repo.get_shortened_day(date_a)) is not None

    # clear_day_all clears overrides, teacher_absences, and shortened_days for date_a only
    await repo.save_daily_override(
        DailyOverride(date_str=date_a, class_name="5А", day=0, global_slot=3, action="cancel", subject="Музыка")
    )
    await repo.clear_day_all(date_a)
    assert await repo.get_daily_overrides(date_a) == []
    assert await repo.get_absent_teachers(date_a) == []
    assert (await repo.get_shortened_day(date_a)) is None
    assert len(await repo.get_daily_overrides(date_b)) == 1


def test_day_planner_shift1_hard_start_and_soft_fallback() -> None:
    classes = [SchoolClass(name="5А")]
    rooms = [
        Room(number="201", room_type="general"),
        Room(number="202", room_type="general"),
        Room(number="203", room_type="general"),
    ]
    teachers = [
        Teacher(name="Т1", subjects=["Матем."], home_room="201"),
        Teacher(name="Т2", subjects=["Рус.яз."], home_room="202"),
        Teacher(name="Т3", subjects=["История"], home_room="203"),
    ]
    master_day = [
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Матем.", teacher_1="Т1", room_1="201"),
        ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Рус.яз.", teacher_1="Т2", room_1="202"),
        ScheduledLesson(day=0, global_slot=3, class_name="5А", subject="История", teacher_1="Т3", room_1="203"),
    ]

    # When slot 1 cannot be substituted, 1st shift hard-compacts remaining lessons up to slot 1
    plan_hard = build_day_schedule(
        "2026-12-07",
        master_day,
        {"Т1"},
        classes,
        rooms,
        teachers,
        forbidden_substitutes={"Т2", "Т3"},
    )
    assert plan_hard.success, plan_hard.errors
    assert sorted(l.global_slot for l in plan_hard.lessons) == [1, 2]
    assert not any("мягкий сдвиг" in n for n in plan_hard.notes)
    eff_hard, _ = apply_overrides_and_shortened(master_day, plan_hard.overrides, None, {c.name: c for c in classes})
    assert [_lesson_signature(l) for l in eff_hard] == [_lesson_signature(l) for l in plan_hard.lessons]

    # Soft fallback when both 5А and 5Б depend on the same sole active teacher Т_общ
    classes_fb = [SchoolClass(name="5А"), SchoolClass(name="5Б")]
    rooms_fb = [Room(number="201", room_type="general"), Room(number="202", room_type="general")]
    teachers_fb = [
        Teacher(name="Т1", subjects=["Матем."], home_room="201"),
        Teacher(name="Т_общ", subjects=["Рус.яз."], home_room="202"),
    ]
    master_fb = [
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Матем.", teacher_1="Т1", room_1="201"),
        ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Рус.яз.", teacher_1="Т_общ", room_1="202"),
        ScheduledLesson(day=0, global_slot=1, class_name="5Б", subject="Рус.яз.", teacher_1="Т_общ", room_1="202"),
    ]
    plan_fb = build_day_schedule("2026-12-07", master_fb, {"Т1"}, classes_fb, rooms_fb, teachers_fb)
    assert plan_fb.success, plan_fb.errors
    assert any("не удалось сохранить начало дня с 1-го урока" in n and "мягкий сдвиг" in n for n in plan_fb.notes)

    eff_fb, _ = apply_overrides_and_shortened(master_fb, plan_fb.overrides, None, {c.name: c for c in classes_fb})
    assert [_lesson_signature(l) for l in eff_fb] == [_lesson_signature(l) for l in plan_fb.lessons]
    slots_5a = sorted(l.global_slot for l in eff_fb if l.class_name == "5А")
    slots_5b = sorted(l.global_slot for l in eff_fb if l.class_name == "5Б")
    assert len(slots_5a) == 2 and len(slots_5b) == 1
    assert slots_5a == list(range(slots_5a[0], slots_5a[0] + len(slots_5a)))
    assert slots_5b == list(range(slots_5b[0], slots_5b[0] + len(slots_5b)))
    assert 1 in {slots_5a[0], slots_5b[0]} and max(slots_5a[0], slots_5b[0]) > 1


def test_subject_pair_rendering_in_day_planner_and_schedule_view() -> None:
    classes = [SchoolClass(name="10В")]
    rooms = [
        Room(number="409", floor=4, room_type="physics"),
        Room(number="414", floor=4, room_type="informatics"),
    ]
    teachers = [
        Teacher(name="Ф1", subjects=["Физика"], home_room="409"),
        Teacher(name="Ф2", subjects=["Физика"], home_room="409"),
        Teacher(name="И1", subjects=["Информ."], home_room="414"),
    ]
    master_day = [
        ScheduledLesson(
            day=0,
            global_slot=1,
            class_name="10В",
            subject="Физика",
            teacher_1="Ф1",
            room_1="409",
            is_split=True,
            subject_2="Информ.",
            teacher_2="И1",
            room_2="414",
        )
    ]

    plan = build_day_schedule("2026-12-07", master_day, {"Ф1"}, classes, rooms, teachers)
    assert plan.success, plan.errors
    assert any("Физика / Информ." in n for n in plan.notes)
    assert plan.overrides and plan.overrides[0].subject == "Физика" and plan.overrides[0].subject_2 == "Информ."

    subs_html = format_substitutions_text("2026-12-07", plan.overrides, ["Ф1"])
    assert "<b>Физика / Информ.</b>" in subs_html

    cancel_part_ov = DailyOverride(
        date_str="2026-12-07",
        class_name="10В",
        day=0,
        global_slot=1,
        action="cancel",
        subject="Физика",
        subject_2="Информ.",
        is_split=True,
        cancelled_group=1,
        reason="1 гр. снята",
    )
    assert "<s>Физика / Информ.</s>" in format_substitutions_text("2026-12-07", [cancel_part_ov], ["Ф1"])

    bells = get_day_bells(0)
    lines = _format_lesson_lines(plan.lessons[0], 1, 0, bells)
    assert "<b>Физика / Информ.</b>" in lines[0]
    assert "1 гр.: Физика ·" in lines[1]
    assert "2 гр.: Информ. ·" in lines[2]

    same_split = ScheduledLesson(
        day=0,
        global_slot=2,
        class_name="10В",
        subject="Ин.яз.",
        teacher_1="А1",
        room_1="115",
        is_split=True,
        subject_2="Ин.яз.",
        teacher_2="А2",
        room_2="117",
    )
    same_lines = _format_lesson_lines(same_split, 1, 0, bells)
    assert "Ин.яз. / Ин.яз." not in same_lines[0]
    assert "<b>Ин.яз.</b>" in same_lines[0]

    par_html = format_parallel_day(10, 0, plan.lessons, bells, classes)
    assert "<b>Физика / Информ.</b>" in par_html
    assert "409/414" in par_html
