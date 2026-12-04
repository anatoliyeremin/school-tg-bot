from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from aiogram.types import BufferedInputFile
from aiohttp import web

from src.bot.handlers.admin_ops import broadcast_day_substitutions
from src.config import Config
from src.db.repository import SchoolRepository, format_feedback_markdown
from src.domain.bells import get_day_bells, global_to_shift_lesson
from src.domain.school1_2026_2027 import (
    OFFICIAL_SCHOOL1_CANTEEN_2026_2027,
    get_school1_calendar_payload,
)
from src.domain.constants import (
    DAY_NAMES_RU,
    DAY_SHORT_RU,
    ROOM_TYPES,
    ROOM_TYPE_LABELS_RU,
    get_shift_for_grade,
    parse_grade_from_class_name,
)
from src.domain.models import BotUser, CurriculumItem, FeedbackItem, Room, SchoolClass, ShortenedDayConfig, Teacher
from src.services.canteen import build_canteen_schedule
from src.services.excel_io import (
    export_schedule_workbook,
    generate_template_workbook,
    parse_excel_upload,
)
from src.services.schedule_view import date_to_weekday, get_effective_day_schedule, get_next_school_dates
from src.services.substitutions import (
    auto_resolve_absences,
    build_cancel_override,
    build_replace_override,
    compact_class_day,
    find_affected_lessons,
    leave_classes_without_replacement,
    pick_free_room_for_slot,
    rank_candidates_for_lessons,
    validate_and_build_swap,
)
from src.solver.scheduler import solve_schedule
from src.solver.validator import validate_school_data
from src.webapp.auth import validate_init_data

_STATIC_DIR = Path(__file__).resolve().parent / "static"
REPO_KEY = web.AppKey("repo", SchoolRepository)
CONFIG_KEY = web.AppKey("config", Config)
BOT_KEY = web.AppKey("bot", object)


