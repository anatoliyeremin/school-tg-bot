from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
import gzip
import hashlib
import hmac
import json
import logging
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from aiogram.types import BufferedInputFile
from aiohttp import web

from src.bot.handlers.admin_ops import broadcast_day_substitutions
from src.config import Config
from src.db.repository import SchoolRepository, format_feedback_markdown
from src.domain.bells import build_custom_bells, get_builtin_bell_presets, get_day_bells, global_to_shift_lesson
from src.domain.school1_2026_2027 import (
    OFFICIAL_SCHOOL1_CANTEEN_2026_2027,
    SCHOOL1_CALENDAR_2026_2027_PERIODS,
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
from src.domain.models import (
    BellPreset,
    BellPresetSlot,
    BotUser,
    CurriculumItem,
    FeedbackItem,
    KtpTopic,
    PlannedAbsence,
    Room,
    SchoolClass,
    ShortenedDayConfig,
    Teacher,
)
from src.services.canteen import build_canteen_schedule
from src.services.excel_io import (
    export_day_schedule_workbook,
    export_schedule_workbook,
    generate_template_workbook,
    parse_excel_upload,
)
from src.services.ktp_io import (
    distribute_ktp_topics,
    export_ktp_workbook,
    generate_ktp_template_workbook,
    parse_ktp_text,
    parse_ktp_upload,
)
from src.services.pdf_io import export_day_schedule_pdf, export_schedule_pdf
from src.services.schedule_edit import (
    compute_valid_swap_targets,
    find_free_rooms_for_slot,
    find_free_teachers_for_slot,
    validate_and_prepare_master_swap,
)
from src.services.schedule_view import (
    date_to_weekday,
    get_effective_day_schedule,
    get_next_school_dates,
    parse_date_str,
)
from src.services.substitutions import (
    auto_resolve_absences,
    build_cancel_override,
    build_replace_override,
    build_room_change_override,
    build_teacher_change_override,
    compact_class_day,
    find_affected_lessons,
    leave_classes_without_replacement,
    pick_free_room_for_slot,
    rank_candidates_for_lessons,
    validate_and_build_swap,
)
from src.services.teacher_rules_io import build_google_form_apps_script, parse_teacher_rules_csv
from src.solver.day_planner import build_day_schedule
from src.solver.scheduler import solve_schedule
from src.solver.validator import validate_school_data
from src.webapp.auth import validate_init_data

logger = logging.getLogger(__name__)

_STATIC_DIR = Path(__file__).resolve().parent / "static"
REPO_KEY = web.AppKey("repo", SchoolRepository)
CONFIG_KEY = web.AppKey("config", Config)
BOT_KEY = web.AppKey("bot", object)
YEAR_DRAFTS_KEY = web.AppKey("year_drafts", dict)

_MAX_FEEDBACK_PHOTO_BYTES = 5 * 1024 * 1024


def _detect_image_type(raw: bytes) -> tuple[str, str] | None:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return ".jpg", "image/jpeg"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ".webp", "image/webp"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return ".gif", "image/gif"
    return None


def _serialize_feedback_item(item: FeedbackItem) -> dict[str, Any]:
    data = item.model_dump()
    data["has_photo"] = bool(item.photo_path)
    data["photo_url"] = f"/api/feedback/{item.id}/photo" if (item.id and item.photo_path) else ""
    return data


@dataclass(frozen=True)
class _AssetSnapshot:
    signature: tuple[tuple[str, int, int], ...]
    version: str
    html_bytes: bytes
    html_gzip: bytes
    css_bytes: bytes
    css_gzip: bytes
    css_etag: str
    js_bytes: bytes
    js_gzip: bytes
    js_etag: str


class _StaticAssetBundle:
    """RAM cache for index.html, concatenated CSS/JS bundles, and pre-gzipped payloads."""

    def __init__(self, static_dir: Path) -> None:
        self._static_dir = static_dir
        self._cached: _AssetSnapshot | None = None

    def _asset_paths(self) -> tuple[Path, Path, list[Path]]:
        index_path = self._static_dir / "index.html"
        css_path = self._static_dir / "css" / "app.css"
        js_dir = self._static_dir / "js"
        js_paths = sorted(js_dir.glob("0*.js"), key=lambda p: p.name) if js_dir.is_dir() else []
        return index_path, css_path, js_paths

    def _build_signature(
        self, index_path: Path, css_path: Path, js_paths: list[Path]
    ) -> tuple[tuple[str, int, int], ...]:
        sig: list[tuple[str, int, int]] = []
        for path in (index_path, css_path, *js_paths):
            st = path.stat()
            sig.append((str(path.relative_to(self._static_dir)), st.st_mtime_ns, st.st_size))
        return tuple(sig)

    def get_snapshot(self) -> _AssetSnapshot:
        """Return cached asset snapshot, rebuilding only if tracked file (mtime_ns, size) changes."""
        index_path, css_path, js_paths = self._asset_paths()
        sig = self._build_signature(index_path, css_path, js_paths)
        cached = self._cached
        if cached is not None and cached.signature == sig:
            return cached

        css_bytes = css_path.read_bytes()
        js_bytes = b"\n;\n".join(p.read_bytes() for p in js_paths)
        version = hashlib.sha256(css_bytes + b"\n" + js_bytes).hexdigest()[:12]

        html_text = index_path.read_text(encoding="utf-8").replace("__ASSET_VERSION__", version)
        html_bytes = html_text.encode("utf-8")

        snap = _AssetSnapshot(
            signature=sig,
            version=version,
            html_bytes=html_bytes,
            html_gzip=gzip.compress(html_bytes, compresslevel=6),
            css_bytes=css_bytes,
            css_gzip=gzip.compress(css_bytes, compresslevel=6),
            css_etag=f'"{version}-css"',
            js_bytes=js_bytes,
            js_gzip=gzip.compress(js_bytes, compresslevel=6),
            js_etag=f'"{version}-js"',
        )
        self._cached = snap
        return snap


def _accepts_gzip(request: web.Request) -> bool:
    return "gzip" in request.headers.get("Accept-Encoding", "").lower()


def _etag_matches(if_none_match: str, etag: str) -> bool:
    if not if_none_match:
        return False
    target = etag.strip()
    target_unweak = target[2:].strip() if target.startswith(("W/", "w/")) else target
    for raw_part in if_none_match.split(","):
        token = raw_part.strip()
        if not token:
            continue
        if token == "*":
            return True
        token_unweak = token[2:].strip() if token.startswith(("W/", "w/")) else token
        if token_unweak == target_unweak:
            return True
    return False


def _ensure_vary_accept_encoding(headers: Any) -> None:
    existing = headers.get("Vary", "")
    parts = [p.strip() for p in existing.split(",") if p.strip()]
    if not any(p.lower() == "accept-encoding" for p in parts):
        parts.append("Accept-Encoding")
        headers["Vary"] = ", ".join(parts)


def _serve_versioned_asset(
    request: web.Request,
    *,
    raw_bytes: bytes,
    gzip_bytes: bytes,
    etag: str,
    version: str,
    content_type: str,
) -> web.Response:
    cache_control = "public, max-age=31536000, immutable" if request.query.get("v") == version else "no-cache"
    headers = {
        "ETag": etag,
        "Cache-Control": cache_control,
        "Vary": "Accept-Encoding",
    }
    if _etag_matches(request.headers.get("If-None-Match", ""), etag):
        return web.Response(status=304, headers=headers)
    if _accepts_gzip(request):
        headers["Content-Encoding"] = "gzip"
        body = gzip_bytes
    else:
        body = raw_bytes
    return web.Response(
        body=body,
        content_type=content_type,
        charset="utf-8",
        headers=headers,
    )


@web.middleware
async def gzip_json_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    """Compress eligible 200 JSON responses (>=1024 bytes) with gzip when client accepts gzip."""
    resp = await handler(request)
    if (
        isinstance(resp, web.Response)
        and resp.status == 200
        and resp.content_type == "application/json"
        and "Content-Encoding" not in resp.headers
        and resp.body is not None
        and len(resp.body) >= 1024
    ):
        _ensure_vary_accept_encoding(resp.headers)
        if _accepts_gzip(request):
            resp.body = gzip.compress(bytes(resp.body), compresslevel=6)
            resp.headers["Content-Encoding"] = "gzip"
    return resp


async def _read_json_object(request: web.Request, *, allow_empty: bool = False) -> dict[str, Any]:
    """Read request body as a JSON object; return {} when allow_empty=True and body is empty."""
    raw = await request.read()
    if not raw or not raw.strip():
        if allow_empty:
            return {}
        raise ValueError("Пустое тело JSON")
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Тело запроса должно быть JSON-объектом")
    return data


def _parse_int_in_range(raw: Any, min_val: int, max_val: int) -> int | None:
    """Parse strict integer (no bool/float) within [min_val, max_val]."""
    if isinstance(raw, bool) or isinstance(raw, float):
        return None
    if isinstance(raw, int):
        val = raw
    elif isinstance(raw, str):
        s = raw.strip()
        if not s:
            return None
        try:
            val = int(s)
        except ValueError:
            return None
    else:
        return None
    return val if min_val <= val <= max_val else None


def _validate_pinned_entry(
    cls_raw: Any,
    slot_raw: Any,
    grp_raw: Any,
    teacher_raw: Any,
) -> tuple[tuple[str, int, int], str]:
    """Validate and normalize one pinned substitute entry to ((class_name, global_slot, group), teacher)."""
    if not isinstance(cls_raw, str) or not cls_raw.strip():
        raise ValueError("pinned_substitutes: некорректное название класса")
    slot_val = _parse_int_in_range(slot_raw, 1, 13)
    if slot_val is None:
        raise ValueError("pinned_substitutes: global_slot должен быть целым числом от 1 до 13")
    grp_val = _parse_int_in_range(grp_raw, 1, 2)
    if grp_val is None:
        raise ValueError("pinned_substitutes: group должен быть 1 или 2")
    if not isinstance(teacher_raw, str) or not teacher_raw.strip():
        raise ValueError("pinned_substitutes: укажите имя учителя")
    return (cls_raw.strip(), slot_val, grp_val), teacher_raw.strip()


def _parse_day_build_options(
    payload: dict[str, Any],
) -> tuple[set[str] | None, set[tuple[str, int]] | None, dict[tuple[str, int, int], str] | None]:
    """Parse optional forbidden_substitutes, cancel_slots, pinned_substitutes from day-build payload."""
    forbidden_subs: set[str] | None = None
    raw_forb = payload.get("forbidden_substitutes")
    if raw_forb is not None:
        if not isinstance(raw_forb, list):
            raise ValueError("forbidden_substitutes должен быть списком")
        forb_set: set[str] = set()
        for item in raw_forb:
            if not isinstance(item, str):
                raise ValueError("forbidden_substitutes должен содержать строки")
            t_name = item.strip()
            if t_name:
                forb_set.add(t_name)
        forbidden_subs = forb_set or None

    cancel_slots: set[tuple[str, int]] | None = None
    raw_cancel = payload.get("cancel_slots")
    if raw_cancel is not None:
        if not isinstance(raw_cancel, list):
            raise ValueError("cancel_slots должен быть списком")
        cancel_set: set[tuple[str, int]] = set()
        for item in raw_cancel:
            if isinstance(item, (list, tuple)):
                if len(item) != 2:
                    raise ValueError("cancel_slots: элемент-список должен содержать [class_name, global_slot]")
                cls_raw, slot_raw = item[0], item[1]
            elif isinstance(item, dict):
                cls_raw = item.get("class_name") if item.get("class_name") is not None else item.get("class")
                slot_raw = item.get("global_slot") if item.get("global_slot") is not None else item.get("slot")
            elif isinstance(item, str):
                parts = item.split("|")
                if len(parts) != 2:
                    raise ValueError("cancel_slots: строка должна иметь вид 'class|slot'")
                cls_raw, slot_raw = parts[0], parts[1]
            else:
                raise ValueError("cancel_slots: некорректный формат элемента")
            if not isinstance(cls_raw, str) or not cls_raw.strip():
                raise ValueError("cancel_slots: некорректное название класса")
            slot_val = _parse_int_in_range(slot_raw, 1, 13)
            if slot_val is None:
                raise ValueError("cancel_slots: global_slot должен быть целым числом от 1 до 13")
            cancel_set.add((cls_raw.strip(), slot_val))
        cancel_slots = cancel_set or None

    pinned_subs: dict[tuple[str, int, int], str] | None = None
    raw_pinned = payload.get("pinned_substitutes")
    if raw_pinned is not None:
        pinned_map: dict[tuple[str, int, int], str] = {}
        if isinstance(raw_pinned, list):
            for item in raw_pinned:
                if not isinstance(item, dict):
                    raise ValueError("pinned_substitutes: элементы списка должны быть объектами")
                cls_raw = item.get("class_name") if item.get("class_name") is not None else item.get("class")
                slot_raw = item.get("global_slot") if item.get("global_slot") is not None else item.get("slot")
                grp_raw = item.get("group") if item.get("group") is not None else 1
                teacher_raw = item.get("teacher") if item.get("teacher") is not None else item.get("teacher_name")
                key, val = _validate_pinned_entry(cls_raw, slot_raw, grp_raw, teacher_raw)
                pinned_map[key] = val
        elif isinstance(raw_pinned, dict):
            for raw_key, teacher_raw in raw_pinned.items():
                if not isinstance(raw_key, str):
                    raise ValueError("pinned_substitutes: ключ должен быть строкой 'class|slot' или 'class|slot|group'")
                parts = raw_key.split("|")
                if len(parts) == 2:
                    cls_raw, slot_raw, grp_raw = parts[0], parts[1], 1
                elif len(parts) == 3:
                    cls_raw, slot_raw, grp_raw = parts[0], parts[1], parts[2]
                else:
                    raise ValueError("pinned_substitutes: ключ должен иметь вид 'class|slot' или 'class|slot|group'")
                key, val = _validate_pinned_entry(cls_raw, slot_raw, grp_raw, teacher_raw)
                pinned_map[key] = val
        else:
            raise ValueError("pinned_substitutes должен быть списком или словарём")
        pinned_subs = pinned_map or None

    return forbidden_subs, cancel_slots, pinned_subs


async def _build_day_xlsx(repo: SchoolRepository, date_str: str) -> bytes:
    """Build single-day effective schedule workbook bytes for the given date."""
    wd = date_to_weekday(date_str)
    shortened = await repo.get_shortened_day(date_str)
    bells_map, _ = await repo.resolve_bells_for_date(date_str, wd, shortened)
    lessons, bells, shortened = await get_effective_day_schedule(
        repo,
        date_str,
        shortened=shortened,
        bells_map=bells_map,
    )
    classes = await repo.get_classes()
    overrides = await repo.get_daily_overrides(date_str)
    absent = await repo.get_absent_teachers(date_str)
    return await asyncio.to_thread(
        export_day_schedule_workbook,
        date_str,
        lessons,
        bells,
        classes,
        overrides,
        absent,
        shortened_cfg=shortened,
    )


async def _build_school_xlsx(repo: SchoolRepository) -> bytes | None:
    """Build full-school schedule workbook bytes, or return None if master schedule is empty."""
    lessons = await repo.get_master_schedule()
    if not lessons:
        return None
    classes = await repo.get_classes()
    teachers = await repo.get_teachers()
    rooms = await repo.get_rooms()
    canteen = await repo.get_canteen_schedule()
    return await asyncio.to_thread(export_schedule_workbook, lessons, classes, teachers, rooms, canteen)


_CYR_TO_LAT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def _ascii_slug(raw: str) -> str:
    """Transliterate Cyrillic/mixed text into an ASCII filename-safe slug."""
    out: list[str] = []
    for ch in raw.strip().lower():
        if ch in _CYR_TO_LAT:
            out.append(_CYR_TO_LAT[ch])
        elif ch.isascii() and (ch.isalnum() or ch in ("-", "_")):
            out.append(ch)
        elif ch in (" ", ".", "/"):
            out.append("_")
    slug = "".join(out).strip("_")
    return slug or "class"


def _schedule_pdf_filename(*, shift: int | None = None, class_name: str | None = None) -> str:
    if class_name:
        return f"raspisanie_{_ascii_slug(class_name)}.pdf"
    if shift in (1, 2):
        return f"raspisanie_smena_{shift}.pdf"
    return "raspisanie_vsey_shkoly.pdf"


async def _build_day_pdf(repo: SchoolRepository, date_str: str) -> bytes:
    """Build single-day effective schedule PDF bytes for the given date."""
    wd = date_to_weekday(date_str)
    shortened = await repo.get_shortened_day(date_str)
    bells_map, _ = await repo.resolve_bells_for_date(date_str, wd, shortened)
    lessons, bells, shortened = await get_effective_day_schedule(
        repo,
        date_str,
        shortened=shortened,
        bells_map=bells_map,
    )
    classes = await repo.get_classes()
    overrides = await repo.get_daily_overrides(date_str)
    absent = await repo.get_absent_teachers(date_str)
    return await asyncio.to_thread(
        export_day_schedule_pdf,
        date_str,
        lessons,
        overrides,
        classes,
        bells,
        absent,
        shortened,
    )


def create_webapp(repo: SchoolRepository, config: Config, bot: Any = None) -> web.Application:
    app = web.Application(client_max_size=8 * 1024 * 1024, middlewares=[gzip_json_middleware])
    app[REPO_KEY] = repo
    app[CONFIG_KEY] = config
    app[YEAR_DRAFTS_KEY] = {}
    if bot is not None:
        app[BOT_KEY] = bot
    excel_previews: dict[str, tuple[Any, Any]] = {}
    feedback_photos_dir = Path(repo.db_path).parent / "feedback_photos"
    assets = _StaticAssetBundle(_STATIC_DIR)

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
            auto_dev_admin = (not config.admin_ids) and (await repo.count_users()) < config.auto_dev_admins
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

    async def handle_index(request: web.Request) -> web.Response:
        snap = assets.get_snapshot()
        headers = {
            "Cache-Control": "no-cache",
            "Vary": "Accept-Encoding",
        }
        if _accepts_gzip(request):
            headers["Content-Encoding"] = "gzip"
            body = snap.html_gzip
        else:
            body = snap.html_bytes
        return web.Response(
            body=body,
            content_type="text/html",
            charset="utf-8",
            headers=headers,
        )

    async def handle_static_css(request: web.Request) -> web.Response:
        snap = assets.get_snapshot()
        return _serve_versioned_asset(
            request,
            raw_bytes=snap.css_bytes,
            gzip_bytes=snap.css_gzip,
            etag=snap.css_etag,
            version=snap.version,
            content_type="text/css",
        )

    async def handle_static_js(request: web.Request) -> web.Response:
        snap = assets.get_snapshot()
        return _serve_versioned_asset(
            request,
            raw_bytes=snap.js_bytes,
            gzip_bytes=snap.js_gzip,
            etag=snap.js_etag,
            version=snap.version,
            content_type="application/javascript",
        )

    async def handle_health(_: web.Request) -> web.Response:
        return web.json_response({"ok": True})

    async def handle_bootstrap(request: web.Request) -> web.Response:
        user_info = await _resolve_request_user(request)
        classes = await repo.get_classes()
        teachers = await repo.get_teachers()
        rooms = await repo.get_rooms()
        settings = await repo.get_settings()
        master_count = await repo.count_master_lessons()
        dates = get_next_school_dates(5)
        day_activity = await repo.list_dates_with_day_activity()

        return web.json_response(
            {
                "user": user_info,
                "classes": [c.model_dump() for c in classes],
                "teachers": [
                    {
                        "name": t.name,
                        "subjects": t.subjects,
                        "home_room": t.home_room,
                        "preferred_shift": t.preferred_shift,
                        "preferred_day_off": t.preferred_day_off,
                        "unavailable_days": t.unavailable_days,
                        "unavailable_slots": t.unavailable_slots,
                    }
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
                "day_activity": day_activity,
                "calendar_meta": {
                    "periods": list(SCHOOL1_CALENDAR_2026_2027_PERIODS),
                    "compensation_days": get_school1_calendar_payload()["compensation_days"],
                },
                "stats": {
                    "classes": len(classes),
                    "rooms": len(rooms),
                    "teachers": len(teachers),
                    "lessons": master_count,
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
                shortened = await repo.get_shortened_day(date_str)
                resolved_bells, _ = await repo.resolve_bells_for_date(date_str, eff_wd, shortened)
                eff_lessons, eff_bells, shortened = await get_effective_day_schedule(
                    repo,
                    date_str,
                    shortened=shortened,
                    bells_map=resolved_bells,
                )
            except ValueError:
                date_str = ""
                eff_wd = None

        master = await repo.get_master_schedule(class_name=cls_name)
        canteen = next((c for c in await repo.get_canteen_schedule() if c.class_name == cls_name), None)
        mon_bells, _ = await repo.resolve_bells_for_date(None, 0, None)
        reg_bells, _ = await repo.resolve_bells_for_date(None, 1, None)

        ktp_slot_map: dict[int, dict[str, str]] = {}
        if date_str and eff_wd is not None and eff_lessons is not None:
            class_ktp = await repo.get_ktp_topics(class_name=cls_name)
            if class_ktp:
                ktp_by_subject: dict[str, list[KtpTopic]] = {}
                for topic_item in class_ktp:
                    ktp_by_subject.setdefault(topic_item.subject.strip(), []).append(topic_item)
                eff_cls_lessons = [l for l in eff_lessons if l.class_name == cls_name]
                needed_subjects: set[str] = set()
                for l in eff_cls_lessons:
                    s1 = l.subject.strip()
                    if s1 in ktp_by_subject:
                        needed_subjects.add(s1)
                    if l.is_split and l.subject_2:
                        s2 = l.subject_2.strip()
                        if s2 in ktp_by_subject:
                            needed_subjects.add(s2)
                if needed_subjects:
                    day_overrides = await repo.get_daily_overrides(date_str, class_name=cls_name)
                    dist_start = min("2026-09-01", date_str)
                    dist_end = max("2027-05-26", date_str)
                    for subj_name in needed_subjects:
                        dist = await asyncio.to_thread(
                            distribute_ktp_topics,
                            cls_name,
                            subj_name,
                            ktp_by_subject[subj_name],
                            master,
                            start_date=dist_start,
                            end_date=dist_end,
                            daily_overrides=day_overrides,
                        )
                        for entry in dist.get("scheduled") or ():
                            if entry.get("date") == date_str:
                                slot_num = int(entry["global_slot"])
                                if slot_num not in ktp_slot_map:
                                    ktp_slot_map[slot_num] = {
                                        "topic": str(entry.get("topic") or ""),
                                        "topic_part": str(entry.get("hour_part") or ""),
                                        "homework": str(entry.get("homework") or ""),
                                    }

        days_out = []
        for d in range(5):
            if eff_wd == d and eff_lessons is not None:
                d_les = [l for l in eff_lessons if l.class_name == cls_name]
                bmap = eff_bells or (mon_bells if d == 0 else reg_bells)
            else:
                d_les = [l for l in master if l.day == d]
                bmap = mon_bells if d == 0 else reg_bells
            d_les.sort(key=lambda l: l.global_slot)
            items = []
            for l in d_les:
                b = bmap.get(l.global_slot)
                item: dict[str, Any] = {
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
                if eff_wd == d and l.global_slot in ktp_slot_map:
                    item.update(ktp_slot_map[l.global_slot])
                items.append(item)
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
                shortened = await repo.get_shortened_day(date_str)
                resolved_bells, _ = await repo.resolve_bells_for_date(date_str, eff_wd, shortened)
                eff_lessons, eff_bells, _ = await get_effective_day_schedule(
                    repo,
                    date_str,
                    shortened=shortened,
                    bells_map=resolved_bells,
                )
            except ValueError:
                date_str = ""
                eff_wd = None

        master = await repo.get_master_schedule(teacher_name=t_name)
        mon_bells, _ = await repo.resolve_bells_for_date(None, 0, None)
        reg_bells, _ = await repo.resolve_bells_for_date(None, 1, None)
        days_out = []
        total = 0
        for d in range(5):
            if eff_wd == d and eff_lessons is not None:
                d_les = [l for l in eff_lessons if l.teacher_1 == t_name or l.teacher_2 == t_name]
                bmap = eff_bells or (mon_bells if d == 0 else reg_bells)
            else:
                d_les = [l for l in master if l.day == d]
                bmap = mon_bells if d == 0 else reg_bells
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
                        "global_slot": l.global_slot,
                        "shift": shift,
                        "time": b.time_range if b else f"слот {l.global_slot}",
                        "class_name": l.class_name,
                        "subject": l.subject if is_g1 else (l.subject_2 or l.subject),
                        "room": l.room_1 if is_g1 else (l.room_2 or l.room_1),
                        "room_1": l.room_1,
                        "room_2": (l.room_2 or "") if l.is_split else "",
                        "is_split": l.is_split,
                        "group": (1 if is_g1 else 2) if l.is_split else None,
                        "is_substituted": l.is_substituted,
                    }
                )
            days_out.append({"day": d, "name": DAY_NAMES_RU[d], "short": DAY_SHORT_RU[d], "lessons": items})

        return web.json_response(
            {
                "teacher": {"name": t_obj.name, "home_room": t_obj.home_room, "subjects": t_obj.subjects},
                "total_hours": total,
                "date": date_str or None,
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
                date_str = parse_date_str(date_str).isoformat()
                shortened = await repo.get_shortened_day(date_str)
                resolved_bells, _ = await repo.resolve_bells_for_date(date_str, eff_wd, shortened)
                eff_lessons, eff_bells, _ = await get_effective_day_schedule(
                    repo,
                    date_str,
                    shortened=shortened,
                    bells_map=resolved_bells,
                )
            except ValueError:
                date_str = ""
                eff_wd = None

        all_classes = await repo.get_classes()
        shift_classes = sorted([c for c in all_classes if c.shift == shift], key=lambda c: (c.grade, c.name))
        grades = sorted({c.grade for c in shift_classes})
        target_classes = [c for c in shift_classes if c.grade == grade] if grade > 0 else shift_classes

        master = await repo.get_master_schedule()
        mon_bells, _ = await repo.resolve_bells_for_date(None, 0, None)
        reg_bells, _ = await repo.resolve_bells_for_date(None, 1, None)
        slot_range = range(1, 9) if shift == 1 else range(7, 14)
        day_indices = [0, 1, 2, 3, 4] if day == -1 else [day]

        days_out = []
        for d_idx in day_indices:
            if eff_wd == d_idx and eff_lessons is not None:
                d_les = eff_lessons
                bmap = eff_bells or (mon_bells if d_idx == 0 else reg_bells)
            else:
                d_les = [l for l in master if l.day == d_idx]
                bmap = mon_bells if d_idx == 0 else reg_bells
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
                "date": date_str or None,
                "effective_day": eff_wd,
                "grades": grades,
                "classes": [{"name": c.name, "grade": c.grade, "shift": c.shift} for c in target_classes],
                "days": days_out,
            }
        )

    async def handle_export_school_xlsx(_: web.Request) -> web.Response:
        xlsx_bytes = await _build_school_xlsx(repo)
        if xlsx_bytes is None:
            return web.json_response({"error": "Расписание еще не составлено"}, status=404)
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
        xlsx_bytes = await _build_school_xlsx(repo)
        if xlsx_bytes is None:
            return web.json_response({"error": "Расписание еще не составлено"}, status=404)
        await tg_bot.send_document(
            user_info["user_id"],
            BufferedInputFile(xlsx_bytes, filename="raspisanie_vsey_shkoly.xlsx"),
            caption="📊 Общее расписание всей школы (1 смена, 2 смена, по параллелям, учителя, кабинеты, столовая, звонки).",
        )
        return web.json_response({"ok": True})

    async def handle_export_day_xlsx(request: web.Request) -> web.Response:
        raw_date = request.query.get("date", "").strip()
        date_str = raw_date or get_next_school_dates(1)[0]
        try:
            date_str = parse_date_str(date_str).isoformat()
            xlsx_bytes = await _build_day_xlsx(repo, date_str)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.Response(
            body=xlsx_bytes,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="raspisanie_na_{date_str}.xlsx"',
                "Cache-Control": "no-store",
            },
        )

    async def handle_export_day_to_chat(request: web.Request) -> web.Response:
        user_info = await _resolve_request_user(request)
        if not user_info.get("authenticated") or not user_info.get("user_id"):
            return web.json_response({"error": "Требуется авторизация через Telegram"}, status=401)
        tg_bot = app.get(BOT_KEY)
        if tg_bot is None:
            return web.json_response({"error": "Бот недоступен для отправки в чат"}, status=503)
        try:
            payload = await _read_json_object(request, allow_empty=True)
            raw_date = payload.get("date") or payload.get("date_str")
            if raw_date is None:
                date_str = get_next_school_dates(1)[0]
            elif isinstance(raw_date, str):
                date_str = raw_date.strip() or get_next_school_dates(1)[0]
            else:
                raise ValueError("Некорректная дата")
            date_str = parse_date_str(date_str).isoformat()
            xlsx_bytes = await _build_day_xlsx(repo, date_str)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        fname = f"raspisanie_na_{date_str}.xlsx"
        await tg_bot.send_document(
            user_info["user_id"],
            BufferedInputFile(xlsx_bytes, filename=fname),
            caption=f"📊 Расписание на {date_str} (1 смена, 2 смена, изменения).",
        )
        return web.json_response({"ok": True, "date": date_str, "filename": fname})

    async def _build_schedule_pdf_payload(
        *,
        shift_raw: Any,
        class_name_raw: Any,
    ) -> tuple[bytes, str, str] | web.Response:
        class_name = str(class_name_raw).strip() if class_name_raw is not None else ""
        class_name_opt = class_name or None
        shift_val: int | None = None
        if shift_raw is not None and str(shift_raw).strip() != "":
            shift_val = _parse_int_in_range(shift_raw, 1, 2)
            if shift_val is None:
                return web.json_response({"error": "Некорректная смена (ожидается 1 или 2)"}, status=400)

        lessons = await repo.get_master_schedule()
        if not lessons:
            return web.json_response({"error": "Расписание еще не составлено"}, status=404)
        classes = await repo.get_classes()
        if class_name_opt is not None and not any(c.name == class_name_opt for c in classes):
            return web.json_response({"error": f"Класс «{class_name_opt}» не найден"}, status=404)

        pdf_bytes = await asyncio.to_thread(
            export_schedule_pdf,
            lessons,
            classes,
            shift=shift_val,
            class_name=class_name_opt,
        )
        fname = _schedule_pdf_filename(shift=shift_val, class_name=class_name_opt)
        if class_name_opt:
            caption = f"📄 Расписание класса {class_name_opt} (PDF)."
        elif shift_val in (1, 2):
            caption = f"📄 Расписание {shift_val}-й смены (PDF)."
        else:
            caption = "📄 Общее расписание школы (PDF)."
        return pdf_bytes, fname, caption

    async def handle_export_schedule_pdf(request: web.Request) -> web.Response:
        user_info = await _resolve_request_user(request)
        if not user_info.get("authenticated") or not user_info.get("user_id"):
            return web.json_response({"error": "Требуется авторизация через Telegram"}, status=401)
        res = await _build_schedule_pdf_payload(
            shift_raw=request.query.get("shift"),
            class_name_raw=request.query.get("class_name"),
        )
        if isinstance(res, web.Response):
            return res
        pdf_bytes, fname, _ = res
        return web.Response(
            body=pdf_bytes,
            content_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{fname}"',
                "Cache-Control": "no-store",
            },
        )

    async def handle_export_day_pdf(request: web.Request) -> web.Response:
        user_info = await _resolve_request_user(request)
        if not user_info.get("authenticated") or not user_info.get("user_id"):
            return web.json_response({"error": "Требуется авторизация через Telegram"}, status=401)
        raw_date = request.query.get("date", "").strip()
        date_str = raw_date or get_next_school_dates(1)[0]
        try:
            date_str = parse_date_str(date_str).isoformat()
            pdf_bytes = await _build_day_pdf(repo, date_str)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        fname = f"raspisanie_na_{date_str}.pdf"
        return web.Response(
            body=pdf_bytes,
            content_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{fname}"',
                "Cache-Control": "no-store",
            },
        )

    async def handle_export_send_pdf(request: web.Request) -> web.Response:
        user_info = await _resolve_request_user(request)
        if not user_info.get("authenticated") or not user_info.get("user_id"):
            return web.json_response({"error": "Требуется авторизация через Telegram"}, status=401)
        tg_bot = app.get(BOT_KEY)
        if tg_bot is None:
            return web.json_response({"error": "Бот недоступен для отправки в чат"}, status=503)
        try:
            payload = await _read_json_object(request, allow_empty=True)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

        mode = str(payload.get("mode") or "schedule").strip().lower()
        if mode == "day":
            raw_date = payload.get("date") if payload.get("date") is not None else payload.get("date_str")
            if raw_date is None:
                date_str = get_next_school_dates(1)[0]
            elif isinstance(raw_date, str):
                date_str = raw_date.strip() or get_next_school_dates(1)[0]
            else:
                return web.json_response({"error": "Некорректная дата"}, status=400)
            try:
                date_str = parse_date_str(date_str).isoformat()
                pdf_bytes = await _build_day_pdf(repo, date_str)
            except ValueError as exc:
                return web.json_response({"error": str(exc)}, status=400)
            fname = f"raspisanie_na_{date_str}.pdf"
            caption = f"📄 Оперативное расписание на {date_str} (PDF)."
        elif mode == "schedule":
            res = await _build_schedule_pdf_payload(
                shift_raw=payload.get("shift"),
                class_name_raw=payload.get("class_name"),
            )
            if isinstance(res, web.Response):
                return res
            pdf_bytes, fname, caption = res
        else:
            return web.json_response({"error": "Некорректный mode (ожидается schedule или day)"}, status=400)

        await tg_bot.send_document(
            user_info["user_id"],
            BufferedInputFile(pdf_bytes, filename=fname),
            caption=caption,
        )
        return web.json_response({"ok": True, "mode": mode, "filename": fname})

    async def handle_bells(request: web.Request) -> web.Response:
        date_str = request.query.get("date", "").strip()
        shortened = await repo.get_shortened_day(date_str) if date_str else None
        canteen = await repo.get_canteen_schedule()
        presets = await repo.get_bell_presets()
        defaults = await repo.get_default_bell_preset_ids()
        daily_presets = await repo.list_daily_bell_presets()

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

        payload: dict[str, Any] = {
            "monday": serialize_bells(get_day_bells(0)),
            "regular": serialize_bells(get_day_bells(1)),
            "shortened": shortened.model_dump() if shortened else None,
            "shortened_bells": sh_list,
            "canteen": [c.model_dump() for c in canteen],
            "calendar": get_school1_calendar_payload(date_str or None),
            "official_canteen": OFFICIAL_SCHOOL1_CANTEEN_2026_2027,
            "presets": [p.model_dump() for p in presets],
            "defaults": defaults,
            "daily_presets": daily_presets,
        }
        if date_str:
            try:
                wd = date_to_weekday(date_str)
            except ValueError as exc:
                logger.debug("Fallback weekday for /api/bells?date=%s: %s", date_str, exc)
                wd = 1
            active_map, active_preset_id = await repo.resolve_bells_for_date(date_str, wd, shortened)
            payload["active_preset_id"] = active_preset_id
            payload["active_bells"] = serialize_bells(active_map)

        return web.json_response(payload)

    async def handle_admin_bells_preset(request: web.Request) -> web.Response:
        await _require_admin(request)
        try:
            payload = await _read_json_object(request)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

        builtin_ids = {b["id"] for b in get_builtin_bell_presets()}
        raw_id = str(payload.get("id") or "").strip()
        if not raw_id or raw_id.startswith("builtin_") or raw_id in builtin_ids:
            preset_id = f"custom_{uuid.uuid4().hex[:8]}"
        else:
            preset_id = raw_id

        mode = str(payload.get("mode") or "").strip().lower()
        name = str(payload.get("name") or "").strip()
        description = str(payload.get("description") or "").strip()

        slots: list[BellPresetSlot] = []
        if mode == "generate":
            lesson_minutes = _parse_int_in_range(payload.get("lesson_minutes", 40), 10, 90)
            break_minutes = _parse_int_in_range(payload.get("break_minutes", 10), 0, 60)
            if lesson_minutes is None or break_minutes is None:
                return web.json_response(
                    {"error": "Некорректная длительность урока (10..90) или перемены (0..60)"},
                    status=400,
                )
            start_hhmm = str(payload.get("start_hhmm") or "08:00").strip()
            shift2_start_hhmm = str(payload.get("shift2_start_hhmm") or "13:10").strip()
            include_slot0 = bool(payload.get("include_slot0", False))
            if not name:
                name = f"Звонки ({lesson_minutes} мин)"
            built = build_custom_bells(
                lesson_minutes=lesson_minutes,
                break_minutes=break_minutes,
                start_hhmm=start_hhmm,
                shift2_start_hhmm=shift2_start_hhmm,
                include_slot0=include_slot0,
            )
            slots = [
                BellPresetSlot(
                    global_slot=s.global_slot,
                    start=s.start,
                    end=s.end,
                    shift1_lesson=s.shift1_lesson,
                    shift2_lesson=s.shift2_lesson,
                    note=s.note,
                )
                for s in built
            ]
        else:
            if not name:
                return web.json_response({"error": "Укажите название шаблона звонков"}, status=400)
            raw_slots = payload.get("slots")
            if not isinstance(raw_slots, list) or not raw_slots:
                return web.json_response({"error": "Передайте непустой список slots или mode='generate'"}, status=400)
            for item in raw_slots:
                if not isinstance(item, dict):
                    return web.json_response({"error": "Каждый слот должен быть объектом"}, status=400)
                g_slot = _parse_int_in_range(item.get("global_slot"), 0, 15)
                start_s = str(item.get("start") or "").strip()
                end_s = str(item.get("end") or "").strip()
                if g_slot is None or not start_s or not end_s:
                    return web.json_response(
                        {"error": "Каждый слот должен содержать global_slot (0..15), start и end"},
                        status=400,
                    )
                s1_raw = item.get("shift1_lesson")
                s2_raw = item.get("shift2_lesson")
                try:
                    s1_val = int(s1_raw) if s1_raw is not None and str(s1_raw).strip() != "" else None
                    s2_val = int(s2_raw) if s2_raw is not None and str(s2_raw).strip() != "" else None
                except (TypeError, ValueError):
                    return web.json_response({"error": "Номера уроков shift1_lesson/shift2_lesson должны быть числами"}, status=400)
                slots.append(
                    BellPresetSlot(
                        global_slot=g_slot,
                        start=start_s,
                        end=end_s,
                        shift1_lesson=s1_val,
                        shift2_lesson=s2_val,
                        note=str(item.get("note") or "").strip(),
                    )
                )

        preset = BellPreset(
            id=preset_id,
            name=name,
            description=description,
            is_builtin=False,
            slots=slots,
        )
        saved = await repo.save_bell_preset(preset)
        return web.json_response({"ok": True, "preset": saved.model_dump()})

    async def handle_admin_bells_preset_delete(request: web.Request) -> web.Response:
        await _require_admin(request)
        try:
            payload = await _read_json_object(request)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        preset_id = str(payload.get("id") or payload.get("preset_id") or "").strip()
        if not preset_id:
            return web.json_response({"error": "Укажите id шаблона"}, status=400)
        deleted = await repo.delete_bell_preset(preset_id)
        if not deleted:
            return web.json_response({"error": "Встроенный шаблон нельзя удалить или шаблон не найден"}, status=400)
        return web.json_response({"ok": True, "id": preset_id})

    async def handle_admin_bells_default(request: web.Request) -> web.Response:
        await _require_admin(request)
        try:
            payload = await _read_json_object(request)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        kind = str(payload.get("kind") or "").strip()
        preset_id = str(payload.get("preset_id") or "").strip()
        if kind not in ("mon", "regular"):
            return web.json_response({"error": "Некорректный kind (ожидается 'mon' или 'regular')"}, status=400)
        if not preset_id:
            return web.json_response({"error": "Укажите preset_id"}, status=400)
        if await repo.get_bell_preset(preset_id) is None:
            return web.json_response({"error": f"Шаблон звонков «{preset_id}» не найден"}, status=400)
        defaults = await repo.set_default_bell_preset(kind, preset_id)
        return web.json_response({"ok": True, "defaults": defaults})

    async def handle_admin_bells_date(request: web.Request) -> web.Response:
        await _require_admin(request)
        try:
            payload = await _read_json_object(request)
            raw_date = payload.get("date") if payload.get("date") is not None else payload.get("date_str")
            date_str = parse_date_str(str(raw_date or "")).isoformat()
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return web.json_response({"error": f"Некорректные данные: {exc}"}, status=400)
        raw_pid = payload.get("preset_id")
        preset_id = str(raw_pid).strip() if raw_pid is not None else ""
        if preset_id and await repo.get_bell_preset(preset_id) is None:
            return web.json_response({"error": f"Шаблон звонков «{preset_id}» не найден"}, status=400)
        await repo.set_daily_bell_preset(date_str, preset_id or None)
        return web.json_response({"ok": True, "date": date_str, "preset_id": preset_id or None})

    async def handle_substitutions(request: web.Request) -> web.Response:
        date_str = request.query.get("date", "").strip() or get_next_school_dates(1)[0]
        absent = await repo.get_absent_teachers(date_str)
        planned_absences = await repo.list_planned_absences(on_date=date_str)
        overrides = await repo.get_daily_overrides(date_str)
        shortened = await repo.get_shortened_day(date_str)
        try:
            lessons, _, _ = await get_effective_day_schedule(
                repo,
                date_str,
                overrides=overrides,
                shortened=shortened,
            )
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
                    "global_slot": ov.global_slot,
                    "local_slot": global_to_shift_lesson(ov.global_slot, shift),
                    "action": ov.action,
                    "subject": ov.subject,
                    "subject_2": ov.subject_2,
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
                "planned_absences": [pa.model_dump() for pa in planned_absences],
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
        direct_absent = set(await repo.get_direct_absent_teachers(date_str))
        planned_warning: str | None = None
        if t_name in direct_absent:
            await repo.remove_teacher_absence(date_str, t_name)
            after_absent = set(await repo.get_absent_teachers(date_str))
            if t_name in after_absent:
                planned_list = await repo.list_planned_absences(teacher_name=t_name, on_date=date_str)
                reasons = "; ".join(f"{pa.reason} ({pa.date_from}..{pa.date_to})" for pa in planned_list)
                detail = f": {reasons}" if reasons else ""
                planned_warning = (
                    f"{t_name}: прямая отметка снята, но учитель остаётся отсутствующим из-за планового отсутствия{detail}."
                )
        else:
            current_absent = set(await repo.get_absent_teachers(date_str))
            if t_name in current_absent:
                planned_list = await repo.list_planned_absences(teacher_name=t_name, on_date=date_str)
                reasons = "; ".join(f"{pa.reason} ({pa.date_from}..{pa.date_to})" for pa in planned_list)
                detail = f": {reasons}" if reasons else ""
                planned_warning = (
                    f"{t_name} отсутствует по плановому отсутствию{detail}. Удалите отпуск в разделе «Уч. год → Учителя»."
                )
            else:
                await repo.add_teacher_absence(date_str, t_name)
        return web.json_response(
            {
                "ok": True,
                "absent_teachers": await repo.get_absent_teachers(date_str),
                "planned_warning": planned_warning,
            }
        )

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
        try:
            payload = await _read_json_object(request)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        date_str = str(payload.get("date_str") or payload.get("date") or "").strip()
        if not date_str:
            return web.json_response({"error": "Missing date_str"}, status=400)
        try:
            date_str = parse_date_str(date_str).isoformat()
        except ValueError as exc:
            return web.json_response({"error": f"Некорректная дата: {exc}"}, status=400)
        scope = str(payload.get("scope") or "all").strip().lower()
        if scope not in {"all", "overrides", "shortened"}:
            return web.json_response({"error": "Некорректный scope (допустимо: all, overrides, shortened)"}, status=400)
        if scope == "overrides":
            await repo.clear_daily_overrides_only(date_str)
        elif scope == "shortened":
            await repo.clear_shortened_day(date_str)
        else:
            await repo.clear_day_all(date_str)
        return web.json_response({"ok": True, "date": date_str, "scope": scope})

    async def handle_admin_day_build(request: web.Request) -> web.Response:
        await _require_admin(request)
        try:
            payload = await _read_json_object(request)
            forbidden_subs, cancel_slots, pinned_subs = _parse_day_build_options(payload)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        date_str = str(payload.get("date_str") or payload.get("date") or "").strip()
        if not date_str:
            return web.json_response({"ok": False, "error": "Missing date_str"}, status=400)
        try:
            wd = date_to_weekday(date_str)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

        master_day = await repo.get_master_schedule(day=wd)
        if not master_day:
            return web.json_response({"ok": False, "error": "Основное расписание на этот день пустое"}, status=400)

        absent = set(await repo.get_absent_teachers(date_str))
        classes = await repo.get_classes()
        rooms = await repo.get_rooms()
        teachers = await repo.get_teachers()

        plan = await asyncio.to_thread(
            build_day_schedule,
            date_str,
            master_day,
            absent,
            classes,
            rooms,
            teachers,
            forbidden_substitutes=forbidden_subs,
            cancel_slots=cancel_slots,
            pinned_substitutes=pinned_subs,
        )
        if not plan.success:
            return web.json_response({"ok": False, "errors": plan.errors, "error": "; ".join(plan.errors)}, status=400)

        await repo.clear_daily_overrides_only(date_str)
        if plan.overrides:
            await repo.save_daily_overrides_batch(plan.overrides)

        return web.json_response(
            {
                "ok": True,
                "date": date_str,
                "absent_teachers": sorted(absent),
                "applied": len(plan.overrides),
                "stats": plan.stats,
                "notes": plan.notes,
            }
        )

    async def handle_admin_day_override_delete(request: web.Request) -> web.Response:
        await _require_admin(request)
        try:
            payload = await _read_json_object(request)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        raw_date = payload.get("date_str") or payload.get("date")
        if raw_date is None:
            date_str = get_next_school_dates(1)[0]
        elif isinstance(raw_date, str):
            date_str = raw_date.strip() or get_next_school_dates(1)[0]
        else:
            return web.json_response({"error": "Некорректная дата"}, status=400)
        try:
            date_str = parse_date_str(date_str).isoformat()
        except ValueError as exc:
            return web.json_response({"error": f"Некорректная дата: {exc}"}, status=400)
        raw_cls = payload.get("class_name")
        if not isinstance(raw_cls, str) or not raw_cls.strip():
            return web.json_response({"error": "Укажите название класса (class_name)"}, status=400)
        class_name = raw_cls.strip()
        global_slot = _parse_int_in_range(payload.get("global_slot"), 1, 13)
        if global_slot is None:
            return web.json_response({"error": "global_slot должен быть целым числом от 1 до 13"}, status=400)
        await repo.delete_daily_override(date_str, class_name, global_slot)
        return web.json_response({"ok": True, "date": date_str, "class_name": class_name, "global_slot": global_slot})

    # ------------------------------------------------------------------
    # Admin: «Учебный год» (Dictionaries, Excel preview/save, Solve)
    # ------------------------------------------------------------------
    async def _build_template_bytes(mode: str) -> tuple[bytes, str, str]:
        mode_norm = mode.strip().lower()
        if mode_norm == "empty":
            return (
                await asyncio.to_thread(generate_template_workbook, prefilled=False),
                "shablon_empty.xlsx",
                "📄 Пустой Excel-шаблон для заполнения.",
            )
        if mode_norm == "school1":
            school1_path = Path(__file__).resolve().parents[2] / "data" / "shablon_school1_2026_2027_real.xlsx"
            if school1_path.exists():
                return (
                    await asyncio.to_thread(school1_path.read_bytes),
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
                    await asyncio.to_thread(
                        generate_template_workbook,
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
            await asyncio.to_thread(generate_template_workbook, prefilled=True),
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
        master_count = await repo.count_master_lessons()
        settings = await repo.get_settings()
        val = validate_school_data(classes, rooms, teachers, curriculum)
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
                    "master_lessons": master_count,
                },
                "validation": {
                    "is_valid": val.is_valid,
                    "errors": val.errors,
                    "warnings": val.warnings,
                    "ready_steps": {
                        "classes": bool(classes),
                        "rooms": bool(rooms),
                        "teachers": bool(teachers),
                        "curriculum": bool(curriculum),
                        "valid": val.is_valid and bool(classes and rooms and teachers and curriculum),
                        "generated": master_count > 0,
                    },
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
            raw_unavail_days = payload.get("unavailable_days")
            if isinstance(raw_unavail_days, str):
                unavail_days = [int(x.strip()) for x in raw_unavail_days.replace(";", ",").split(",") if x.strip()]
            elif isinstance(raw_unavail_days, list):
                unavail_days = [int(x) for x in raw_unavail_days if str(x).strip() != ""]
            else:
                unavail_days = []
            raw_unavail_slots = payload.get("unavailable_slots")
            if isinstance(raw_unavail_slots, str):
                unavail_slots = [s.strip() for s in raw_unavail_slots.replace(";", ",").split(",") if s.strip()]
            elif isinstance(raw_unavail_slots, list):
                unavail_slots = [str(s).strip() for s in raw_unavail_slots if str(s).strip()]
            else:
                unavail_slots = []
            t = Teacher(
                name=name,
                subjects=subjs,
                home_room=str(payload.get("home_room") or "").strip() or None,
                max_hours_per_day=int(payload.get("max_hours_per_day") or 7),
                max_hours_per_week=max_wk_val,
                homeroom_class=str(payload.get("homeroom_class") or "").strip() or None,
                preferred_day_off=pref_off_val,
                preferred_light_days=payload.get("preferred_light_days") or [],
                unavailable_days=unavail_days,
                unavailable_slots=unavail_slots,
                preferred_shift=pref_shift_val,
            )
            old_name = str(payload.get("old_name") or "").strip() or None
            await repo.upsert_teacher(t, old_name=old_name)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response({"ok": True, "teacher": t.model_dump()})

    async def handle_admin_teacher_absences_get(request: web.Request) -> web.Response:
        await _require_admin(request)
        teacher_name = request.query.get("teacher_name", "").strip() or None
        raw_date = request.query.get("on_date", "").strip()
        on_date: str | None = None
        if raw_date:
            try:
                on_date = parse_date_str(raw_date).isoformat()
            except ValueError as exc:
                return web.json_response({"error": str(exc)}, status=400)
        items = await repo.list_planned_absences(teacher_name=teacher_name, on_date=on_date)
        return web.json_response({"items": [pa.model_dump() for pa in items]})

    async def handle_admin_teacher_absences_post(request: web.Request) -> web.Response:
        await _require_admin(request)
        try:
            payload = await _read_json_object(request)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

        action = str(payload.get("action") or "add").strip().lower()
        if action == "delete":
            absence_id = _parse_int_in_range(payload.get("id"), 1, 10**9)
            if absence_id is None:
                return web.json_response({"error": "Некорректный id"}, status=400)
            await repo.delete_planned_absence(absence_id)
            return web.json_response({"ok": True, "id": absence_id})

        if action != "add":
            return web.json_response({"error": "Некорректное действие (ожидается add или delete)"}, status=400)

        teacher_name = str(payload.get("teacher_name") or "").strip()
        date_from = str(payload.get("date_from") or "").strip()
        date_to = str(payload.get("date_to") or date_from).strip()
        reason = str(payload.get("reason") or "Отпуск").strip() or "Отпуск"
        if not teacher_name:
            return web.json_response({"error": "Укажите ФИО учителя"}, status=400)
        try:
            pa = PlannedAbsence(
                teacher_name=teacher_name,
                date_from=date_from,
                date_to=date_to,
                reason=reason,
            )
            pa.id = await repo.add_planned_absence(pa)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response({"ok": True, "item": pa.model_dump()})

    async def handle_admin_teachers_google_form_script(request: web.Request) -> web.Response:
        await _require_admin(request)
        teachers = await repo.get_teachers()
        script_text = build_google_form_apps_script([t.name for t in teachers])
        return web.Response(
            body=script_text.encode("utf-8"),
            content_type="text/plain",
            charset="utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="google_form_teacher_rules.gs"',
                "Cache-Control": "no-store",
            },
        )

    async def handle_admin_teachers_import_rules_csv(request: web.Request) -> web.Response:
        await _require_admin(request)
        raw_bytes = b""
        if request.content_type.startswith("multipart/"):
            reader = await request.multipart()
            while True:
                part = await reader.next()
                if part is None:
                    break
                if part.name in ("file", "csv", "csv_file") or part.filename:
                    raw_bytes = await part.read()
                    break
            if not raw_bytes or not raw_bytes.strip():
                return web.json_response({"error": "Передайте непустой CSV-файл в поле file"}, status=400)
        else:
            try:
                payload = await _read_json_object(request)
            except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                return web.json_response({"error": f"Некорректный формат запроса: {exc}"}, status=400)
            csv_text = payload.get("csv_text")
            if not isinstance(csv_text, str) or not csv_text.strip():
                return web.json_response({"error": "Передайте csv_text или CSV-файл"}, status=400)
            raw_bytes = csv_text.encode("utf-8")

        existing_teachers = await repo.get_teachers()
        parsed = parse_teacher_rules_csv(raw_bytes, existing_teachers)
        for t in parsed["teachers"]:
            await repo.upsert_teacher(t)

        existing_pa = await repo.list_planned_absences()
        seen_pa = {(pa.teacher_name, pa.date_from, pa.date_to, pa.reason) for pa in existing_pa}
        added_pa = 0
        for pa in parsed["planned_absences"]:
            key = (pa.teacher_name, pa.date_from, pa.date_to, pa.reason)
            if key not in seen_pa:
                await repo.add_planned_absence(pa)
                seen_pa.add(key)
                added_pa += 1

        return web.json_response(
            {
                "ok": True,
                "updated_count": len(parsed["teachers"]),
                "updated_names": parsed["updated_names"],
                "planned_absences_added": added_pa,
                "planned_absences_total": len(parsed["planned_absences"]),
                "warnings": parsed["warnings"],
            }
        )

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
            item_id = int(payload["id"]) if payload.get("id") else None
            raw_mirror = payload.get("create_mirror")
            create_mirror = (
                raw_mirror.strip().lower() in {"1", "true", "yes", "on"}
                if isinstance(raw_mirror, str)
                else bool(raw_mirror)
            )
            is_split = bool(payload.get("is_split", False))
            subj_raw = str(payload.get("subject") or "").strip()
            subj2_raw = str(payload.get("subject_2") or "").strip()
            subject_2 = (subj2_raw or subj_raw or None) if is_split else None
            item = CurriculumItem(
                id=item_id,
                class_name=str(payload.get("class_name") or "").strip(),
                subject=subj_raw,
                hours_per_week=int(payload.get("hours_per_week") or 1),
                teacher_1=str(payload.get("teacher_1") or "").strip(),
                is_split=is_split,
                teacher_2=str(payload.get("teacher_2") or "").strip() or None,
                subject_2=subject_2,
                is_paired=bool(payload.get("is_paired", False)),
                max_per_day=int(payload.get("max_per_day") or 2),
                fixed_day=int(f_day_raw) if str(f_day_raw if f_day_raw is not None else "").strip() != "" else None,
                fixed_slot=int(f_slot_raw) if str(f_slot_raw if f_slot_raw is not None else "").strip() != "" else None,
                required_room_1=str(payload.get("required_room_1") or "").strip() or None,
                required_room_2=str(payload.get("required_room_2") or "").strip() or None,
            )
            saved_id = await repo.upsert_curriculum_item(item)
            item.id = saved_id
            resp_payload: dict[str, Any] = {"ok": True, "item": item.model_dump()}
            if (
                item_id is None
                and create_mirror
                and item.is_split
                and item.teacher_2
                and item.subject_2
                and item.subject_2 != item.subject
            ):
                mirror_item = CurriculumItem(
                    id=None,
                    class_name=item.class_name,
                    subject=item.subject_2,
                    hours_per_week=item.hours_per_week,
                    teacher_1=item.teacher_2,
                    is_split=True,
                    teacher_2=item.teacher_1,
                    subject_2=item.subject,
                    is_paired=item.is_paired,
                    max_per_day=item.max_per_day,
                    fixed_day=item.fixed_day,
                    fixed_slot=item.fixed_slot,
                    required_room_1=item.required_room_2,
                    required_room_2=item.required_room_1,
                )
                mirror_id = await repo.upsert_curriculum_item(mirror_item)
                mirror_item.id = mirror_id
                resp_payload["mirror_item"] = mirror_item.model_dump()
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response(resp_payload)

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

        parsed = await asyncio.to_thread(parse_excel_upload, raw_bytes)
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
        payload = await _read_json_object(request, allow_empty=True)
        preserve_days = bool(payload.get("preserve_days", False))
        preview = bool(payload.get("preview", False))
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
        if not preview:
            await repo.save_master_schedule(res.lessons, res.canteen_assignments)
            return web.json_response(
                {
                    "ok": True,
                    "metrics": res.metrics.model_dump() if res.metrics else None,
                    "warnings": res.warnings,
                }
            )

        draft_id = uuid.uuid4().hex[:12]
        drafts = app[YEAR_DRAFTS_KEY]
        while len(drafts) >= 3:
            oldest_key = next(iter(drafts))
            drafts.pop(oldest_key, None)
        drafts[draft_id] = {
            "lessons": res.lessons,
            "canteen_assignments": res.canteen_assignments,
            "metrics": res.metrics,
            "warnings": res.warnings,
        }

        ordered_classes = sorted(classes, key=lambda c: (c.grade, c.name))
        cls_shift_map = {c.name: c.shift for c in ordered_classes}
        summary_by_class: dict[str, dict[str, list[dict[str, Any]]]] = {
            c.name: {str(d): [] for d in range(5)} for c in ordered_classes
        }
        for les in sorted(res.lessons, key=lambda x: (x.class_name, x.day, x.global_slot)):
            bucket = summary_by_class.setdefault(les.class_name, {str(d): [] for d in range(5)})
            c_shift = cls_shift_map.get(les.class_name, 1)
            bucket[str(les.day)].append(
                {
                    "global_slot": les.global_slot,
                    "local_slot": global_to_shift_lesson(les.global_slot, c_shift),
                    "subject": les.subject,
                    "subject_2": les.subject_2,
                    "teacher_1": les.teacher_1,
                    "teacher_2": les.teacher_2,
                    "room_1": les.room_1,
                    "room_2": les.room_2,
                    "is_split": les.is_split,
                }
            )

        return web.json_response(
            {
                "ok": True,
                "preview": True,
                "draft_id": draft_id,
                "metrics": res.metrics.model_dump() if res.metrics else None,
                "warnings": res.warnings,
                "classes": [c.name for c in ordered_classes],
                "summary_by_class": summary_by_class,
            }
        )

    async def handle_admin_year_generate_apply(request: web.Request) -> web.Response:
        await _require_admin(request)
        try:
            payload = await _read_json_object(request)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        draft_id = str(payload.get("draft_id") or "").strip()
        if not draft_id:
            return web.json_response({"error": "Укажите draft_id"}, status=400)
        draft = app[YEAR_DRAFTS_KEY].pop(draft_id, None)
        if not draft:
            return web.json_response({"error": "Черновик расписания не найден или устарел"}, status=404)
        await repo.save_master_schedule(draft["lessons"], draft["canteen_assignments"])
        return web.json_response(
            {
                "ok": True,
                "metrics": draft["metrics"].model_dump() if draft["metrics"] else None,
                "warnings": draft["warnings"],
            }
        )

    async def handle_admin_year_generate_discard(request: web.Request) -> web.Response:
        await _require_admin(request)
        try:
            payload = await _read_json_object(request, allow_empty=True)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        draft_id = str(payload.get("draft_id") or "").strip()
        if draft_id:
            app[YEAR_DRAFTS_KEY].pop(draft_id, None)
        return web.json_response({"ok": True})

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
        planned_absences = await repo.list_planned_absences(on_date=date_str)
        overrides = await repo.get_daily_overrides(date_str)
        shortened = await repo.get_shortened_day(date_str)
        resolved_bells, _ = await repo.resolve_bells_for_date(date_str, wd, shortened)
        lessons, bells, shortened = await get_effective_day_schedule(
            repo,
            date_str,
            overrides=overrides,
            shortened=shortened,
            bells_map=resolved_bells,
        )
        day_activity = await repo.list_dates_with_day_activity()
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
                "planned_absences": [pa.model_dump() for pa in planned_absences],
                "shortened": shortened.model_dump() if shortened else None,
                "overrides_count": len(overrides),
                "day_activity": day_activity,
                "calendar_meta": {
                    "periods": list(SCHOOL1_CALENDAR_2026_2027_PERIODS),
                    "compensation_days": get_school1_calendar_payload()["compensation_days"],
                },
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
        try:
            payload = await _read_json_object(request)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        date_str = str(payload.get("date_str") or payload.get("date") or "").strip()
        if not date_str:
            return web.json_response({"error": "Missing date_str"}, status=400)
        try:
            date_str = parse_date_str(date_str).isoformat()
            date_to_weekday(date_str)
        except ValueError as exc:
            return web.json_response({"error": f"Некорректная дата: {exc}"}, status=400)

        raw_class_names = payload.get("class_names")
        if raw_class_names is not None and not isinstance(raw_class_names, list):
            return web.json_response({"error": "class_names должен быть списком"}, status=400)
        class_names = {str(c).strip() for c in (raw_class_names or []) if str(c).strip()}

        raw_absent = payload.get("absent_teachers")
        if raw_absent is not None and not isinstance(raw_absent, list):
            return web.json_response({"error": "absent_teachers должен быть списком"}, status=400)
        absent = set(await repo.get_absent_teachers(date_str)) | {
            str(t).strip() for t in (raw_absent or []) if str(t).strip()
        }

        raw_slots = payload.get("slots")
        if raw_slots is not None and not isinstance(raw_slots, list):
            return web.json_response({"error": "slots должен быть списком"}, status=400)
        explicit_slots = raw_slots or []

        parsed_slots: list[tuple[str, int, int | None]] = []
        if explicit_slots:
            for sp in explicit_slots:
                if not isinstance(sp, dict):
                    return web.json_response({"error": "Каждый элемент slots должен быть объектом"}, status=400)
                raw_cn = sp.get("class_name")
                if not isinstance(raw_cn, str) or not raw_cn.strip():
                    return web.json_response({"error": "Каждый элемент slots должен содержать class_name"}, status=400)
                g_slot = _parse_int_in_range(sp.get("global_slot"), 1, 13)
                if g_slot is None:
                    return web.json_response({"error": "global_slot должен быть целым числом от 1 до 13"}, status=400)
                raw_grp = sp.get("group")
                grp: int | None = None
                if raw_grp is not None and raw_grp != "":
                    grp = _parse_int_in_range(raw_grp, 1, 2)
                    if grp is None:
                        return web.json_response({"error": "group должен быть 1 или 2"}, status=400)
                parsed_slots.append((raw_cn.strip(), g_slot, grp))

        lessons, _, _ = await get_effective_day_schedule(repo, date_str)
        rooms = await repo.get_rooms()

        if parsed_slots:
            by_key = {(l.class_name, l.global_slot): l for l in lessons}
            sim = [l.model_copy(deep=True) for l in lessons]
            ovs = []
            notes = []
            touched = set()
            for c_name, g_slot, grp in parsed_slots:
                les = by_key.get((c_name, g_slot))
                if not les:
                    continue
                touched.add(c_name)
                if les.is_split and grp in (1, 2):
                    ovs.append(build_cancel_override(date_str, les, reason=f"Оставлен без замены ({grp} гр.)", cancelled_group=grp))
                else:
                    ovs.append(build_cancel_override(date_str, les, reason="Оставлен без замены"))
                    sim = [x for x in sim if not (x.class_name == c_name and x.global_slot == g_slot)]
            for cn in sorted(touched):
                comp_ovs, comp_notes = compact_class_day(date_str, cn, sim, rooms)
                ovs.extend(comp_ovs)
                notes.extend(comp_notes)
        elif absent and class_names:
            ovs, notes = leave_classes_without_replacement(date_str, class_names, absent, lessons, rooms)
        elif absent:
            ovs, notes = leave_classes_without_replacement(date_str, set(), absent, lessons, rooms)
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
        teachers = await repo.get_teachers()
        ok, ovs, msgs = validate_and_build_swap(date_str, class_name, slot_a, slot_b, lessons, rooms, teachers=teachers)
        if not ok:
            return web.json_response({"error": "; ".join(msgs), "conflicts": msgs}, status=400)
        await repo.save_daily_overrides_batch(ovs)
        return web.json_response({"ok": True, "messages": msgs})

    async def handle_admin_free_rooms(request: web.Request) -> web.Response:
        await _require_admin(request)
        date_str = request.query.get("date", "").strip()
        day_raw = request.query.get("day", "").strip()
        if date_str:
            try:
                date_str = parse_date_str(date_str).isoformat()
                wd = date_to_weekday(date_str)
            except ValueError as exc:
                return web.json_response({"error": str(exc)}, status=400)
            day = _parse_int_in_range(day_raw, 0, 4) if day_raw else wd
            if day is None:
                return web.json_response({"error": "Некорректный день (ожидается 0..4)"}, status=400)
            lessons, _, _ = await get_effective_day_schedule(repo, date_str)
        else:
            day = _parse_int_in_range(day_raw, 0, 4)
            if day is None:
                return web.json_response({"error": "Укажите day (0..4) или date"}, status=400)
            lessons = await repo.get_master_schedule(day=day)

        slot = _parse_int_in_range(request.query.get("slot", ""), 1, 13)
        if slot is None:
            return web.json_response({"error": "Некорректный слот (ожидается 1..13)"}, status=400)

        subject = request.query.get("subject", "").strip()
        current_room = request.query.get("current_room", "").strip()
        exclude_room = request.query.get("exclude_room", "").strip()

        lessons_in_slot = [l for l in lessons if l.global_slot == slot]
        rooms = await repo.get_rooms()
        result = find_free_rooms_for_slot(
            lessons_in_slot,
            rooms,
            subject=subject,
            current_room=current_room,
            exclude_room=exclude_room,
        )
        return web.json_response({"ok": True, "day": day, "slot": slot, "date": date_str, **result})

    async def handle_admin_change_room(request: web.Request) -> web.Response:
        await _require_admin(request)
        try:
            payload = await _read_json_object(request)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

        scope = str(payload.get("scope") or "").strip().lower()
        if scope not in ("day", "master"):
            return web.json_response({"error": "Некорректный scope (ожидается 'day' или 'master')"}, status=400)
        class_name = str(payload.get("class_name") or "").strip()
        global_slot = _parse_int_in_range(payload.get("global_slot"), 1, 13)
        if not class_name or global_slot is None:
            return web.json_response({"error": "Укажите class_name и global_slot (1..13)"}, status=400)

        date_str = str(payload.get("date") or "").strip()
        if scope == "day":
            if not date_str:
                return web.json_response({"error": "Укажите дату (date) для смены кабинета на день"}, status=400)
            try:
                date_str = parse_date_str(date_str).isoformat()
                wd = date_to_weekday(date_str)
            except ValueError as exc:
                return web.json_response({"error": str(exc)}, status=400)
            day = wd
            lessons, _, _ = await get_effective_day_schedule(repo, date_str)
        else:
            day_val = _parse_int_in_range(payload.get("day"), 0, 4)
            if day_val is None:
                return web.json_response({"error": "Укажите день недели day (0..4)"}, status=400)
            day = day_val
            lessons = await repo.get_master_schedule(day=day)

        target = next((l for l in lessons if l.class_name == class_name and l.global_slot == global_slot), None)
        if target is None:
            return web.json_response(
                {"error": f"Урок класса {class_name} (слот {global_slot}) не найден"},
                status=400,
            )

        req_r1 = str(payload.get("new_room_1") or "").strip() if payload.get("new_room_1") is not None else ""
        req_r2 = str(payload.get("new_room_2") or "").strip() if payload.get("new_room_2") is not None else ""
        if not req_r1 and not (target.is_split and req_r2):
            return web.json_response({"error": "Укажите новый кабинет"}, status=400)

        final_r1 = req_r1 or target.room_1
        final_r2 = (req_r2 or target.room_2) if target.is_split else None

        rooms = await repo.get_rooms()
        rooms_by_num = {r.number: r for r in rooms}
        others_in_slot = [l for l in lessons if l.global_slot == global_slot and l.class_name != class_name]
        used_counts: dict[str, int] = {}
        for les in others_in_slot:
            if les.room_1:
                used_counts[les.room_1] = used_counts.get(les.room_1, 0) + 1
            if les.room_2:
                used_counts[les.room_2] = used_counts.get(les.room_2, 0) + 1

        if target.is_split and final_r1 and final_r2 and final_r1 == final_r2:
            return web.json_response(
                {"error": f"Для делённого урока 1-я и 2-я группы должны быть в разных кабинетах (каб. {final_r1})"},
                status=400,
            )

        requested_rooms: list[str] = []
        if req_r1:
            requested_rooms.append(req_r1)
        if target.is_split and req_r2:
            requested_rooms.append(req_r2)

        for r_num in requested_rooms:
            room_obj = rooms_by_num.get(r_num)
            if room_obj is None:
                return web.json_response({"error": f"Кабинет «{r_num}» не найден"}, status=400)
            if used_counts.get(r_num, 0) >= room_obj.capacity:
                occupants = sorted({l.class_name for l in others_in_slot if l.room_1 == r_num or l.room_2 == r_num})
                occ_str = ", ".join(occupants) if occupants else "другой класс"
                return web.json_response(
                    {"error": f"Кабинет {r_num} уже занят на этом уроке ({occ_str})"},
                    status=400,
                )

        if scope == "day":
            reason = str(payload.get("reason") or "").strip()
            ov = build_room_change_override(
                date_str,
                target,
                new_room_1=final_r1,
                new_room_2=final_r2,
                reason=reason,
            )
            await repo.save_daily_override(ov)
        else:
            updated = await repo.update_master_lesson_room(
                day,
                global_slot,
                class_name,
                room_1=final_r1,
                room_2=final_r2 if target.is_split else None,
            )
            if not updated:
                return web.json_response({"error": "Не удалось обновить кабинет в основном расписании"}, status=400)

        return web.json_response(
            {
                "ok": True,
                "scope": scope,
                "class_name": class_name,
                "day": day,
                "global_slot": global_slot,
                "room_1": final_r1,
                "room_2": final_r2,
            }
        )

    async def handle_admin_free_teachers(request: web.Request) -> web.Response:
        await _require_admin(request)
        date_str = request.query.get("date", "").strip()
        scope_q = request.query.get("scope", "").strip().lower()
        day_raw = request.query.get("day", "").strip()
        absent: list[str] = []
        if date_str and scope_q != "master":
            try:
                date_str = parse_date_str(date_str).isoformat()
                wd = date_to_weekday(date_str)
            except ValueError as exc:
                return web.json_response({"error": str(exc)}, status=400)
            day = _parse_int_in_range(day_raw, 0, 4) if day_raw else wd
            if day is None:
                return web.json_response({"error": "Некорректный день (ожидается 0..4)"}, status=400)
            lessons, _, _ = await get_effective_day_schedule(repo, date_str)
            absent = await repo.get_absent_teachers(date_str)
        else:
            date_str = ""
            day = _parse_int_in_range(day_raw, 0, 4)
            if day is None:
                return web.json_response({"error": "Укажите day (0..4) или date"}, status=400)
            lessons = await repo.get_master_schedule(day=day)

        slot = _parse_int_in_range(request.query.get("slot", ""), 1, 13)
        if slot is None:
            return web.json_response({"error": "Некорректный слот (ожидается 1..13)"}, status=400)

        subject = request.query.get("subject", "").strip()
        current_teacher = request.query.get("current_teacher", "").strip()
        exclude_teacher = request.query.get("exclude_teacher", "").strip()
        lessons_in_slot = [l for l in lessons if l.global_slot == slot]
        teachers = await repo.get_teachers()
        result = find_free_teachers_for_slot(
            lessons_in_slot,
            lessons,
            teachers,
            day=day,
            slot=slot,
            subject=subject,
            current_teacher=current_teacher,
            exclude_teacher=exclude_teacher,
            absent_teachers=absent,
        )
        return web.json_response({"ok": True, "day": day, "slot": slot, "date": date_str, **result})

    async def handle_admin_change_teacher(request: web.Request) -> web.Response:
        await _require_admin(request)
        try:
            payload = await _read_json_object(request)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

        scope = str(payload.get("scope") or "").strip().lower()
        if scope not in ("day", "master"):
            return web.json_response({"error": "Некорректный scope (ожидается 'day' или 'master')"}, status=400)
        class_name = str(payload.get("class_name") or "").strip()
        global_slot = _parse_int_in_range(payload.get("global_slot"), 1, 13)
        if not class_name or global_slot is None:
            return web.json_response({"error": "Укажите class_name и global_slot (1..13)"}, status=400)

        date_str = str(payload.get("date") or "").strip()
        absent_set: set[str] = set()
        existing_ov = None
        if scope == "day":
            if not date_str:
                return web.json_response({"error": "Укажите дату (date) для смены учителя на день"}, status=400)
            try:
                date_str = parse_date_str(date_str).isoformat()
                wd = date_to_weekday(date_str)
            except ValueError as exc:
                return web.json_response({"error": str(exc)}, status=400)
            day = wd
            lessons, _, _ = await get_effective_day_schedule(repo, date_str)
            absent_set = set(await repo.get_absent_teachers(date_str))
            existing_ovs = await repo.get_daily_overrides(date_str, class_name=class_name)
            existing_ov = next((o for o in existing_ovs if o.global_slot == global_slot), None)
        else:
            day_val = _parse_int_in_range(payload.get("day"), 0, 4)
            if day_val is None:
                return web.json_response({"error": "Укажите день недели day (0..4)"}, status=400)
            day = day_val
            lessons = await repo.get_master_schedule(day=day)

        target = next((l for l in lessons if l.class_name == class_name and l.global_slot == global_slot), None)
        if target is None:
            return web.json_response(
                {"error": f"Урок класса {class_name} (слот {global_slot}) не найден"},
                status=400,
            )

        group = _parse_int_in_range(payload.get("group"), 1, 2) or 1
        req_t1 = str(payload.get("new_teacher_1") or "").strip() if payload.get("new_teacher_1") is not None else ""
        req_t2 = str(payload.get("new_teacher_2") or "").strip() if payload.get("new_teacher_2") is not None else ""
        single_t = str(payload.get("new_teacher") or "").strip() if payload.get("new_teacher") is not None else ""
        if not req_t1 and not req_t2 and single_t:
            if target.is_split and group == 2:
                req_t2 = single_t
            else:
                req_t1 = single_t

        if not req_t1 and not (target.is_split and req_t2):
            return web.json_response({"error": "Укажите нового учителя"}, status=400)

        final_t1 = req_t1 or target.teacher_1
        final_t2 = (req_t2 or target.teacher_2) if target.is_split else None
        if target.is_split and final_t1 and final_t2 and final_t1 == final_t2:
            return web.json_response(
                {"error": f"Для делённого урока 1-я и 2-я группы должны быть у разных учителей ({final_t1})"},
                status=400,
            )

        teachers = await repo.get_teachers()
        teacher_map = {t.name: t for t in teachers}
        others_in_slot = [l for l in lessons if l.global_slot == global_slot and l.class_name != class_name]
        busy_classes: dict[str, list[str]] = {}
        day_load_other: dict[str, int] = {}
        for les in lessons:
            is_same_target = les.class_name == class_name and les.global_slot == global_slot
            t_names = [les.teacher_1] + ([les.teacher_2] if (les.is_split and les.teacher_2) else [])
            for tn in t_names:
                if not tn:
                    continue
                if not is_same_target:
                    day_load_other[tn] = day_load_other.get(tn, 0) + 1
                if les.global_slot == global_slot and les.class_name != class_name:
                    busy_classes.setdefault(tn, []).append(les.class_name)

        requested_teachers: list[str] = []
        if req_t1:
            requested_teachers.append(req_t1)
        if target.is_split and req_t2:
            requested_teachers.append(req_t2)

        slot_key = f"{day}:{global_slot}"
        for t_name in requested_teachers:
            t_obj = teacher_map.get(t_name)
            if t_obj is None:
                return web.json_response({"error": f"Учитель «{t_name}» не найден"}, status=400)
            if t_name in absent_set:
                return web.json_response({"error": f"Учитель {t_name} отмечен как отсутствующий"}, status=400)
            if t_name in busy_classes:
                occ = ", ".join(sorted(set(busy_classes[t_name])))
                return web.json_response(
                    {"error": f"Учитель {t_name} уже ведёт урок в {occ}"},
                    status=400,
                )
            if day in t_obj.unavailable_days:
                return web.json_response(
                    {"error": f"У {t_name} методический/выходной день"},
                    status=400,
                )
            if slot_key in t_obj.unavailable_slots:
                return web.json_response(
                    {"error": f"Слот {slot_key} запрещён в правилах учителя {t_name}"},
                    status=400,
                )
            if t_obj.max_hours_per_day > 0 and (day_load_other.get(t_name, 0) + 1) > t_obj.max_hours_per_day:
                return web.json_response(
                    {"error": f"Учитель {t_name} достиг лимита уроков в день ({t_obj.max_hours_per_day})"},
                    status=400,
                )

        if scope == "day":
            reason = str(payload.get("reason") or "").strip() or "Смена учителя"
            ov = existing_ov
            if req_t1:
                ov = build_teacher_change_override(
                    target,
                    final_t1,
                    date_str=date_str,
                    group=1,
                    existing_override=ov,
                    reason=reason,
                )
            if target.is_split and req_t2 and final_t2:
                ov = build_teacher_change_override(
                    target,
                    final_t2,
                    date_str=date_str,
                    group=2,
                    existing_override=ov,
                    reason=reason,
                )
            if ov is not None:
                await repo.save_daily_override(ov)
        else:
            updated = await repo.update_master_lesson_teacher(
                class_name,
                day,
                global_slot,
                new_teacher_1=final_t1 if req_t1 else None,
                new_teacher_2=final_t2 if (target.is_split and req_t2) else None,
            )
            if not updated:
                return web.json_response({"error": "Не удалось обновить учителя в основном расписании"}, status=400)

        return web.json_response(
            {
                "ok": True,
                "scope": scope,
                "class_name": class_name,
                "day": day,
                "global_slot": global_slot,
                "teacher_1": final_t1,
                "teacher_2": final_t2,
            }
        )

    async def handle_admin_swap_targets(request: web.Request) -> web.Response:
        await _require_admin(request)
        class_name = request.query.get("class_name", "").strip()
        scope = request.query.get("scope", "master").strip().lower()
        slot = _parse_int_in_range(request.query.get("slot", ""), 1, 13)
        if not class_name or slot is None or scope not in ("master", "day"):
            return web.json_response(
                {"error": "Укажите class_name, slot (1..13) и scope ('master' или 'day')"},
                status=400,
            )

        date_str = request.query.get("date", "").strip()
        day_raw = request.query.get("day", "").strip()
        if scope == "day":
            if date_str:
                try:
                    date_str = parse_date_str(date_str).isoformat()
                    wd = date_to_weekday(date_str)
                except ValueError as exc:
                    return web.json_response({"error": str(exc)}, status=400)
                day = _parse_int_in_range(day_raw, 0, 4) if day_raw else wd
                if day is None:
                    return web.json_response({"error": "Некорректный day (0..4)"}, status=400)
                all_lessons, _, _ = await get_effective_day_schedule(repo, date_str)
                fixed_day_only = wd
            else:
                day = _parse_int_in_range(day_raw, 0, 4)
                if day is None:
                    return web.json_response({"error": "Укажите day (0..4) или date"}, status=400)
                all_lessons = await repo.get_master_schedule(day=day)
                fixed_day_only = day
        else:
            day = _parse_int_in_range(day_raw, 0, 4)
            if day is None:
                return web.json_response({"error": "Укажите day (0..4)"}, status=400)
            all_lessons = await repo.get_master_schedule()
            fixed_day_only = None

        classes = await repo.get_classes()
        school_class = next((c for c in classes if c.name == class_name), None)
        if school_class is None:
            return web.json_response({"error": f"Класс «{class_name}» не найден"}, status=404)

        rooms = await repo.get_rooms()
        teachers = await repo.get_teachers()
        targets = compute_valid_swap_targets(
            class_name,
            day,
            slot,
            all_lessons,
            rooms,
            teachers,
            school_class,
            scope=scope,
            fixed_day_only=fixed_day_only,
        )
        return web.json_response(
            {
                "ok": True,
                "scope": scope,
                "class_name": class_name,
                "day": day,
                "slot": slot,
                "valid": targets["valid"],
                "invalid": targets["invalid"],
            }
        )

    async def handle_admin_master_swap(request: web.Request) -> web.Response:
        await _require_admin(request)
        try:
            payload = await _read_json_object(request)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

        class_name = str(payload.get("class_name") or "").strip()
        day_a = _parse_int_in_range(payload.get("day_a"), 0, 4)
        slot_a = _parse_int_in_range(payload.get("slot_a"), 1, 13)
        day_b = _parse_int_in_range(payload.get("day_b"), 0, 4)
        slot_b = _parse_int_in_range(payload.get("slot_b"), 1, 13)
        if not class_name or day_a is None or slot_a is None or day_b is None or slot_b is None:
            return web.json_response(
                {"error": "Укажите class_name, day_a, slot_a, day_b, slot_b"},
                status=400,
            )

        classes = await repo.get_classes()
        school_class = next((c for c in classes if c.name == class_name), None)
        if school_class is None:
            return web.json_response({"error": f"Класс «{class_name}» не найден"}, status=404)

        all_master = await repo.get_master_schedule()
        rooms = await repo.get_rooms()
        teachers = await repo.get_teachers()
        ok, prep, reasons = validate_and_prepare_master_swap(
            class_name,
            day_a,
            slot_a,
            day_b,
            slot_b,
            all_master,
            rooms,
            teachers,
            school_class,
        )
        if not ok:
            return web.json_response({"error": "; ".join(reasons), "reasons": reasons}, status=400)

        await repo.swap_master_lessons(
            class_name,
            day_a,
            slot_a,
            day_b,
            slot_b,
            new_room_a1=prep["new_room_a1"],
            new_room_a2=prep["new_room_a2"],
            new_room_b1=prep["new_room_b1"],
            new_room_b2=prep["new_room_b2"],
        )
        return web.json_response({"ok": True, "kind": prep["kind"], "room_changes": prep["room_changes"]})

    # ------------------------------------------------------------------
    # Admin: КТП (Календарно-тематическое планирование)
    # ------------------------------------------------------------------
    async def handle_admin_ktp_get(request: web.Request) -> web.Response:
        await _require_admin(request)
        summary = await repo.list_ktp_summary()
        class_name = request.query.get("class_name", "").strip()
        subject = request.query.get("subject", "").strip()
        resp: dict[str, Any] = {"ok": True, "summary": summary}

        if class_name and subject:
            start_raw = request.query.get("start_date", "").strip() or "2026-09-01"
            end_raw = request.query.get("end_date", "").strip() or "2027-05-26"
            try:
                s_iso = parse_date_str(start_raw).isoformat()
                e_iso = parse_date_str(end_raw).isoformat()
            except ValueError as exc:
                return web.json_response({"error": f"Некорректная дата: {exc}"}, status=400)
            if s_iso > e_iso:
                return web.json_response({"error": "Дата начала больше даты окончания"}, status=400)
            topics = await repo.get_ktp_topics(class_name=class_name, subject=subject)
            master = await repo.get_master_schedule(class_name=class_name)
            dist = await asyncio.to_thread(
                distribute_ktp_topics,
                class_name,
                subject,
                topics,
                master,
                start_date=s_iso,
                end_date=e_iso,
            )
            resp["topics"] = [t.model_dump() for t in topics]
            resp["distribution"] = dist

        return web.json_response(resp)

    async def handle_admin_ktp_import(request: web.Request) -> web.Response:
        await _require_admin(request)
        warnings: list[str] = []
        topics: list[KtpTopic] = []

        if request.content_type.startswith("multipart/"):
            reader = await request.multipart()
            raw_bytes = b""
            filename = "ktp.xlsx"
            default_class = ""
            default_subject = ""
            while True:
                part = await reader.next()
                if part is None:
                    break
                if part.name in ("file", "ktp", "ktp_file") or part.filename:
                    raw_bytes = await part.read()
                    if part.filename:
                        filename = part.filename
                elif part.name == "class_name":
                    default_class = (await part.text()).strip()
                elif part.name == "subject":
                    default_subject = (await part.text()).strip()
            if not raw_bytes:
                return web.json_response({"error": "Передайте файл КТП в поле file"}, status=400)
            topics, warnings = await asyncio.to_thread(
                parse_ktp_upload,
                filename,
                raw_bytes,
                default_class=default_class,
                default_subject=default_subject,
            )
        else:
            try:
                payload = await _read_json_object(request)
            except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                return web.json_response({"error": str(exc)}, status=400)
            default_class = str(payload.get("class_name") or "").strip()
            default_subject = str(payload.get("subject") or "").strip()

            raw_topics = payload.get("topics")
            if isinstance(raw_topics, list):
                for item in raw_topics:
                    if isinstance(item, str):
                        t_text = item.strip()
                        if not t_text:
                            continue
                        topics.append(
                            KtpTopic(
                                class_name=default_class,
                                subject=default_subject,
                                order_idx=len(topics) + 1,
                                topic=t_text,
                                hours=1,
                                homework="",
                            )
                        )
                    elif isinstance(item, dict):
                        t_text = str(item.get("topic") or "").strip()
                        if not t_text:
                            continue
                        c_name = str(item.get("class_name") or default_class).strip()
                        subj = str(item.get("subject") or default_subject).strip()
                        hrs = _parse_int_in_range(item.get("hours", 1), 1, 100) or 1
                        hw = str(item.get("homework") or "").strip()
                        topics.append(
                            KtpTopic(
                                class_name=c_name,
                                subject=subj,
                                order_idx=len(topics) + 1,
                                topic=t_text,
                                hours=hrs,
                                homework=hw,
                            )
                        )
                    else:
                        return web.json_response({"error": "Элемент topics должен быть строкой или объектом"}, status=400)
            elif "text" in payload:
                text_val = payload.get("text")
                if not isinstance(text_val, str) or not text_val.strip():
                    return web.json_response({"error": "Передайте непустой text"}, status=400)
                if not default_class or not default_subject:
                    return web.json_response({"error": "Укажите class_name и subject"}, status=400)
                topics = await asyncio.to_thread(parse_ktp_text, text_val, default_class, default_subject)
            else:
                return web.json_response({"error": "Передайте text, topics или файл"}, status=400)

        grouped: dict[tuple[str, str], list[KtpTopic]] = {}
        skipped_missing_meta = 0
        for item in topics:
            cn = item.class_name.strip()
            sb = item.subject.strip()
            if not cn or not sb:
                skipped_missing_meta += 1
                continue
            grouped.setdefault((cn, sb), []).append(item)
        if skipped_missing_meta:
            warnings.append(f"Пропущено тем без указания класса или предмета: {skipped_missing_meta}")
        if not grouped:
            err_msg = warnings[0] if warnings else "Не найдено ни одной корректной темы КТП"
            return web.json_response({"error": err_msg, "warnings": warnings}, status=400)

        saved_groups: list[dict[str, Any]] = []
        total_saved = 0
        for (cn, sb), grp_topics in grouped.items():
            saved = await repo.replace_ktp_topics(cn, sb, grp_topics)
            total_saved += len(saved)
            saved_groups.append(
                {
                    "class_name": cn,
                    "subject": sb,
                    "topics_count": len(saved),
                    "total_hours": sum(t.hours for t in saved),
                }
            )
        return web.json_response(
            {
                "ok": True,
                "imported_count": total_saved,
                "groups": saved_groups,
                "warnings": warnings,
            }
        )

    async def handle_admin_ktp_delete(request: web.Request) -> web.Response:
        await _require_admin(request)
        try:
            payload = await _read_json_object(request)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        class_name = str(payload.get("class_name") or "").strip()
        subject = str(payload.get("subject") or "").strip()
        if not class_name or not subject:
            return web.json_response({"error": "Укажите class_name и subject"}, status=400)
        deleted = await repo.delete_ktp_topics(class_name, subject)
        return web.json_response({"ok": True, "deleted": deleted, "class_name": class_name, "subject": subject})

    async def handle_admin_ktp_template(request: web.Request) -> web.Response:
        await _require_admin(request)
        xlsx_bytes = await asyncio.to_thread(generate_ktp_template_workbook)
        return web.Response(
            body=xlsx_bytes,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": 'attachment; filename="ktp_template.xlsx"',
                "Cache-Control": "no-store",
            },
        )

    async def handle_admin_ktp_export(request: web.Request) -> web.Response:
        await _require_admin(request)
        class_name = request.query.get("class_name", "").strip()
        subject = request.query.get("subject", "").strip()
        if not class_name or not subject:
            return web.json_response({"error": "Укажите class_name и subject"}, status=400)
        start_raw = request.query.get("start_date", "").strip() or "2026-09-01"
        end_raw = request.query.get("end_date", "").strip() or "2027-05-26"
        try:
            s_iso = parse_date_str(start_raw).isoformat()
            e_iso = parse_date_str(end_raw).isoformat()
        except ValueError as exc:
            return web.json_response({"error": f"Некорректная дата: {exc}"}, status=400)
        if s_iso > e_iso:
            return web.json_response({"error": "Дата начала больше даты окончания"}, status=400)

        topics = await repo.get_ktp_topics(class_name=class_name, subject=subject)
        if not topics:
            return web.json_response({"error": f"КТП для {class_name} / {subject} не найдено"}, status=404)
        master = await repo.get_master_schedule(class_name=class_name)
        dist = await asyncio.to_thread(
            distribute_ktp_topics,
            class_name,
            subject,
            topics,
            master,
            start_date=s_iso,
            end_date=e_iso,
        )
        xlsx_bytes = await asyncio.to_thread(export_ktp_workbook, dist)
        fname = f"ktp_{_ascii_slug(class_name)}_{_ascii_slug(subject)}.xlsx"
        return web.Response(
            body=xlsx_bytes,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="{fname}"',
                "Cache-Control": "no-store",
            },
        )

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

        fields: dict[str, str] = {}
        photo_bytes: bytes | None = None
        photo_ext = ""
        ctype = (request.content_type or "").lower()
        if ctype.startswith("multipart/"):
            reader = await request.multipart()
            while (part := await reader.next()) is not None:
                fname = (part.name or "").strip()
                if fname == "photo":
                    chunks: list[bytes] = []
                    total = 0
                    while True:
                        chunk = await part.read_chunk(size=65536)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > _MAX_FEEDBACK_PHOTO_BYTES:
                            return web.json_response(
                                {"error": "Размер фотографии не должен превышать 5 МБ"},
                                status=400,
                            )
                        chunks.append(chunk)
                    raw_img = b"".join(chunks)
                    if raw_img:
                        detected = _detect_image_type(raw_img)
                        if detected is None:
                            return web.json_response(
                                {"error": "Поддерживаются только изображения PNG, JPEG, WEBP или GIF"},
                                status=400,
                            )
                        photo_ext, _ = detected
                        photo_bytes = raw_img
                elif fname in {"title", "details", "category", "priority", "screen_context"}:
                    fields[fname] = (await part.text(encoding="utf-8")).strip()
        else:
            payload = await request.json()
            if isinstance(payload, dict):
                for k in ("title", "details", "category", "priority", "screen_context"):
                    if payload.get(k) is not None:
                        fields[k] = str(payload.get(k))

        title = str(fields.get("title") or "").strip()
        if not title:
            return web.json_response({"error": "Опишите идею или замечание"}, status=400)
        cat = str(fields.get("category") or "feature").strip()
        if cat not in {"feature", "ui", "bug", "question"}:
            cat = "feature"
        prio = str(fields.get("priority") or "normal").strip()
        if prio not in {"low", "normal", "high"}:
            prio = "normal"
        ctx = str(fields.get("screen_context") or "").strip()[:180]
        details = str(fields.get("details") or "").strip()[:2000]

        saved_photo_name = ""
        if photo_bytes is not None and photo_ext:
            feedback_photos_dir.mkdir(parents=True, exist_ok=True)
            saved_photo_name = f"{uuid.uuid4().hex}{photo_ext}"
            (feedback_photos_dir / saved_photo_name).write_bytes(photo_bytes)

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
            photo_path=saved_photo_name,
        )
        saved = await repo.add_feedback(item)
        return web.json_response({"ok": True, "item": _serialize_feedback_item(saved)})

    async def handle_feedback_list(request: web.Request) -> web.Response:
        user_info = await _resolve_request_user(request)
        if not user_info.get("authenticated") or not user_info.get("user_id"):
            return web.json_response({"error": "Требуется авторизация через Telegram"}, status=401)
        status_f = request.query.get("status", "").strip() or None
        uid_filter = None if user_info.get("is_admin") else int(user_info["user_id"])
        items = await repo.list_feedback(user_id=uid_filter, status=status_f, limit=200)
        return web.json_response({"items": [_serialize_feedback_item(it) for it in items]})

    async def handle_feedback_photo(request: web.Request) -> web.Response:
        user_info = await _resolve_request_user(request)
        if not user_info.get("authenticated") or not user_info.get("user_id"):
            return web.json_response({"error": "Требуется авторизация через Telegram"}, status=401)
        item_id = _parse_int_in_range(request.match_info.get("id", ""), 1, 10_000_000)
        if item_id is None:
            return web.json_response({"error": "Некорректный ID заметки"}, status=400)
        item = await repo.get_feedback_item(item_id)
        if item is None or not item.photo_path:
            return web.json_response({"error": "Изображение не найдено"}, status=404)
        if not user_info.get("is_admin") and int(item.user_id) != int(user_info["user_id"]):
            raise web.HTTPForbidden(text='{"error":"Недостаточно прав"}', content_type="application/json")
        base_dir = feedback_photos_dir.resolve()
        photo_file = (base_dir / item.photo_path).resolve()
        if not photo_file.is_relative_to(base_dir) or not photo_file.is_file():
            return web.json_response({"error": "Файл изображения не найден"}, status=404)
        raw = photo_file.read_bytes()
        detected = _detect_image_type(raw)
        content_type = detected[1] if detected else "application/octet-stream"
        return web.Response(
            body=raw,
            content_type=content_type,
            headers={"Cache-Control": "private, max-age=3600"},
        )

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
        return web.json_response({"items": [_serialize_feedback_item(it) for it in items]})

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
        return web.json_response({"ok": True, "item": _serialize_feedback_item(updated)})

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
    app.router.add_get("/static/app.css", handle_static_css)
    app.router.add_get("/static/app.js", handle_static_js)
    if (_STATIC_DIR / "css").is_dir():
        app.router.add_static("/static/css", _STATIC_DIR / "css")
    if (_STATIC_DIR / "js").is_dir():
        app.router.add_static("/static/js", _STATIC_DIR / "js")
    app.router.add_get("/api/health", handle_health)
    app.router.add_get("/api/bootstrap", handle_bootstrap)
    app.router.add_get("/api/schedule/class", handle_class_schedule)
    app.router.add_get("/api/schedule/teacher", handle_teacher_schedule)
    app.router.add_get("/api/schedule/room", handle_room_schedule)
    app.router.add_get("/api/schedule/school", handle_school_schedule)
    app.router.add_get("/api/export/school.xlsx", handle_export_school_xlsx)
    app.router.add_get("/api/export/day.xlsx", handle_export_day_xlsx)
    app.router.add_get("/api/export/schedule.pdf", handle_export_schedule_pdf)
    app.router.add_get("/api/export/day.pdf", handle_export_day_pdf)
    app.router.add_post("/api/export/send-pdf", handle_export_send_pdf)
    app.router.add_get("/api/export/template.xlsx", handle_export_template)
    app.router.add_post("/api/export/template-to-chat", handle_export_template_to_chat)
    app.router.add_post("/api/export/school-to-chat", handle_export_school_to_chat)
    app.router.add_post("/api/export/day-to-chat", handle_export_day_to_chat)
    app.router.add_get("/api/bells", handle_bells)
    app.router.add_post("/api/admin/bells/preset", handle_admin_bells_preset)
    app.router.add_post("/api/admin/bells/preset/delete", handle_admin_bells_preset_delete)
    app.router.add_post("/api/admin/bells/default", handle_admin_bells_default)
    app.router.add_post("/api/admin/bells/date", handle_admin_bells_date)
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
    app.router.add_get("/api/admin/teacher-absences", handle_admin_teacher_absences_get)
    app.router.add_post("/api/admin/teacher-absences", handle_admin_teacher_absences_post)
    app.router.add_get("/api/admin/teachers/google-form-script", handle_admin_teachers_google_form_script)
    app.router.add_post("/api/admin/teachers/import-rules-csv", handle_admin_teachers_import_rules_csv)
    app.router.add_post("/api/admin/year/curriculum", handle_admin_year_curriculum)
    app.router.add_post("/api/admin/year/excel/preview", handle_admin_year_excel_preview)
    app.router.add_post("/api/admin/year/excel/save", handle_admin_year_excel_save)
    app.router.add_post("/api/admin/year/generate", handle_admin_year_generate)
    app.router.add_post("/api/admin/year/generate/apply", handle_admin_year_generate_apply)
    app.router.add_post("/api/admin/year/generate/discard", handle_admin_year_generate_discard)
    app.router.add_get("/api/admin/day", handle_admin_day_get)
    app.router.add_post("/api/admin/day/build", handle_admin_day_build)
    app.router.add_post("/api/admin/day/override/delete", handle_admin_day_override_delete)
    app.router.add_post("/api/admin/day/candidates", handle_admin_day_candidates)
    app.router.add_post("/api/admin/day/replace", handle_admin_day_replace)
    app.router.add_post("/api/admin/day/no-replacement", handle_admin_day_no_replacement)
    app.router.add_post("/api/admin/day/swap", handle_admin_day_swap)
    app.router.add_post("/api/admin/day/broadcast", handle_admin_day_broadcast)
    app.router.add_get("/api/admin/free-rooms", handle_admin_free_rooms)
    app.router.add_post("/api/admin/schedule/change-room", handle_admin_change_room)
    app.router.add_get("/api/admin/free-teachers", handle_admin_free_teachers)
    app.router.add_post("/api/admin/schedule/change-teacher", handle_admin_change_teacher)
    app.router.add_get("/api/admin/schedule/swap-targets", handle_admin_swap_targets)
    app.router.add_post("/api/admin/master/swap", handle_admin_master_swap)
    app.router.add_get("/api/admin/ktp", handle_admin_ktp_get)
    app.router.add_post("/api/admin/ktp/import", handle_admin_ktp_import)
    app.router.add_post("/api/admin/ktp/delete", handle_admin_ktp_delete)
    app.router.add_get("/api/admin/ktp/template.xlsx", handle_admin_ktp_template)
    app.router.add_get("/api/admin/ktp/export.xlsx", handle_admin_ktp_export)
    app.router.add_post("/api/feedback", handle_feedback_create)
    app.router.add_get("/api/feedback", handle_feedback_list)
    app.router.add_get("/api/feedback/{id}/photo", handle_feedback_photo)
    app.router.add_get("/api/admin/feedback", handle_admin_feedback_get)
    app.router.add_post("/api/admin/feedback/status", handle_admin_feedback_status)
    app.router.add_post("/api/admin/feedback/send-to-chat", handle_admin_feedback_send_to_chat)
    return app
