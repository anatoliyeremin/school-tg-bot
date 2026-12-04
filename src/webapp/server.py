from __future__ import annotations

from pathlib import Path
from typing import Any

from aiogram.types import BufferedInputFile
from aiohttp import web

from src.config import Config
from src.db.repository import SchoolRepository
from src.domain.bells import get_day_bells, global_to_shift_lesson
from src.domain.constants import DAY_NAMES_RU, DAY_SHORT_RU, get_shift_for_grade, parse_grade_from_class_name
from src.domain.models import ShortenedDayConfig
from src.services.canteen import build_canteen_schedule
from src.services.excel_io import export_schedule_workbook
from src.services.schedule_view import date_to_weekday, get_effective_day_schedule, get_next_school_dates
from src.services.substitutions import auto_resolve_absences, find_affected_lessons
from src.webapp.auth import validate_init_data

_STATIC_DIR = Path(__file__).resolve().parent / "static"
REPO_KEY = web.AppKey("repo", SchoolRepository)
CONFIG_KEY = web.AppKey("config", Config)
BOT_KEY = web.AppKey("bot", object)


def create_webapp(repo: SchoolRepository, config: Config, bot: Any = None) -> web.Application:
    app = web.Application()
    app[REPO_KEY] = repo
    app[CONFIG_KEY] = config
    if bot is not None:
        app[BOT_KEY] = bot

    async def _resolve_request_user(request: web.Request) -> dict:
        init_data = request.headers.get("X-Telegram-Init-Data", "") or request.query.get("initData", "")
        parsed = validate_init_data(init_data, config.bot_token)
        if not parsed or not isinstance(parsed.get("user"), dict):
            return {"authenticated": False, "is_admin": False, "role": "guest", "class_name": None, "teacher_name": None}

        tg_user = parsed["user"]
        uid = int(tg_user["id"])
        db_user = await repo.get_user(uid)
        is_admin = (uid in config.admin_ids) or bool(db_user and db_user.is_admin)
        return {
            "authenticated": True,
            "user_id": uid,
            "full_name": db_user.full_name if db_user else tg_user.get("first_name", ""),
            "is_admin": is_admin,
            "role": db_user.role if db_user else ("admin" if is_admin else "student"),
            "class_name": db_user.class_name if db_user else None,
            "teacher_name": db_user.teacher_name if db_user else None,
        }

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

    app.router.add_get("/", handle_index)
    app.router.add_get("/api/health", handle_health)
    app.router.add_get("/api/bootstrap", handle_bootstrap)
    app.router.add_get("/api/schedule/class", handle_class_schedule)
    app.router.add_get("/api/schedule/teacher", handle_teacher_schedule)
    app.router.add_get("/api/schedule/room", handle_room_schedule)
    app.router.add_get("/api/schedule/school", handle_school_schedule)
    app.router.add_get("/api/export/school.xlsx", handle_export_school_xlsx)
    app.router.add_post("/api/export/school-to-chat", handle_export_school_to_chat)
    app.router.add_get("/api/bells", handle_bells)
    app.router.add_get("/api/substitutions", handle_substitutions)
    app.router.add_post("/api/admin/settings", handle_admin_settings)
    app.router.add_post("/api/admin/shortened", handle_admin_shortened)
    app.router.add_post("/api/admin/absence/toggle", handle_admin_absence_toggle)
    app.router.add_post("/api/admin/substitutions/auto", handle_admin_auto_subs)
    app.router.add_post("/api/admin/substitutions/clear", handle_admin_clear_subs)
    return app