def create_webapp(repo: SchoolRepository, config: Config, bot: Any = None) -> web.Application:
    app = web.Application(client_max_size=8 * 1024 * 1024)
    app[REPO_KEY] = repo
    app[CONFIG_KEY] = config
    if bot is not None:
        app[BOT_KEY] = bot
    excel_previews: dict[str, tuple[Any, Any]] = {}

    async def _resolve_request_user(request: web.Request) -> dict:
        init_data = request.headers.get("X-Telegram-Init-Data", "") or request.query.get("initData", "")
        parsed = validate_init_data(init_data, config.bot_token)
        if not parsed or not isinstance(parsed.get("user"), dict):
            return {"authenticated": False, "is_admin": False, "role": "guest", "class_name": None, "teacher_name": None}

        tg_user = parsed["user"]
        uid = int(tg_user["id"])
        db_user = await repo.get_user(uid)
        is_env_admin = uid in config.admin_ids
        if db_user is None:
            all_users = await repo.get_all_users()
            auto_dev_admin = (not config.admin_ids) and len(all_users) < config.auto_dev_admins
            is_admin = is_env_admin or auto_dev_admin
            db_user = BotUser(
                user_id=uid,
                username=tg_user.get("username"),
                full_name=" ".join(p for p in [tg_user.get("first_name"), tg_user.get("last_name")] if p).strip() or None,
                role="admin" if is_admin else "student",
                is_admin=is_admin,
            )
            await repo.upsert_user(db_user)
        elif is_env_admin and not db_user.is_admin:
            db_user.is_admin = True
            db_user.role = "admin"
            await repo.upsert_user(db_user)
        is_admin = is_env_admin or bool(db_user.is_admin)
        return {
            "authenticated": True,
            "user_id": uid,
            "username": tg_user.get("username") or db_user.username,
            "full_name": db_user.full_name or tg_user.get("first_name", ""),
            "is_admin": is_admin,
            "role": db_user.role,
            "class_name": db_user.class_name,
            "teacher_name": db_user.teacher_name,
        }

    def _feedback_export_token() -> str:
        return hmac.new(config.bot_token.encode("utf-8"), b"feedback-export", hashlib.sha256).hexdigest()

    async def _require_admin_or_export_token(request: web.Request) -> dict:
        exp_hdr = request.headers.get("X-Admin-Export-Token", "") or request.query.get("token", "")
        if exp_hdr and config.bot_token and hmac.compare_digest(exp_hdr, _feedback_export_token()):
            return {"authenticated": True, "is_admin": True, "user_id": 0}
        return await _require_admin(request)

    async def _require_admin(request: web.Request) -> dict:
        user_info = await _resolve_request_user(request)
        if not user_info.get("is_admin"):
            raise web.HTTPForbidden(text='{"error":"Требуются права администратора"}', content_type="application/json")
        return user_info

    async def handle_index(_: web.Request) -> web.Response:
        html_path = _STATIC_DIR / "index.html"
        return web.Response(
            text=html_path.read_text(encoding="utf-8"),
            content_type="text/html",
            charset="utf-8",
            headers={"Cache-Control": "no-store"},
        )

    async def handle_health(_: web.Request) -> web.Response:
        return web.json_response({"ok": True})

    async def handle_bootstrap(request: web.Request) -> web.Response:
        user_info = await _resolve_request_user(request)
        classes = await repo.get_classes()
        teachers = await repo.get_teachers()
        rooms = await repo.get_rooms()
        settings = await repo.get_settings()
        master = await repo.get_master_schedule()
        dates = get_next_school_dates(5)

        return web.json_response(
            {
                "user": user_info,
                "classes": [c.model_dump() for c in classes],
                "teachers": [
                    {"name": t.name, "subjects": t.subjects, "home_room": t.home_room, "preferred_shift": t.preferred_shift}
                    for t in teachers
                ],
                "rooms": [
                    {"number": r.number, "floor": r.floor, "room_type": r.room_type, "description": r.description}
                    for r in rooms
                ],
                "settings": settings.model_dump(),
                "dates": dates,
                "day_names": list(DAY_NAMES_RU),
                "day_short": list(DAY_SHORT_RU),
                "stats": {
                    "classes": len(classes),
                    "rooms": len(rooms),
                    "teachers": len(teachers),
                    "lessons": len(master),
                },
            }
        )

    async def handle_class_schedule(request: web.Request) -> web.Response:
        cls_name = request.query.get("name", "").strip()
        if not cls_name:
            raise web.HTTPBadRequest(text='{"error":"Missing name"}', content_type="application/json")

        classes = await repo.get_classes()
        cls_obj = next((c for c in classes if c.name == cls_name), None)
        if not cls_obj:
            raise web.HTTPNotFound(text='{"error":"Class not found"}', content_type="application/json")

        date_str = request.query.get("date", "").strip()
        eff_wd = None
        eff_lessons = None
        eff_bells = None
        shortened = None
        if date_str:
            try:
                eff_wd = date_to_weekday(date_str)
                eff_lessons, eff_bells, shortened = await get_effective_day_schedule(repo, date_str)
            except ValueError:
                date_str = ""

        master = await repo.get_master_schedule(class_name=cls_name)
        canteen = next((c for c in await repo.get_canteen_schedule() if c.class_name == cls_name), None)

        days_out = []
        for d in range(5):
            if eff_wd == d and eff_lessons is not None:
                d_les = [l for l in eff_lessons if l.class_name == cls_name]
                bmap = eff_bells or get_day_bells(d)
            else:
                d_les = [l for l in master if l.day == d]
                bmap = get_day_bells(d)
            d_les.sort(key=lambda l: l.global_slot)
            items = []
            for l in d_les:
                b = bmap.get(l.global_slot)
                items.append(
                    {
                        "local_slot": global_to_shift_lesson(l.global_slot, cls_obj.shift),
                        "global_slot": l.global_slot,
                        "time": b.time_range if b else f"слот {l.global_slot}",
                        "subject": l.subject,
                        "teacher_1": l.teacher_1,
                        "room_1": l.room_1,
                        "is_split": l.is_split,
                        "subject_2": l.subject_2,
                        "teacher_2": l.teacher_2,
                        "room_2": l.room_2,
                        "is_substituted": l.is_substituted,
                        "substitution_note": l.substitution_note,
                    }
                )
            days_out.append({"day": d, "name": DAY_NAMES_RU[d], "short": DAY_SHORT_RU[d], "lessons": items})

        return web.json_response(
            {
                "class": cls_obj.model_dump(),
                "date": date_str or None,
                "effective_day": eff_wd,
                "canteen": canteen.model_dump() if canteen else None,
                "shortened": shortened.model_dump() if shortened else None,
                "days": days_out,
            }
        )

    async def handle_teacher_schedule(request: web.Request) -> web.Response:
        t_name = request.query.get("name", "").strip()
        if not t_name:
            raise web.HTTPBadRequest(text='{"error":"Missing name"}', content_type="application/json")
        t_obj = await repo.get_teacher(t_name)
        if not t_obj:
            raise web.HTTPNotFound(text='{"error":"Teacher not found"}', content_type="application/json")

        date_str = request.query.get("date", "").strip()
        eff_wd = None
        eff_lessons = None
        eff_bells = None
        if date_str:
            try:
                eff_wd = date_to_weekday(date_str)
                eff_lessons, eff_bells, _ = await get_effective_day_schedule(repo, date_str)
            except ValueError:
                date_str = ""

        master = await repo.get_master_schedule(teacher_name=t_name)
        days_out = []
        total = 0
        for d in range(5):
            if eff_wd == d and eff_lessons is not None:
                d_les = [l for l in eff_lessons if l.teacher_1 == t_name or l.teacher_2 == t_name]
                bmap = eff_bells or get_day_bells(d)
            else:
                d_les = [l for l in master if l.day == d]
                bmap = get_day_bells(d)
            d_les.sort(key=lambda l: l.global_slot)
            total += len(d_les)
            items = []
            for l in d_les:
                shift = get_shift_for_grade(parse_grade_from_class_name(l.class_name))
                b = bmap.get(l.global_slot)
                is_g1 = l.teacher_1 == t_name
                items.append(
                    {
                        "local_slot": global_to_shift_lesson(l.global_slot, shift),
                        "shift": shift,
                        "time": b.time_range if b else f"слот {l.global_slot}",
                        "class_name": l.class_name,
                        "subject": l.subject if is_g1 else (l.subject_2 or l.subject),
                        "room": l.room_1 if is_g1 else (l.room_2 or l.room_1),
                        "group": (1 if is_g1 else 2) if l.is_split else None,
                        "is_substituted": l.is_substituted,
                    }
                )
            days_out.append({"day": d, "name": DAY_NAMES_RU[d], "short": DAY_SHORT_RU[d], "lessons": items})

        return web.json_response(
            {
                "teacher": {"name": t_obj.name, "home_room": t_obj.home_room, "subjects": t_obj.subjects},
                "total_hours": total,
                "effective_day": eff_wd,
                "days": days_out,
            }
        )

    async def handle_room_schedule(request: web.Request) -> web.Response:
        room_num = request.query.get("number", "").strip()
        day = int(request.query.get("day", "0"))
        if not room_num or not (0 <= day <= 4):
            raise web.HTTPBadRequest(text='{"error":"Invalid room or day"}', content_type="application/json")
        lessons = await repo.get_master_schedule(day=day, room_number=room_num)
        bmap = get_day_bells(day)
        items = []
        for l in lessons:
            shift = get_shift_for_grade(parse_grade_from_class_name(l.class_name))
            b = bmap.get(l.global_slot)
            is_r1 = l.room_1 == room_num
            items.append(
                {
                    "local_slot": global_to_shift_lesson(l.global_slot, shift),
                    "shift": shift,
                    "time": b.time_range if b else f"слот {l.global_slot}",
                    "class_name": l.class_name,
                    "subject": l.subject if is_r1 else (l.subject_2 or l.subject),
                    "teacher": l.teacher_1 if is_r1 else (l.teacher_2 or l.teacher_1),
                }
            )
        return web.json_response({"room": room_num, "day": day, "day_name": DAY_NAMES_RU[day], "lessons": items})

    async def handle_school_schedule(request: web.Request) -> web.Response:
        try:
            shift = int(request.query.get("shift", "1"))
        except ValueError:
            shift = 1
        shift = 2 if shift == 2 else 1

        try:
            grade = int(request.query.get("grade", "0"))
        except ValueError:
            grade = 0

        try:
            day = int(request.query.get("day", "0"))
        except ValueError:
            day = 0
        if day < -1 or day > 4:
            day = 0

        date_str = request.query.get("date", "").strip()
        eff_wd = None
        eff_lessons = None
        eff_bells = None
        if date_str:
            try:
                eff_wd = date_to_weekday(date_str)
                eff_lessons, eff_bells, _ = await get_effective_day_schedule(repo, date_str)
            except ValueError:
                date_str = ""

        all_classes = await repo.get_classes()
        shift_classes = sorted([c for c in all_classes if c.shift == shift], key=lambda c: (c.grade, c.name))
        grades = sorted({c.grade for c in shift_classes})
        target_classes = [c for c in shift_classes if c.grade == grade] if grade > 0 else shift_classes

        master = await repo.get_master_schedule()
        slot_range = range(1, 9) if shift == 1 else range(7, 14)
        day_indices = [0, 1, 2, 3, 4] if day == -1 else [day]

        days_out = []
        for d_idx in day_indices:
            if eff_wd == d_idx and eff_lessons is not None:
                d_les = eff_lessons
                bmap = eff_bells or get_day_bells(d_idx)
            else:
                d_les = [l for l in master if l.day == d_idx]
                bmap = get_day_bells(d_idx)
            by_key = {(l.class_name, l.global_slot): l for l in d_les}
            slots_out = []
            for s in slot_range:
                b = bmap.get(s)
                cells = {}
                for cls in target_classes:
                    les = by_key.get((cls.name, s))
                    if not les:
                        continue
                    cells[cls.name] = {
                        "subject": les.subject,
                        "teacher_1": les.teacher_1,
                        "room_1": les.room_1,
                        "is_split": les.is_split,
                        "subject_2": les.subject_2,
                        "teacher_2": les.teacher_2,
                        "room_2": les.room_2,
                        "is_substituted": les.is_substituted,
                        "substitution_note": les.substitution_note,
                    }
                slots_out.append(
                    {
                        "global_slot": s,
                        "local_slot": global_to_shift_lesson(s, shift),
                        "time": b.time_range if b else f"слот {s}",
                        "cells": cells,
                    }
                )
            days_out.append(
                {
                    "day": d_idx,
                    "name": DAY_NAMES_RU[d_idx],
                    "short": DAY_SHORT_RU[d_idx],
                    "slots": slots_out,
                }
            )

        return web.json_response(
            {
                "shift": shift,
                "grade": grade,
                "day": day,
                "grades": grades,
                "classes": [{"name": c.name, "grade": c.grade, "shift": c.shift} for c in target_classes],
                "days": days_out,
            }
        )

    async def handle_export_school_xlsx(_: web.Request) -> web.Response:
        lessons = await repo.get_master_schedule()
        if not lessons:
            return web.json_response({"error": "Расписание еще не составлено"}, status=404)
        classes = await repo.get_classes()
        teachers = await repo.get_teachers()
        rooms = await repo.get_rooms()
        canteen = await repo.get_canteen_schedule()
        xlsx_bytes = export_schedule_workbook(lessons, classes, teachers, rooms, canteen)
        return web.Response(
            body=xlsx_bytes,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": 'attachment; filename="raspisanie_vsey_shkoly.xlsx"',
                "Cache-Control": "no-store",
            },
        )

    async def handle_export_school_to_chat(request: web.Request) -> web.Response:
        user_info = await _resolve_request_user(request)
        if not user_info.get("authenticated") or not user_info.get("user_id"):
            return web.json_response({"error": "Требуется авторизация через Telegram"}, status=401)
        tg_bot = app.get(BOT_KEY)
        if tg_bot is None:
            return web.json_response({"error": "Бот недоступен для отправки в чат"}, status=503)
        lessons = await repo.get_master_schedule()
        if not lessons:
            return web.json_response({"error": "Расписание еще не составлено"}, status=404)
        classes = await repo.get_classes()
        teachers = await repo.get_teachers()
        rooms = await repo.get_rooms()
        canteen = await repo.get_canteen_schedule()
        xlsx_bytes = export_schedule_workbook(lessons, classes, teachers, rooms, canteen)
        await tg_bot.send_document(
            user_info["user_id"],
            BufferedInputFile(xlsx_bytes, filename="raspisanie_vsey_shkoly.xlsx"),
            caption="📊 Общее расписание всей школы (1 смена, 2 смена, по параллелям, учителя, кабинеты, столовая, звонки).",
        )
        return web.json_response({"ok": True})

    async def handle_bells(request: web.Request) -> web.Response:
        date_str = request.query.get("date", "").strip()
        shortened = await repo.get_shortened_day(date_str) if date_str else None
        canteen = await repo.get_canteen_schedule()

        def serialize_bells(bmap: dict) -> list[dict]:
            return [
                {
                    "global_slot": b.global_slot,
                    "time": b.time_range,
                    "shift1_lesson": b.shift1_lesson,
                    "shift2_lesson": b.shift2_lesson,
                    "note": b.note,
                }
                for b in sorted(bmap.values(), key=lambda x: x.global_slot)
            ]

        sh_list = None
        if shortened:
            sh_map = get_day_bells(1, shortened.lesson_minutes, shortened.break_minutes, shortened.max_lessons)
            sh_list = serialize_bells(sh_map)

        return web.json_response(
            {
                "monday": serialize_bells(get_day_bells(0)),
                "regular": serialize_bells(get_day_bells(1)),
                "shortened": shortened.model_dump() if shortened else None,
                "shortened_bells": sh_list,
                "canteen": [c.model_dump() for c in canteen],
                "calendar": get_school1_calendar_payload(date_str or None),
                "official_canteen": OFFICIAL_SCHOOL1_CANTEEN_2026_2027,
            }
        )

    async def handle_substitutions(request: web.Request) -> web.Response:
        date_str = request.query.get("date", "").strip() or get_next_school_dates(1)[0]
        absent = await repo.get_absent_teachers(date_str)
        overrides = await repo.get_daily_overrides(date_str)
        shortened = await repo.get_shortened_day(date_str)
        try:
            lessons, _, _ = await get_effective_day_schedule(repo, date_str)
        except ValueError:
            lessons = []
        affected = find_affected_lessons(lessons, set(absent)) if absent else []

        ov_out = []
        for ov in sorted(overrides, key=lambda o: (o.class_name, o.global_slot)):
            shift = get_shift_for_grade(parse_grade_from_class_name(ov.class_name))
            ov_out.append(
                {
                    "class_name": ov.class_name,
                    "shift": shift,
                    "local_slot": global_to_shift_lesson(ov.global_slot, shift),
                    "action": ov.action,
                    "subject": ov.subject,
                    "new_teacher_1": ov.new_teacher_1,
                    "new_room_1": ov.new_room_1,
                    "new_teacher_2": ov.new_teacher_2,
                    "new_room_2": ov.new_room_2,
                    "is_split": ov.is_split,
                    "cancelled_group": ov.cancelled_group,
                    "reason": ov.reason,
                }
            )

        return web.json_response(
            {
                "date": date_str,
                "absent_teachers": absent,
                "affected_count": len(affected),
                "shortened": shortened.model_dump() if shortened else None,
                "overrides": ov_out,
            }
        )

    async def handle_admin_settings(request: web.Request) -> web.Response:
        await _require_admin(request)
        payload = await request.json()
        settings = await repo.get_settings()
        if "sanpin_enabled" in payload:
            settings.sanpin_enabled = bool(payload["sanpin_enabled"])
        if "canteen_tables" in payload:
            tables = max(1, min(30, int(payload["canteen_tables"])))
            settings.canteen_tables = tables
            classes = await repo.get_classes()
            lessons = await repo.get_master_schedule()
            if classes and lessons:
                canteen, _ = build_canteen_schedule(classes, tables)
                await repo.save_master_schedule(lessons, canteen)
        await repo.save_settings(settings)
        return web.json_response({"ok": True, "settings": settings.model_dump()})

    async def handle_admin_shortened(request: web.Request) -> web.Response:
        await _require_admin(request)
        payload = await request.json()
        date_str = str(payload.get("date_str", "")).strip()
        if not date_str:
            raise web.HTTPBadRequest(text='{"error":"Missing date_str"}', content_type="application/json")
        if not payload.get("enabled", True):
            await repo.clear_shortened_day(date_str)
            return web.json_response({"ok": True, "shortened": None})
        cfg = ShortenedDayConfig(
            date_str=date_str,
            lesson_minutes=max(15, min(45, int(payload.get("lesson_minutes", 30)))),
            max_lessons=max(1, min(8, int(payload.get("max_lessons", 4)))),
            break_minutes=10,
        )
        await repo.set_shortened_day(cfg)
        return web.json_response({"ok": True, "shortened": cfg.model_dump()})

    async def handle_admin_absence_toggle(request: web.Request) -> web.Response:
        await _require_admin(request)
        payload = await request.json()
        date_str = str(payload.get("date_str", "")).strip()
        t_name = str(payload.get("teacher_name", "")).strip()
        if not date_str or not t_name:
            raise web.HTTPBadRequest(text='{"error":"Missing date_str or teacher_name"}', content_type="application/json")
        absent = set(await repo.get_absent_teachers(date_str))
        if t_name in absent:
            await repo.remove_teacher_absence(date_str, t_name)
        else:
            await repo.add_teacher_absence(date_str, t_name)
        return web.json_response({"ok": True, "absent_teachers": await repo.get_absent_teachers(date_str)})

    async def handle_admin_auto_subs(request: web.Request) -> web.Response:
        await _require_admin(request)
        payload = await request.json()
        date_str = str(payload.get("date_str", "")).strip()
        if not date_str:
            raise web.HTTPBadRequest(text='{"error":"Missing date_str"}', content_type="application/json")
        absent = set(await repo.get_absent_teachers(date_str))
        if not absent:
            return web.json_response({"ok": True, "logs": [], "applied": 0})
        lessons, _, _ = await get_effective_day_schedule(repo, date_str)
        teachers = await repo.get_teachers()
        rooms = await repo.get_rooms()
        ovs, logs = auto_resolve_absences(date_str, absent, lessons, teachers, rooms)
        if ovs:
            await repo.save_daily_overrides_batch(ovs)
        return web.json_response({"ok": True, "applied": len(ovs), "logs": logs})

    async def handle_admin_clear_subs(request: web.Request) -> web.Response:
        await _require_admin(request)
        payload = await request.json()
        date_str = str(payload.get("date_str", "")).strip()
        if not date_str:
            raise web.HTTPBadRequest(text='{"error":"Missing date_str"}', content_type="application/json")
        await repo.clear_daily_overrides(date_str)
        return web.json_response({"ok": True})

    # ------------------------------------------------------------------
    # Admin: «Учебный год» (Dictionaries, Excel preview/save, Solve)
    # ------------------------------------------------------------------
    async def _build_template_bytes(mode: str) -> tuple[bytes, str, str]:
        mode_norm = mode.strip().lower()
        if mode_norm == "empty":
            return (
                generate_template_workbook(prefilled=False),
                "shablon_empty.xlsx",
                "📄 Пустой Excel-шаблон для заполнения.",
            )
        if mode_norm == "school1":
            school1_path = Path(__file__).resolve().parents[2] / "data" / "shablon_school1_2026_2027_real.xlsx"
            if school1_path.exists():
                return (
                    school1_path.read_bytes(),
                    "shablon_school1_2026_2027_real.xlsx",
                    "📥 Реальный пакет данных МБОУ «СОШ № 1 им. Ю.Г. Созонова» на 2026–2027 уч. год (45 классов).",
                )
        if mode_norm == "current":
            classes = await repo.get_classes()
            if classes:
                rooms = await repo.get_rooms()
                teachers = await repo.get_teachers()
                curriculum = await repo.get_curriculum()
                settings = await repo.get_settings()
                return (
                    generate_template_workbook(
                        prefilled=True,
                        classes=classes,
                        rooms=rooms,
                        teachers=teachers,
                        curriculum=curriculum,
                        settings=settings,
                    ),
                    "shablon_tekushchaya_baza.xlsx",
                    "📥 Заполненный шаблон (актуальные классы, кабинеты, учителя, учебный план и настройки из базы).",
                )
        return (
            generate_template_workbook(prefilled=True),
            "shablon_school.xlsx",
            "📥 Заполненный шаблон исходных данных (45 классов).",
        )

    async def handle_export_template(request: web.Request) -> web.Response:
        mode = request.query.get("mode", "current").strip().lower()
        xlsx_bytes, fname, _ = await _build_template_bytes(mode)
        return web.Response(
            body=xlsx_bytes,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{fname}"', "Cache-Control": "no-store"},
        )

    async def handle_export_template_to_chat(request: web.Request) -> web.Response:
        user_info = await _resolve_request_user(request)
        if not user_info.get("authenticated") or not user_info.get("user_id"):
            return web.json_response({"error": "Требуется авторизация через Telegram"}, status=401)
        tg_bot = app.get(BOT_KEY)
        if tg_bot is None:
            return web.json_response({"error": "Бот недоступен для отправки в чат"}, status=503)
        payload = await request.json() if request.can_read_body else {}
        mode = str(payload.get("mode", "current")).strip().lower()
        xlsx_bytes, fname, caption = await _build_template_bytes(mode)
        await tg_bot.send_document(
            user_info["user_id"],
            BufferedInputFile(xlsx_bytes, filename=fname),
            caption=caption,
        )
        return web.json_response({"ok": True, "filename": fname})

    async def handle_admin_year_get(request: web.Request) -> web.Response:
        await _require_admin(request)
        classes = await repo.get_classes()
        rooms = await repo.get_rooms()
        teachers = await repo.get_teachers()
        curriculum = await repo.get_curriculum()
        master = await repo.get_master_schedule()
        settings = await repo.get_settings()
        return web.json_response(
            {
                "classes": [c.model_dump() for c in classes],
                "rooms": [r.model_dump() for r in rooms],
                "teachers": [t.model_dump() for t in teachers],
                "curriculum": [i.model_dump() for i in curriculum],
                "room_types": [{"key": rt, "label": ROOM_TYPE_LABELS_RU.get(rt, rt)} for rt in ROOM_TYPES],
                "settings": settings.model_dump(),
                "stats": {
                    "classes": len(classes),
                    "rooms": len(rooms),
                    "teachers": len(teachers),
                    "curriculum": len(curriculum),
                    "master_lessons": len(master),
                },
            }
        )

    async def handle_admin_year_class(request: web.Request) -> web.Response:
        await _require_admin(request)
        payload = await request.json()
        action = payload.get("action", "upsert")
        name = str(payload.get("name", "")).strip()
        if not name:
            return web.json_response({"error": "Укажите название класса"}, status=400)
        if action == "delete":
            await repo.delete_class(name)
            return web.json_response({"ok": True})
        try:
            cls = SchoolClass(name=name, student_count=int(payload.get("student_count") or 25))
            await repo.upsert_class(cls)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response({"ok": True, "class": cls.model_dump()})

    async def handle_admin_year_room(request: web.Request) -> web.Response:
        await _require_admin(request)
        payload = await request.json()
        action = payload.get("action", "upsert")
        number = str(payload.get("number", "")).strip()
        if not number:
            return web.json_response({"error": "Укажите номер кабинета"}, status=400)
        if action == "delete":
            await repo.delete_room(number)
            return web.json_response({"ok": True})
        try:
            sec = payload.get("secondary_types") or []
            if isinstance(sec, str):
                sec = [s.strip() for s in sec.replace(";", ",").split(",") if s.strip()]
            room = Room(
                number=number,
                floor=int(payload.get("floor") or 1),
                room_type=str(payload.get("room_type") or "general"),
                secondary_types=sec,
                capacity=int(payload.get("capacity") or 1),
                description=str(payload.get("description") or "").strip(),
            )
            await repo.upsert_room(room)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response({"ok": True, "room": room.model_dump()})

    async def handle_admin_year_teacher(request: web.Request) -> web.Response:
        await _require_admin(request)
        payload = await request.json()
        action = payload.get("action", "upsert")
        name = str(payload.get("name", "")).strip()
        if not name:
            return web.json_response({"error": "Укажите ФИО учителя"}, status=400)
        if action == "delete":
            await repo.delete_teacher(name)
            return web.json_response({"ok": True})
        try:
            subjs = payload.get("subjects") or []
            if isinstance(subjs, str):
                subjs = [s.strip() for s in subjs.replace(";", ",").split(",") if s.strip()]
            pref_off = payload.get("preferred_day_off")
            pref_off_val = int(pref_off) if str(pref_off or "").strip() != "" else None
            pref_shift = payload.get("preferred_shift")
            pref_shift_val = int(pref_shift) if str(pref_shift or "").strip() != "" else None
            max_wk = payload.get("max_hours_per_week")
            max_wk_val = int(max_wk) if str(max_wk or "").strip() != "" else None
            t = Teacher(
                name=name,
                subjects=subjs,
                home_room=str(payload.get("home_room") or "").strip() or None,
                max_hours_per_day=int(payload.get("max_hours_per_day") or 7),
                max_hours_per_week=max_wk_val,
                homeroom_class=str(payload.get("homeroom_class") or "").strip() or None,
                preferred_day_off=pref_off_val,
                preferred_light_days=payload.get("preferred_light_days") or [],
                unavailable_days=payload.get("unavailable_days") or [],
                preferred_shift=pref_shift_val,
            )
            old_name = str(payload.get("old_name") or "").strip() or None
            await repo.upsert_teacher(t, old_name=old_name)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response({"ok": True, "teacher": t.model_dump()})

    async def handle_admin_year_curriculum(request: web.Request) -> web.Response:
        await _require_admin(request)
        payload = await request.json()
        action = payload.get("action", "upsert")
        if action == "delete":
            item_id = int(payload.get("id") or 0)
            if not item_id:
                return web.json_response({"error": "Не указан id строки"}, status=400)
            await repo.delete_curriculum_item(item_id)
            return web.json_response({"ok": True})
        try:
            f_day_raw = payload.get("fixed_day")
            f_slot_raw = payload.get("fixed_slot")
            item = CurriculumItem(
                id=int(payload["id"]) if payload.get("id") else None,
                class_name=str(payload.get("class_name") or "").strip(),
                subject=str(payload.get("subject") or "").strip(),
                hours_per_week=int(payload.get("hours_per_week") or 1),
                teacher_1=str(payload.get("teacher_1") or "").strip(),
                is_split=bool(payload.get("is_split", False)),
                teacher_2=str(payload.get("teacher_2") or "").strip() or None,
                subject_2=str(payload.get("subject_2") or "").strip() or None,
                is_paired=bool(payload.get("is_paired", False)),
                max_per_day=int(payload.get("max_per_day") or 2),
                fixed_day=int(f_day_raw) if str(f_day_raw if f_day_raw is not None else "").strip() != "" else None,
                fixed_slot=int(f_slot_raw) if str(f_slot_raw if f_slot_raw is not None else "").strip() != "" else None,
                required_room_1=str(payload.get("required_room_1") or "").strip() or None,
                required_room_2=str(payload.get("required_room_2") or "").strip() or None,
            )
            saved_id = await repo.upsert_curriculum_item(item)
            item.id = saved_id
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response({"ok": True, "item": item.model_dump()})

    async def handle_admin_year_excel_preview(request: web.Request) -> web.Response:
        await _require_admin(request)
        payload = await request.json()
        raw_b64 = str(payload.get("data_base64", "")).strip()
        if "," in raw_b64 and raw_b64.startswith("data:"):
            raw_b64 = raw_b64.split(",", 1)[1]
        if not raw_b64:
            return web.json_response({"error": "Файл не передан"}, status=400)
        try:
            raw_bytes = base64.b64decode(raw_b64)
        except Exception:
            return web.json_response({"error": "Некорректный формат base64"}, status=400)

        parsed = parse_excel_upload(raw_bytes)
        errors = list(parsed.errors)
        warnings = list(parsed.warnings)
        if not errors:
            val = validate_school_data(parsed.classes, parsed.rooms, parsed.teachers, parsed.curriculum)
            errors.extend(val.errors)
            warnings.extend(val.warnings)

        preview_id = uuid.uuid4().hex[:12]
        while len(excel_previews) >= 10:
            oldest_key = next(iter(excel_previews))
            excel_previews.pop(oldest_key, None)
        excel_previews[preview_id] = (parsed, errors)
        return web.json_response(
            {
                "preview_id": preview_id,
                "valid": len(errors) == 0,
                "errors": errors,
                "warnings": warnings,
                "counts": {
                    "classes": len(parsed.classes),
                    "rooms": len(parsed.rooms),
                    "teachers": len(parsed.teachers),
                    "curriculum": len(parsed.curriculum),
                },
            }
        )

    async def handle_admin_year_excel_save(request: web.Request) -> web.Response:
        await _require_admin(request)
        payload = await request.json()
        preview_id = str(payload.get("preview_id", "")).strip()
        entry = excel_previews.get(preview_id)
        if not entry:
            return web.json_response({"error": "Предпросмотр устарел или не найден. Проверьте файл ещё раз."}, status=404)
        parsed, errors = entry
        if errors:
            return web.json_response({"error": "Нельзя сохранить файл с ошибками проверки", "errors": errors}, status=400)
        await repo.replace_school_data(parsed.classes, parsed.rooms, parsed.teachers, parsed.curriculum)
        if parsed.settings is not None:
            await repo.save_settings(parsed.settings)
        excel_previews.pop(preview_id, None)
        return web.json_response(
            {
                "ok": True,
                "counts": {
                    "classes": len(parsed.classes),
                    "rooms": len(parsed.rooms),
                    "teachers": len(parsed.teachers),
                    "curriculum": len(parsed.curriculum),
                },
            }
        )

    async def handle_admin_year_generate(request: web.Request) -> web.Response:
        await _require_admin(request)
        payload = await request.json() if request.can_read_body else {}
        preserve_days = bool(payload.get("preserve_days", False))
        classes = await repo.get_classes()
        rooms = await repo.get_rooms()
        teachers = await repo.get_teachers()
        curriculum = await repo.get_curriculum()
        settings = await repo.get_settings()
        existing = await repo.get_master_schedule() if preserve_days else []
        res = await asyncio.to_thread(
            solve_schedule,
            classes,
            rooms,
            teachers,
            curriculum,
            settings,
            preserve_days_from=existing if (preserve_days and existing) else None,
        )
        if not res.success:
            return web.json_response({"error": "\n".join(res.errors), "warnings": res.warnings}, status=400)
        await repo.save_master_schedule(res.lessons, res.canteen_assignments)
        return web.json_response(
            {
                "ok": True,
                "metrics": res.metrics.model_dump() if res.metrics else None,
                "warnings": res.warnings,
            }
        )

    # ------------------------------------------------------------------
    # Admin: «День» (/day — candidates, manual replace, no-replacement, swap, broadcast)
    # ------------------------------------------------------------------
    async def handle_admin_day_get(request: web.Request) -> web.Response:
        await _require_admin(request)
        date_str = request.query.get("date", "").strip() or get_next_school_dates(1)[0]
        try:
            wd = date_to_weekday(date_str)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        absent = await repo.get_absent_teachers(date_str)
        overrides = await repo.get_daily_overrides(date_str)
        lessons, bells, shortened = await get_effective_day_schedule(repo, date_str)
        items = []
        for l in sorted(lessons, key=lambda x: (x.class_name, x.global_slot)):
            shift = get_shift_for_grade(parse_grade_from_class_name(l.class_name))
            b = bells.get(l.global_slot)
            items.append(
                {
                    "class_name": l.class_name,
                    "shift": shift,
                    "local_slot": global_to_shift_lesson(l.global_slot, shift),
                    "global_slot": l.global_slot,
                    "time": b.time_range if b else f"слот {l.global_slot}",
                    "subject": l.subject,
                    "teacher_1": l.teacher_1,
                    "room_1": l.room_1,
                    "is_split": l.is_split,
                    "subject_2": l.subject_2,
                    "teacher_2": l.teacher_2,
                    "room_2": l.room_2,
                    "is_substituted": l.is_substituted,
                    "substitution_note": l.substitution_note,
                }
            )
        return web.json_response(
            {
                "date": date_str,
                "day": wd,
                "day_name": DAY_NAMES_RU[wd],
                "absent_teachers": absent,
                "shortened": shortened.model_dump() if shortened else None,
                "overrides_count": len(overrides),
                "lessons": items,
            }
        )

    async def handle_admin_day_candidates(request: web.Request) -> web.Response:
        await _require_admin(request)
        payload = await request.json()
        date_str = str(payload.get("date_str", "")).strip()
        if not date_str:
            return web.json_response({"error": "Missing date_str"}, status=400)
        slots_spec = payload.get("slots") or []
        for_group = payload.get("group")
        target_teacher = str(payload.get("teacher_name") or "").strip()

        lessons, _, _ = await get_effective_day_schedule(repo, date_str)
        teachers = await repo.get_teachers()
        rooms = await repo.get_rooms()
        absent = set(await repo.get_absent_teachers(date_str))

        by_key = {(l.class_name, l.global_slot): l for l in lessons}
        target_lessons = []
        if slots_spec:
            for sp in slots_spec:
                les = by_key.get((sp.get("class_name"), int(sp.get("global_slot", 0))))
                if les:
                    target_lessons.append(les)
        elif target_teacher:
            target_lessons = [
                l for l in lessons if l.teacher_1 == target_teacher or (l.is_split and l.teacher_2 == target_teacher)
            ]

        all_cands, partial_cands = rank_candidates_for_lessons(
            target_lessons,
            lessons,
            teachers,
            rooms,
            absent,
            for_group=int(for_group) if for_group in (1, 2) else None,
        )

        def _dump_cand(c):
            return {
                "teacher_name": c.teacher_name,
                "can_take_all": c.can_take_all,
                "available_global_slots": c.available_global_slots,
                "available_local_slots": c.available_local_slots,
                "total_requested": c.total_requested,
                "rooms_by_slot": {str(k): v for k, v in c.rooms_by_slot.items()},
                "same_subject": c.same_subject,
                "current_day_hours": c.current_day_hours,
                "max_hours_per_day": c.max_hours_per_day,
                "exceeds_daily_limit": c.exceeds_daily_limit,
                "warnings": c.warnings,
            }

        return web.json_response(
            {
                "all_lessons": [_dump_cand(c) for c in all_cands],
                "partial_lessons": [_dump_cand(c) for c in partial_cands],
            }
        )

    async def handle_admin_day_replace(request: web.Request) -> web.Response:
        await _require_admin(request)
        payload = await request.json()
        date_str = str(payload.get("date_str", "")).strip()
        cand_teacher = str(payload.get("teacher_name", "")).strip()
        slots_spec = payload.get("slots") or []
        custom_room = str(payload.get("custom_room") or "").strip() or None
        reason = str(payload.get("reason") or "Ручная замена").strip()
        if not date_str or not cand_teacher or not slots_spec:
            return web.json_response({"error": "Укажите дату, учителя и уроки для замены"}, status=400)

        lessons, _, _ = await get_effective_day_schedule(repo, date_str)
        rooms = await repo.get_rooms()
        teachers = {t.name: t for t in await repo.get_teachers()}
        t_obj = teachers.get(cand_teacher)
        by_key = {(l.class_name, l.global_slot): l for l in lessons}

        overrides = []
        for sp in slots_spec:
            cls_name = str(sp.get("class_name", "")).strip()
            g_slot = int(sp.get("global_slot", 0))
            les = by_key.get((cls_name, g_slot))
            if not les:
                continue
            grp = sp.get("group")
            # Hard block ONLY on time conflict
            conflict = any(
                x.global_slot == g_slot
                and not (x.class_name == cls_name)
                and (x.teacher_1 == cand_teacher or x.teacher_2 == cand_teacher)
                for x in lessons
            )
            if conflict:
                return web.json_response(
                    {"error": f"{cand_teacher} уже занят в этом слоте (конфликт по времени)."},
                    status=400,
                )
            if les.is_split and grp in (1, 2):
                excl = {les.room_2} if grp == 1 and les.room_2 else ({les.room_1} if grp == 2 else set())
                subj = les.subject if grp == 1 else (les.subject_2 or les.subject)
                rm = custom_room or pick_free_room_for_slot(subj, t_obj.home_room if t_obj else None, lessons, g_slot, rooms, exclude_rooms=excl)
                rm = rm or (les.room_1 if grp == 1 else les.room_2)
                ov = build_replace_override(
                    date_str,
                    les,
                    sub_teacher_1=cand_teacher if grp == 1 else les.teacher_1,
                    sub_room_1=rm if grp == 1 else les.room_1,
                    sub_teacher_2=cand_teacher if grp == 2 else les.teacher_2,
                    sub_room_2=rm if grp == 2 else les.room_2,
                    reason=reason,
                )
            else:
                rm = custom_room or pick_free_room_for_slot(les.subject, t_obj.home_room if t_obj else les.room_1, lessons, g_slot, rooms)
                rm = rm or les.room_1
                ov = build_replace_override(date_str, les, sub_teacher_1=cand_teacher, sub_room_1=rm, reason=reason)
            overrides.append(ov)

        if overrides:
            await repo.save_daily_overrides_batch(overrides)
        return web.json_response({"ok": True, "applied": len(overrides)})

    async def handle_admin_day_no_replacement(request: web.Request) -> web.Response:
        await _require_admin(request)
        payload = await request.json()
        date_str = str(payload.get("date_str", "")).strip()
        if not date_str:
            return web.json_response({"error": "Missing date_str"}, status=400)
        class_names = {str(c).strip() for c in (payload.get("class_names") or []) if str(c).strip()}
        absent = set(await repo.get_absent_teachers(date_str)) | {
            str(t).strip() for t in (payload.get("absent_teachers") or []) if str(t).strip()
        }
        explicit_slots = payload.get("slots") or []

        lessons, _, _ = await get_effective_day_schedule(repo, date_str)
        rooms = await repo.get_rooms()

        if absent and class_names:
            ovs, notes = leave_classes_without_replacement(date_str, class_names, absent, lessons, rooms)
        elif absent:
            ovs, notes = leave_classes_without_replacement(date_str, set(), absent, lessons, rooms)
        elif explicit_slots:
            by_key = {(l.class_name, l.global_slot): l for l in lessons}
            sim = [l.model_copy(deep=True) for l in lessons]
            ovs = []
            notes = []
            touched = set()
            for sp in explicit_slots:
                c_name = str(sp.get("class_name", "")).strip()
                g_slot = int(sp.get("global_slot", 0))
                grp = sp.get("group")
                les = by_key.get((c_name, g_slot))
                if not les:
                    continue
                touched.add(c_name)
                if les.is_split and grp in (1, 2):
                    ovs.append(build_cancel_override(date_str, les, reason=f"Оставлен без замены ({grp} гр.)", cancelled_group=int(grp)))
                else:
                    ovs.append(build_cancel_override(date_str, les, reason="Оставлен без замены"))
                    sim = [x for x in sim if not (x.class_name == c_name and x.global_slot == g_slot)]
            for cn in sorted(touched):
                comp_ovs, comp_notes = compact_class_day(date_str, cn, sim, rooms)
                ovs.extend(comp_ovs)
                notes.extend(comp_notes)
        else:
            return web.json_response({"error": "Выберите учителей или уроки/классы для отмены без замены"}, status=400)

        if ovs:
            await repo.save_daily_overrides_batch(ovs)
        return web.json_response({"ok": True, "applied": len(ovs), "logs": notes})

    async def handle_admin_day_swap(request: web.Request) -> web.Response:
        await _require_admin(request)
        payload = await request.json()
        date_str = str(payload.get("date_str", "")).strip()
        class_name = str(payload.get("class_name", "")).strip()
        slot_a = int(payload.get("slot_a") or 0)
        slot_b = int(payload.get("slot_b") or 0)
        if not date_str or not class_name or not slot_a or not slot_b:
            return web.json_response({"error": "Укажите дату, класс и два урока"}, status=400)

        lessons, _, _ = await get_effective_day_schedule(repo, date_str)
        rooms = await repo.get_rooms()
        ok, ovs, msgs = validate_and_build_swap(date_str, class_name, slot_a, slot_b, lessons, rooms)
        if not ok:
            return web.json_response({"error": "; ".join(msgs), "conflicts": msgs}, status=400)
        await repo.save_daily_overrides_batch(ovs)
        return web.json_response({"ok": True, "messages": msgs})

    async def handle_admin_day_broadcast(request: web.Request) -> web.Response:
        await _require_admin(request)
        payload = await request.json()
        date_str = str(payload.get("date_str", "")).strip()
        if not date_str:
            return web.json_response({"error": "Missing date_str"}, status=400)
        overrides = await repo.get_daily_overrides(date_str)
        if not overrides:
            return web.json_response({"error": "На эту дату нет изменений для рассылки"}, status=400)
        tg_bot = app.get(BOT_KEY)
        if tg_bot is None:
            return web.json_response({"error": "Бот недоступен для рассылки"}, status=503)
        sent_count = await broadcast_day_substitutions(tg_bot, repo, date_str)
        return web.json_response({"ok": True, "sent": sent_count})

    # ------------------------------------------------------------------
    # Feedback / Feature Requests Inbox
    # ------------------------------------------------------------------
    async def handle_feedback_create(request: web.Request) -> web.Response:
        user_info = await _resolve_request_user(request)
        if not user_info.get("authenticated") or not user_info.get("user_id"):
            return web.json_response({"error": "Требуется авторизация через Telegram"}, status=401)
        payload = await request.json()
        title = str(payload.get("title") or "").strip()
        if not title:
            return web.json_response({"error": "Опишите идею или замечание"}, status=400)
        cat = str(payload.get("category") or "feature").strip()
        if cat not in {"feature", "ui", "bug", "question"}:
            cat = "feature"
        prio = str(payload.get("priority") or "normal").strip()
        if prio not in {"low", "normal", "high"}:
            prio = "normal"
        ctx = str(payload.get("screen_context") or "").strip()[:180]
        details = str(payload.get("details") or "").strip()[:2000]
        item = FeedbackItem(
            created_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
            user_id=int(user_info["user_id"]),
            username=user_info.get("username"),
            user_name=str(user_info.get("full_name") or ""),
            user_role=str(user_info.get("role") or "student"),
            category=cat,
            priority=prio,
            screen_context=ctx,
            title=title[:180],
            details=details,
        )
        saved = await repo.add_feedback(item)
        return web.json_response({"ok": True, "item": saved.model_dump()})

    async def handle_feedback_list(request: web.Request) -> web.Response:
        user_info = await _resolve_request_user(request)
        if not user_info.get("authenticated") or not user_info.get("user_id"):
            return web.json_response({"error": "Требуется авторизация через Telegram"}, status=401)
        status_f = request.query.get("status", "").strip() or None
        uid_filter = None if user_info.get("is_admin") else int(user_info["user_id"])
        items = await repo.list_feedback(user_id=uid_filter, status=status_f, limit=200)
        return web.json_response({"items": [it.model_dump() for it in items]})

    async def handle_admin_feedback_get(request: web.Request) -> web.Response:
        await _require_admin_or_export_token(request)
        status_f = request.query.get("status", "").strip() or None
        fmt = request.query.get("format", "json").strip().lower()
        items = await repo.list_feedback(status=status_f, limit=500)
        if fmt == "md":
            return web.Response(
                text=format_feedback_markdown(items),
                content_type="text/markdown",
                charset="utf-8",
                headers={"Cache-Control": "no-store"},
            )
        return web.json_response({"items": [it.model_dump() for it in items]})

    async def handle_admin_feedback_status(request: web.Request) -> web.Response:
        await _require_admin(request)
        payload = await request.json()
        item_id = int(payload.get("id") or 0)
        status = str(payload.get("status") or "").strip()
        if not item_id or status not in {"new", "planned", "done", "rejected"}:
            return web.json_response({"error": "Некорректный id или статус"}, status=400)
        admin_note = str(payload["admin_note"]).strip() if "admin_note" in payload and payload["admin_note"] is not None else None
        updated = await repo.update_feedback_status(item_id, status, admin_note=admin_note)
        if not updated:
            return web.json_response({"error": "Заметка не найдена"}, status=404)
        return web.json_response({"ok": True, "item": updated.model_dump()})

    async def handle_admin_feedback_send_to_chat(request: web.Request) -> web.Response:
        user_info = await _require_admin(request)
        tg_bot = app.get(BOT_KEY)
        if tg_bot is None:
            return web.json_response({"error": "Бот недоступен для отправки в чат"}, status=503)
        items = await repo.list_feedback(limit=500)
        md_bytes = format_feedback_markdown(items).encode("utf-8")
        await tg_bot.send_document(
            user_info["user_id"],
            BufferedInputFile(md_bytes, filename="feedback_inbox.md"),
            caption=f"💡 Выгрузка заметок и идей ({len(items)} шт.).",
        )
        return web.json_response({"ok": True, "count": len(items)})

    app.router.add_get("/", handle_index)
    app.router.add_get("/api/health", handle_health)
    app.router.add_get("/api/bootstrap", handle_bootstrap)
    app.router.add_get("/api/schedule/class", handle_class_schedule)
    app.router.add_get("/api/schedule/teacher", handle_teacher_schedule)
    app.router.add_get("/api/schedule/room", handle_room_schedule)
    app.router.add_get("/api/schedule/school", handle_school_schedule)
    app.router.add_get("/api/export/school.xlsx", handle_export_school_xlsx)
    app.router.add_get("/api/export/template.xlsx", handle_export_template)
    app.router.add_post("/api/export/template-to-chat", handle_export_template_to_chat)
    app.router.add_post("/api/export/school-to-chat", handle_export_school_to_chat)
    app.router.add_get("/api/bells", handle_bells)
    app.router.add_get("/api/substitutions", handle_substitutions)
    app.router.add_post("/api/admin/settings", handle_admin_settings)
    app.router.add_post("/api/admin/shortened", handle_admin_shortened)
    app.router.add_post("/api/admin/absence/toggle", handle_admin_absence_toggle)
    app.router.add_post("/api/admin/substitutions/auto", handle_admin_auto_subs)
    app.router.add_post("/api/admin/substitutions/clear", handle_admin_clear_subs)
    app.router.add_get("/api/admin/year", handle_admin_year_get)
    app.router.add_post("/api/admin/year/class", handle_admin_year_class)
    app.router.add_post("/api/admin/year/room", handle_admin_year_room)
    app.router.add_post("/api/admin/year/teacher", handle_admin_year_teacher)
    app.router.add_post("/api/admin/year/curriculum", handle_admin_year_curriculum)
    app.router.add_post("/api/admin/year/excel/preview", handle_admin_year_excel_preview)
    app.router.add_post("/api/admin/year/excel/save", handle_admin_year_excel_save)
    app.router.add_post("/api/admin/year/generate", handle_admin_year_generate)
    app.router.add_get("/api/admin/day", handle_admin_day_get)
    app.router.add_post("/api/admin/day/candidates", handle_admin_day_candidates)
    app.router.add_post("/api/admin/day/replace", handle_admin_day_replace)
    app.router.add_post("/api/admin/day/no-replacement", handle_admin_day_no_replacement)
    app.router.add_post("/api/admin/day/swap", handle_admin_day_swap)
    app.router.add_post("/api/admin/day/broadcast", handle_admin_day_broadcast)
    app.router.add_post("/api/feedback", handle_feedback_create)
    app.router.add_get("/api/feedback", handle_feedback_list)
    app.router.add_get("/api/admin/feedback", handle_admin_feedback_get)
    app.router.add_post("/api/admin/feedback/status", handle_admin_feedback_status)
    app.router.add_post("/api/admin/feedback/send-to-chat", handle_admin_feedback_send_to_chat)
    return app
