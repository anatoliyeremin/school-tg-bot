from __future__ import annotations

import asyncio
import base64
import gzip
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendDocument, SendMessage
from aiogram.types import BufferedInputFile, CallbackQuery, Chat, Message, User
from aiohttp import web
from aiohttp.base_protocol import BaseProtocol
from aiohttp.streams import StreamReader
from aiohttp.test_utils import TestClient, TestServer, make_mocked_request
from openpyxl import load_workbook


class _FakeBot:
    def __init__(self) -> None:
        self.sent_docs: list[tuple[int, BufferedInputFile, str | None]] = []
        self.sent_msgs: list[tuple[int, str]] = []

    async def send_document(self, chat_id: int, document: BufferedInputFile, caption: str | None = None, **kwargs):
        self.sent_docs.append((chat_id, document, caption))

    async def send_message(self, chat_id: int, text: str, **kwargs):
        self.sent_msgs.append((chat_id, text))

from src.bot.handlers.admin_ops import (
    _build_ops_panel,
    cb_ops_delete_override,
    cb_ops_export_xlsx,
    cb_ops_reset,
    cb_ops_toggle_teacher,
    cb_ops_unshort,
)
from src.bot.handlers.admin_solver import msg_year_menu
from src.bot.keyboards import COP_HMAO_URL, build_main_menu, build_year_menu_keyboard
from src.config import Config
from src.data.school_seed import build_seed_data
from src.db.repository import SchoolRepository
from src.domain.models import (
    BotUser,
    CurriculumItem,
    DailyOverride,
    Room,
    ScheduledLesson,
    SchoolClass,
    ShortenedDayConfig,
    Teacher,
)
from src.services.canteen import build_canteen_schedule
from src.solver.scheduler import solve_schedule
from src.webapp.auth import build_test_init_data, validate_init_data
from src.webapp.server import create_webapp


def _read_webapp_static_sources() -> tuple[str, list[Path], list[str], str, str]:
    static_dir = Path("src/webapp/static")
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")
    css_text = (static_dir / "css" / "app.css").read_text(encoding="utf-8")
    js_paths = sorted((static_dir / "js").glob("0*.js"), key=lambda p: p.name)
    js_parts = [p.read_text(encoding="utf-8") for p in js_paths]
    js_bundle = "\n;\n".join(js_parts)
    combined = f"{index_html}\n{css_text}\n{js_bundle}"
    return index_html, js_paths, js_parts, js_bundle, combined


def _assert_js_files_and_bundle_syntax(tmp_path: Path, js_paths: list[Path], js_bundle: str) -> None:
    node_bin = shutil.which("node")
    assert node_bin is not None, "Node.js binary is required for JS syntax verification"
    assert len(js_paths) >= 1
    for js_path in js_paths:
        proc = subprocess.run([node_bin, "--check", str(js_path)], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, f"{js_path.name}: {proc.stderr}"
    bundle_file = tmp_path / "app.bundle.js"
    bundle_file.write_text(js_bundle, encoding="utf-8")
    bundle_proc = subprocess.run([node_bin, "--check", str(bundle_file)], capture_output=True, text=True, check=False)
    assert bundle_proc.returncode == 0, f"bundle: {bundle_proc.stderr}"


async def _dispatch(app, method: str, path: str, *, headers: dict | None = None, json_body: dict | None = None):
    payload = b""
    hdrs = dict(headers or {})
    if json_body is not None:
        payload = json.dumps(json_body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    loop = asyncio.get_running_loop()
    reader = StreamReader(BaseProtocol(loop), 2**16, loop=loop)
    reader.feed_data(payload)
    reader.feed_eof()
    req = make_mocked_request(method, path, headers=hdrs, payload=reader, app=app)
    return await app._handle(req)


def test_validate_init_data_hmac() -> None:
    token = "123456:ABCdefGHIjklMNOpqrsTUVwxyz"
    signed = build_test_init_data({"id": 777, "first_name": "Артемий"}, token)
    parsed = validate_init_data(signed, token)
    assert parsed is not None
    assert parsed["user"]["id"] == 777

    tampered = signed.replace("777", "778")
    assert validate_init_data(tampered, token) is None
    assert validate_init_data("", token) is None


@pytest.mark.asyncio
async def test_webapp_endpoints_and_admin_auth(tmp_path) -> None:
    token = "123456:ABCdefGHIjklMNOpqrsTUVwxyz"
    db_path = tmp_path / "webapp.db"
    repo = SchoolRepository(db_path)
    await repo.init_db()

    classes, rooms, teachers, cur = build_seed_data()
    sub_cls = [c for c in classes if c.name in ("5А", "6А")]
    sub_cur = [i for i in cur if i.class_name in ("5А", "6А")]
    used_t = {i.teacher_1 for i in sub_cur} | {i.teacher_2 for i in sub_cur if i.teacher_2}
    sub_tch = [t for t in teachers if t.name in used_t]
    await repo.replace_school_data(sub_cls, rooms, sub_tch, sub_cur)

    res = solve_schedule(sub_cls, rooms, sub_tch, sub_cur)
    assert res.success
    canteen, _ = build_canteen_schedule(sub_cls, 8)
    await repo.save_master_schedule(res.lessons, canteen)
    await repo.upsert_user(BotUser(user_id=999, role="admin", is_admin=True))
    await repo.upsert_user(BotUser(user_id=111, role="student", class_name="5А", is_admin=False))

    cfg = Config(bot_token=token, admin_ids={999}, db_path=db_path)
    fake_bot = _FakeBot()
    app = create_webapp(repo, cfg, bot=fake_bot)

    admin_hdr = {"X-Telegram-Init-Data": build_test_init_data({"id": 999, "first_name": "Admin"}, token)}
    student_hdr = {"X-Telegram-Init-Data": build_test_init_data({"id": 111, "first_name": "Student"}, token)}

    r_idx_shell = await _dispatch(app, "GET", "/")
    assert r_idx_shell.status == 200
    assert "/static/app.css?v=" in r_idx_shell.text
    assert "/static/app.js?v=" in r_idx_shell.text
    assert "<style" not in r_idx_shell.text
    r_css = await _dispatch(app, "GET", "/static/app.css")
    assert r_css.status == 200
    r_js = await _dispatch(app, "GET", "/static/app.js")
    assert r_js.status == 200
    r_idx = SimpleNamespace(status=r_idx_shell.status, text=f"{r_idx_shell.text}\n{r_css.text}\n{r_js.text}")
    assert r_idx.status == 200
    assert "telegram-web-app.js" in r_idx.text
    assert 'id="classSelect"' in r_idx.text
    assert "<optgroup" in r_idx.text
    assert "Поиск учителя по имени" in r_idx.text
    assert "Найти учителя по имени" in r_idx.text
    assert 'id="selectorResults"' in r_idx.text
    assert 'id="absentPickerList"' in r_idx.text
    assert 'id="subDateSelect"' in r_idx.text
    assert 'id="schoolGradeSelect"' in r_idx.text
    assert "Вся школа" in r_idx.text
    assert "/api/export/school.xlsx" in r_idx.text
    assert "day-sep-label" in r_idx.text
    assert "BackButton" in r_idx.text
    assert "exportExcel" in r_idx.text
    assert "/api/export/school-to-chat" in r_idx.text
    assert "Учебный год" in r_idx.text
    assert "preserveDays" in r_idx.text
    assert "noReplacement" in r_idx.text
    assert "doSwap" in r_idx.text
    assert "broadcastSubs" in r_idx.text
    assert "feedbackOpenBtn" in r_idx.text
    assert "SettingsButton" in r_idx.text
    assert "exportTemplateCurrent" in r_idx.text
    assert "exportTemplateEmpty" in r_idx.text
    assert "data-pick-class" in r_idx.text
    assert "data-pick-room" in r_idx.text
    assert "Поиск класса" in r_idx.text
    assert "Поиск кабинета" in r_idx.text
    # Stage 04 HTML markers
    for marker in (
        "На день",
        "На год",
        "Старт года",
        "Текущий день",
        "Правки",
        "Без замены",
        "Не на замену",
        "exportDayExcel",
        "/api/export/day.xlsx",
        "/api/export/day-to-chat",
        "/api/admin/day/override/delete",
        "data-del-override",
        "data-toggle-forbidden",
    ):
        assert marker in r_idx.text
    assert "<iframe" not in r_idx.text.lower()

    r_boot = await _dispatch(app, "GET", "/api/bootstrap", headers=admin_hdr)
    assert r_boot.status == 200
    boot = json.loads(r_boot.text)
    assert boot["user"]["is_admin"] is True
    assert boot["stats"]["classes"] == 2

    r_cls = await _dispatch(app, "GET", f"/api/schedule/class?name={quote('5А')}")
    assert r_cls.status == 200
    cls_data = json.loads(r_cls.text)
    assert cls_data["class"]["name"] == "5А"
    assert len(cls_data["days"]) == 5

    r_tch = await _dispatch(app, "GET", f"/api/schedule/teacher?name={quote(sub_tch[0].name)}")
    assert r_tch.status == 200

    r_bells = await _dispatch(app, "GET", "/api/bells")
    assert r_bells.status == 200
    assert len(json.loads(r_bells.text)["canteen"]) == 2

    r_sch1 = await _dispatch(app, "GET", "/api/schedule/school?shift=1&day=0")
    assert r_sch1.status == 200
    sch1 = json.loads(r_sch1.text)
    assert [c["name"] for c in sch1["classes"]] == ["5А"]
    assert len(sch1["days"]) == 1

    r_sch2 = await _dispatch(app, "GET", "/api/schedule/school?shift=2&day=-1")
    assert r_sch2.status == 200
    sch2 = json.loads(r_sch2.text)
    assert [c["name"] for c in sch2["classes"]] == ["6А"]
    assert len(sch2["days"]) == 5

    r_xlsx = await _dispatch(app, "GET", "/api/export/school.xlsx")
    assert r_xlsx.status == 200
    wb_exp = load_workbook(io.BytesIO(r_xlsx.body))
    assert "1 смена" in wb_exp.sheetnames
    assert "По параллелям" in wb_exp.sheetnames

    r_chat_unauth = await _dispatch(app, "POST", "/api/export/school-to-chat", json_body={})
    assert r_chat_unauth.status == 401

    r_chat_ok = await _dispatch(app, "POST", "/api/export/school-to-chat", headers=student_hdr, json_body={})
    assert r_chat_ok.status == 200
    assert json.loads(r_chat_ok.text)["ok"] is True
    assert len(fake_bot.sent_docs) == 1
    chat_id, doc_file, _ = fake_bot.sent_docs[0]
    assert chat_id == 111
    wb_chat = load_workbook(io.BytesIO(doc_file.data))
    assert "1 смена" in wb_chat.sheetnames

    # Student cannot mutate admin settings -> 403
    with pytest.raises(web.HTTPForbidden):
        await _dispatch(app, "POST", "/api/admin/settings", headers=student_hdr, json_body={"sanpin_enabled": True})

    # Admin mutates settings, shortened day, teacher absence, auto-resolve
    r_set = await _dispatch(
        app, "POST", "/api/admin/settings", headers=admin_hdr, json_body={"sanpin_enabled": True, "canteen_tables": 10}
    )
    assert r_set.status == 200
    assert json.loads(r_set.text)["settings"]["canteen_tables"] == 10

    r_sh = await _dispatch(
        app,
        "POST",
        "/api/admin/shortened",
        headers=admin_hdr,
        json_body={"date_str": "2026-12-07", "enabled": True, "lesson_minutes": 30, "max_lessons": 4},
    )
    assert r_sh.status == 200

    r_abs = await _dispatch(
        app,
        "POST",
        "/api/admin/absence/toggle",
        headers=admin_hdr,
        json_body={"date_str": "2026-12-07", "teacher_name": sub_tch[0].name},
    )
    assert r_abs.status == 200
    assert sub_tch[0].name in json.loads(r_abs.text)["absent_teachers"]

    r_auto = await _dispatch(
        app, "POST", "/api/admin/substitutions/auto", headers=admin_hdr, json_body={"date_str": "2026-12-07"}
    )
    assert r_auto.status == 200

    r_subs = await _dispatch(app, "GET", "/api/substitutions?date=2026-12-07")
    assert r_subs.status == 200
    subs_json = json.loads(r_subs.text)
    assert subs_json["shortened"]["max_lessons"] == 4
    if subs_json["overrides"]:
        assert all("global_slot" in o for o in subs_json["overrides"])

    # Admin Day endpoints: day lessons, candidates, swap, broadcast, no-replacement
    r_day = await _dispatch(app, "GET", "/api/admin/day?date=2026-12-07", headers=admin_hdr)
    assert r_day.status == 200
    day_payload = json.loads(r_day.text)
    lessons_5a = [l for l in day_payload["lessons"] if l["class_name"] == "5А"]
    assert len(lessons_5a) >= 2

    r_cands = await _dispatch(
        app,
        "POST",
        "/api/admin/day/candidates",
        headers=admin_hdr,
        json_body={
            "date_str": "2026-12-07",
            "slots": [{"class_name": "5А", "global_slot": lessons_5a[0]["global_slot"]}],
        },
    )
    assert r_cands.status == 200
    assert "all_lessons" in json.loads(r_cands.text)

    r_bcast = await _dispatch(app, "POST", "/api/admin/day/broadcast", headers=admin_hdr, json_body={"date_str": "2026-12-07"})
    assert r_bcast.status == 200
    assert json.loads(r_bcast.text)["sent"] >= 1

    # Admin Year endpoints: GET, class upsert, Excel preview + save, generate with preserve_days
    r_yr = await _dispatch(app, "GET", "/api/admin/year", headers=admin_hdr)
    assert r_yr.status == 200
    yr_json = json.loads(r_yr.text)
    assert yr_json["stats"]["classes"] == 2
    assert yr_json["validation"]["is_valid"] is True
    assert yr_json["validation"]["errors"] == []
    assert isinstance(yr_json["validation"]["warnings"], list)
    assert yr_json["validation"]["ready_steps"] == {
        "classes": True,
        "rooms": True,
        "teachers": True,
        "curriculum": True,
        "valid": True,
        "generated": True,
    }

    from src.services.excel_io import generate_template_workbook

    tpl_b64 = base64.b64encode(generate_template_workbook(prefilled=False)).decode("ascii")
    r_prev = await _dispatch(
        app,
        "POST",
        "/api/admin/year/excel/preview",
        headers=admin_hdr,
        json_body={"filename": "tpl.xlsx", "data_base64": tpl_b64},
    )
    assert r_prev.status == 200
    prev_json = json.loads(r_prev.text)
    assert prev_json["valid"] is True

    r_save = await _dispatch(
        app,
        "POST",
        "/api/admin/year/excel/save",
        headers=admin_hdr,
        json_body={"preview_id": prev_json["preview_id"]},
    )
    assert r_save.status == 200
    assert json.loads(r_save.text)["ok"] is True

    r_gen = await _dispatch(
        app,
        "POST",
        "/api/admin/year/generate",
        headers=admin_hdr,
        json_body={"preserve_days": False},
    )
    assert r_gen.status == 200
    assert json.loads(r_gen.text)["ok"] is True

    # Current-DB filled template vs empty template + send-to-chat
    r_tpl_cur = await _dispatch(app, "GET", "/api/export/template.xlsx?mode=current")
    assert r_tpl_cur.status == 200
    wb_cur = load_workbook(io.BytesIO(r_tpl_cur.body))
    cur_cls_rows = [r[0] for r in wb_cur["Классы"].iter_rows(min_row=2, values_only=True) if r and r[0]]
    assert "5А" in cur_cls_rows

    r_tpl_empty = await _dispatch(app, "GET", "/api/export/template.xlsx?mode=empty")
    assert r_tpl_empty.status == 200
    wb_empty = load_workbook(io.BytesIO(r_tpl_empty.body))
    empty_cls_rows = [r[0] for r in wb_empty["Классы"].iter_rows(min_row=2, values_only=True) if r and r[0]]
    assert len(empty_cls_rows) == 2

    r_tpl_chat = await _dispatch(
        app,
        "POST",
        "/api/export/template-to-chat",
        headers=admin_hdr,
        json_body={"mode": "current"},
    )
    assert r_tpl_chat.status == 200
    assert json.loads(r_tpl_chat.text)["filename"] == "shablon_tekushchaya_baza.xlsx"

    # Feedback creation, user isolation, admin export token, and Telegram chat export
    r_fb_s = await _dispatch(
        app,
        "POST",
        "/api/feedback",
        headers=student_hdr,
        json_body={
            "category": "ui",
            "priority": "normal",
            "screen_context": "Расписание → Класс 5А",
            "title": "Подсветка каникул",
            "details": "Показывать дату окончания четверти",
        },
    )
    assert r_fb_s.status == 200

    r_fb_a = await _dispatch(
        app,
        "POST",
        "/api/feedback",
        headers=admin_hdr,
        json_body={
            "category": "feature",
            "priority": "high",
            "screen_context": "Учебный год → Excel",
            "title": "Импорт из 1С XML",
            "details": "Нужен разбор выгрузки из 1С",
        },
    )
    assert r_fb_a.status == 200

    r_list_s = await _dispatch(app, "GET", "/api/feedback", headers=student_hdr)
    assert r_list_s.status == 200
    assert len(json.loads(r_list_s.text)["items"]) == 1

    r_list_a = await _dispatch(app, "GET", "/api/feedback", headers=admin_hdr)
    assert r_list_a.status == 200
    assert len(json.loads(r_list_a.text)["items"]) == 2

    import hashlib
    import hmac as _hmac

    exp_tok = _hmac.new(token.encode("utf-8"), b"feedback-export", hashlib.sha256).hexdigest()
    r_exp_md = await _dispatch(
        app,
        "GET",
        "/api/admin/feedback?format=md",
        headers={"X-Admin-Export-Token": exp_tok},
    )
    assert r_exp_md.status == 200
    assert "Импорт из 1С XML" in r_exp_md.text

    r_fb_chat = await _dispatch(app, "POST", "/api/admin/feedback/send-to-chat", headers=admin_hdr, json_body={})
    assert r_fb_chat.status == 200
    assert json.loads(r_fb_chat.text)["count"] == 2

    # 2nd-user auto-dev admin via Mini App bootstrap when ADMIN_IDS is empty
    db2_path = tmp_path / "autodev.db"
    repo2 = SchoolRepository(db2_path)
    await repo2.init_db()
    await repo2.upsert_user(BotUser(user_id=501, username="first", full_name="First", role="admin", is_admin=True))
    cfg2 = Config(bot_token=token, admin_ids=set(), db_path=db2_path, auto_dev_admins=2)
    app2 = create_webapp(repo2, cfg2)
    hdr_second = {"X-Telegram-Init-Data": build_test_init_data({"id": 502, "first_name": "SecondDev"}, token)}
    hdr_third = {"X-Telegram-Init-Data": build_test_init_data({"id": 503, "first_name": "ThirdUser"}, token)}
    b2 = json.loads((await _dispatch(app2, "GET", "/api/bootstrap", headers=hdr_second)).text)
    b3 = json.loads((await _dispatch(app2, "GET", "/api/bootstrap", headers=hdr_third)).text)
    assert b2["user"]["is_admin"] is True
    assert b3["user"]["is_admin"] is False


def test_cop_hmao_button_in_menu_and_webapp(tmp_path):
    kb_with_app = build_main_menu(BotUser(user_id=1, role="student"), webapp_url="https://example.com")
    top_buttons = {btn.text: btn for btn in kb_with_app.keyboard[0]}
    assert "📱 Открыть приложение" in top_buttons
    assert "📘 ЦОП ХМАО" in top_buttons
    assert top_buttons["📘 ЦОП ХМАО"].web_app is not None
    assert top_buttons["📘 ЦОП ХМАО"].web_app.url == COP_HMAO_URL

    kb_without_app = build_main_menu(BotUser(user_id=1, role="student"), webapp_url=None)
    assert [btn.text for btn in kb_without_app.keyboard[0]] == ["📘 ЦОП ХМАО"]
    assert kb_without_app.keyboard[0][0].web_app is not None
    assert kb_without_app.keyboard[0][0].web_app.url == COP_HMAO_URL

    _, js_paths, _, js_bundle, html = _read_webapp_static_sources()
    assert 'id="copOpenBtn"' in html
    assert COP_HMAO_URL in html
    assert "<iframe" not in html.lower()
    _assert_js_files_and_bundle_syntax(tmp_path, js_paths, js_bundle)


@pytest.mark.asyncio
async def test_stage04_day_endpoints_and_exports(tmp_path) -> None:
    token = "123456:ABCdefGHIjklMNOpqrsTUVwxyz"
    db_path = tmp_path / "stage04_day.db"
    repo = SchoolRepository(db_path)
    await repo.init_db()

    classes = [SchoolClass(name="5А"), SchoolClass(name="6А")]
    rooms = [
        Room(number="201", floor=2, room_type="general"),
        Room(number="202", floor=2, room_type="general"),
        Room(number="203", floor=2, room_type="general"),
        Room(number="301", floor=3, room_type="general"),
    ]
    teachers = [
        Teacher(name="Иванова", subjects=["Матем."], home_room="201"),
        Teacher(name="Матвеева", subjects=["Матем."], home_room="202"),
        Teacher(name="Историкова", subjects=["История"], home_room="202"),
        Teacher(name="Русова", subjects=["Рус.яз."], home_room="203"),
        Teacher(name="Шестакова", subjects=["Матем."], home_room="301"),
    ]
    curriculum = [CurriculumItem(class_name="5А", subject="Матем.", hours_per_week=1, teacher_1="Иванова")]
    await repo.replace_school_data(classes, rooms, teachers, curriculum)
    await repo.save_master_schedule(
        [
            ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Матем.", teacher_1="Иванова", room_1="201"),
            ScheduledLesson(day=0, global_slot=2, class_name="5А", subject="Рус.яз.", teacher_1="Русова", room_1="203"),
            ScheduledLesson(day=0, global_slot=3, class_name="5А", subject="История", teacher_1="Историкова", room_1="202"),
            ScheduledLesson(day=0, global_slot=8, class_name="6А", subject="Матем.", teacher_1="Шестакова", room_1="301"),
        ],
        [],
    )
    await repo.upsert_user(BotUser(user_id=999, role="admin", is_admin=True))
    await repo.upsert_user(BotUser(user_id=111, role="student", class_name="5А", is_admin=False))

    cfg = Config(bot_token=token, admin_ids={999}, db_path=db_path)
    fake_bot = _FakeBot()
    app = create_webapp(repo, cfg, bot=fake_bot)
    admin_hdr = {"X-Telegram-Init-Data": build_test_init_data({"id": 999, "first_name": "Admin"}, token)}
    student_hdr = {"X-Telegram-Init-Data": build_test_init_data({"id": 111, "first_name": "Student"}, token)}

    date_str = "2026-12-07"

    # Malformed POST /api/admin/day/build parameters -> 400
    for bad_body in (
        {"date_str": date_str, "forbidden_substitutes": "Матвеева"},
        {"date_str": date_str, "cancel_slots": ["bad"]},
        {"date_str": date_str, "cancel_slots": [{"class_name": "5А", "global_slot": 99}]},
        {"date_str": date_str, "pinned_substitutes": {"5А|1|9": "Историкова"}},
        {"date_str": "2026-12-12"},
    ):
        r_bad = await _dispatch(app, "POST", "/api/admin/day/build", headers=admin_hdr, json_body=bad_body)
        assert r_bad.status == 400

    # Mark Иванова absent, then build with forbidden_substitutes, cancel_slots, and pinned_substitutes
    assert (await _dispatch(app, "POST", "/api/admin/absence/toggle", headers=admin_hdr, json_body={"date_str": date_str, "teacher_name": "Иванова"})).status == 200
    r_build = await _dispatch(
        app,
        "POST",
        "/api/admin/day/build",
        headers=admin_hdr,
        json_body={
            "date_str": date_str,
            "forbidden_substitutes": ["Матвеева"],
            "cancel_slots": [["5А", 3]],
            "pinned_substitutes": [{"class_name": "5А", "global_slot": 1, "group": 1, "teacher": "Историкова"}],
        },
    )
    assert r_build.status == 200, r_build.text
    build_data = json.loads(r_build.text)
    assert build_data["ok"] is True

    # GET /api/substitutions exposes global_slot on overrides
    r_subs = await _dispatch(app, "GET", f"/api/substitutions?date={date_str}")
    assert r_subs.status == 200
    ovs = json.loads(r_subs.text)["overrides"]
    assert {(o["class_name"], o["global_slot"], o["action"]) for o in ovs} == {
        ("5А", 1, "replace"),
        ("5А", 3, "cancel"),
    }
    ov_rep = next(o for o in ovs if o["global_slot"] == 1)
    assert ov_rep["new_teacher_1"] == "Историкова"

    # Single override delete: 403 for non-admin, 400 for malformed, 200 deletes only target
    with pytest.raises(web.HTTPForbidden):
        await _dispatch(
            app,
            "POST",
            "/api/admin/day/override/delete",
            headers=student_hdr,
            json_body={"date_str": date_str, "class_name": "5А", "global_slot": 1},
        )
    for bad_del in (
        {"date_str": date_str, "class_name": "", "global_slot": 1},
        {"date_str": date_str, "class_name": "5А", "global_slot": 0},
        {"date_str": "not-a-date", "class_name": "5А", "global_slot": 1},
    ):
        assert (await _dispatch(app, "POST", "/api/admin/day/override/delete", headers=admin_hdr, json_body=bad_del)).status == 400

    r_del = await _dispatch(
        app,
        "POST",
        "/api/admin/day/override/delete",
        headers=admin_hdr,
        json_body={"date_str": date_str, "class_name": "5А", "global_slot": 1},
    )
    assert r_del.status == 200
    assert [(o.class_name, o.global_slot) for o in await repo.get_daily_overrides(date_str)] == [("5А", 3)]

    # Explicit slots in POST /api/admin/day/no-replacement cancels ONLY selected slot even when other absent teachers exist
    assert (await _dispatch(app, "POST", "/api/admin/substitutions/clear", headers=admin_hdr, json_body={"date_str": date_str, "scope": "overrides"})).status == 200
    assert (await _dispatch(app, "POST", "/api/admin/absence/toggle", headers=admin_hdr, json_body={"date_str": date_str, "teacher_name": "Русова"})).status == 200
    r_norep = await _dispatch(
        app,
        "POST",
        "/api/admin/day/no-replacement",
        headers=admin_hdr,
        json_body={"date_str": date_str, "slots": [{"class_name": "5А", "global_slot": 1}]},
    )
    assert r_norep.status == 200
    r_day = await _dispatch(app, "GET", f"/api/admin/day?date={date_str}", headers=admin_hdr)
    lessons_5a = sorted([l for l in json.loads(r_day.text)["lessons"] if l["class_name"] == "5А"], key=lambda x: x["global_slot"])
    assert [(l["global_slot"], l["subject"], l["teacher_1"]) for l in lessons_5a] == [
        (1, "Рус.яз.", "Русова"),
        (2, "История", "Историкова"),
    ]

    # Export day.xlsx and day-to-chat
    r_day_xlsx = await _dispatch(app, "GET", f"/api/export/day.xlsx?date={date_str}")
    assert r_day_xlsx.status == 200
    wb_day = load_workbook(io.BytesIO(r_day_xlsx.body))
    assert wb_day.sheetnames == ["1 смена", "2 смена", "Изменения"]
    assert (await _dispatch(app, "GET", "/api/export/day.xlsx?date=bad")).status == 400

    assert (await _dispatch(app, "POST", "/api/export/day-to-chat", json_body={"date": date_str})).status == 401
    r_day_chat = await _dispatch(app, "POST", "/api/export/day-to-chat", headers=student_hdr, json_body={"date": date_str})
    assert r_day_chat.status == 200
    assert json.loads(r_day_chat.text)["filename"] == f"raspisanie_na_{date_str}.xlsx"
    assert len(fake_bot.sent_docs) == 1
    chat_id, doc_file, _ = fake_bot.sent_docs[0]
    assert chat_id == 111
    assert doc_file.filename == f"raspisanie_na_{date_str}.xlsx"
    assert load_workbook(io.BytesIO(doc_file.data)).sheetnames == ["1 смена", "2 смена", "Изменения"]

    # POST /api/admin/substitutions/clear scopes & 400 validation
    assert (await _dispatch(app, "POST", "/api/admin/shortened", headers=admin_hdr, json_body={"date_str": date_str, "enabled": True, "lesson_minutes": 30, "max_lessons": 4})).status == 200
    assert (await _dispatch(app, "POST", "/api/admin/substitutions/clear", headers=admin_hdr, json_body={"date_str": date_str, "scope": "bad"})).status == 400
    assert (await _dispatch(app, "POST", "/api/admin/substitutions/clear", headers=admin_hdr, json_body={"date_str": "bad", "scope": "all"})).status == 400

    assert (await _dispatch(app, "POST", "/api/admin/substitutions/clear", headers=admin_hdr, json_body={"date_str": date_str, "scope": "overrides"})).status == 200
    assert await repo.get_daily_overrides(date_str) == []
    assert len(await repo.get_absent_teachers(date_str)) == 2
    assert (await repo.get_shortened_day(date_str)) is not None

    await repo.save_daily_override(DailyOverride(date_str=date_str, class_name="5А", day=0, global_slot=1, action="cancel", subject="Матем."))
    assert (await _dispatch(app, "POST", "/api/admin/substitutions/clear", headers=admin_hdr, json_body={"date_str": date_str, "scope": "shortened"})).status == 200
    assert (await repo.get_shortened_day(date_str)) is None
    assert len(await repo.get_daily_overrides(date_str)) == 1
    assert len(await repo.get_absent_teachers(date_str)) == 2

    assert (await _dispatch(app, "POST", "/api/admin/substitutions/clear", headers=admin_hdr, json_body={"date_str": date_str, "scope": "all"})).status == 200
    assert await repo.get_daily_overrides(date_str) == []
    assert await repo.get_absent_teachers(date_str) == []
    assert (await repo.get_shortened_day(date_str)) is None

    # Invalid curriculum triggers validation.is_valid=False in GET /api/admin/year
    await repo.upsert_curriculum_item(CurriculumItem(class_name="5А", subject="Матем.", hours_per_week=1, teacher_1="Неизвестный"))
    r_yr_bad = await _dispatch(app, "GET", "/api/admin/year", headers=admin_hdr)
    assert r_yr_bad.status == 200
    yr_bad = json.loads(r_yr_bad.text)
    assert yr_bad["validation"]["is_valid"] is False
    assert len(yr_bad["validation"]["errors"]) >= 1
    assert yr_bad["validation"]["ready_steps"]["valid"] is False


class _RecordingSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[object] = []

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        return True

    async def stream_content(self, url, headers=None, timeout=30, chunk_size=65536, raise_for_status=True):
        yield b""

    async def close(self) -> None:
        pass


@pytest.mark.asyncio
async def test_stage04_bot_menus_and_handlers(tmp_path) -> None:
    # 1. Admin main menu & year inline keyboard layout
    admin_user = BotUser(user_id=999, role="admin", is_admin=True)
    student_user = BotUser(user_id=111, role="student", is_admin=False)

    admin_kb = build_main_menu(admin_user, webapp_url="https://example.com")
    admin_rows = [[btn.text for btn in row] for row in admin_kb.keyboard]
    assert ["📅 Расписание на день", "🗓 Годовое расписание"] in admin_rows
    assert admin_rows[-1] == ["👤 Сменить роль"]

    student_kb = build_main_menu(student_user, webapp_url="https://example.com")
    student_texts = {btn.text for row in student_kb.keyboard for btn in row}
    assert "📅 Расписание на день" not in student_texts
    assert "🗓 Годовое расписание" not in student_texts

    yr_kb = build_year_menu_keyboard()
    assert [btn.callback_data for row in yr_kb.inline_keyboard for btn in row] == [
        "year:data",
        "year:settings",
        "year:generate",
    ]

    # 2. _build_ops_panel buttons & 64-byte UTF-8 limit
    db_path = tmp_path / "bot_ops.db"
    repo = SchoolRepository(db_path)
    await repo.init_db()
    classes = [SchoolClass(name="5А"), SchoolClass(name="6А")]
    rooms = [Room(number="201", room_type="general"), Room(number="301", room_type="general")]
    teachers = [
        Teacher(name="Иванова", subjects=["Матем."], home_room="201"),
        Teacher(name="Петрова", subjects=["Рус.яз."], home_room="301"),
    ]
    curriculum = [CurriculumItem(class_name="5А", subject="Матем.", hours_per_week=1, teacher_1="Иванова")]
    await repo.replace_school_data(classes, rooms, teachers, curriculum)
    await repo.save_master_schedule(
        [
            ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Матем.", teacher_1="Иванова", room_1="201"),
            ScheduledLesson(day=0, global_slot=8, class_name="6А", subject="Рус.яз.", teacher_1="Петрова", room_1="301"),
        ],
        [],
    )

    date_str = "2026-12-07"
    _, panel_no_sh = await _build_ops_panel(repo, date_str)
    cbs_no_sh = [btn.callback_data for row in panel_no_sh.inline_keyboard for btn in row if btn.callback_data]
    assert not any(cb.startswith("ops_unshort:") for cb in cbs_no_sh)

    await repo.set_shortened_day(ShortenedDayConfig(date_str=date_str, lesson_minutes=30, max_lessons=4))
    _, panel_sh = await _build_ops_panel(repo, date_str)
    cbs_sh = [btn.callback_data for row in panel_sh.inline_keyboard for btn in row if btn.callback_data]
    for prefix in ("ops_tmenu:", "ops_build:", "ops_xlsx:", "ops_ovr:", "ops_short:", "ops_unshort:", "ops_pub:", "ops_rst:"):
        assert any(cb.startswith(prefix) for cb in cbs_sh), f"Missing {prefix} in ops panel"
    for cb in cbs_sh:
        assert len(cb.encode("utf-8")) <= 64

    # 3. Real frozen aiogram CallbackQuery & Message execution
    session = _RecordingSession()
    bot = Bot("123456:ABCdefGHIjklMNOpqrsTUVwxyz", session=session)
    try:
        tg_user = User(id=999, is_bot=False, first_name="Admin")
        tg_chat = Chat(id=999, type="private")
        base_msg = Message(
            message_id=10,
            date=1700000000,
            chat=tg_chat,
            from_user=tg_user,
            text="panel",
        ).as_(bot)

        def _make_cq(cq_id: str, data: str) -> CallbackQuery:
            return CallbackQuery(
                id=cq_id,
                from_user=tg_user,
                chat_instance="ci-1",
                message=base_msg,
                data=data,
            ).as_(bot)

        # cb_ops_toggle_teacher on real frozen CallbackQuery (no Pydantic ValidationError)
        await cb_ops_toggle_teacher(_make_cq("cq1", f"ops_tog:{date_str}:0:0"), admin_user, repo)
        assert await repo.get_absent_teachers(date_str) == ["Иванова"]
        edit_calls = [c for c in session.calls if isinstance(c, EditMessageText)]
        ans_calls = [c for c in session.calls if isinstance(c, AnswerCallbackQuery)]
        assert len(edit_calls) == 1 and len(ans_calls) == 1
        for row in edit_calls[-1].reply_markup.inline_keyboard:
            for btn in row:
                if btn.callback_data:
                    assert len(btn.callback_data.encode("utf-8")) <= 64

        # cb_ops_delete_override
        await repo.save_daily_overrides_batch(
            [
                DailyOverride(date_str=date_str, class_name="5А", day=0, global_slot=1, action="cancel", subject="Матем."),
                DailyOverride(date_str=date_str, class_name="5А", day=0, global_slot=2, action="cancel", subject="Рус.яз."),
            ]
        )
        await cb_ops_delete_override(_make_cq("cq2", f"ops_delov:{date_str}:0:1"), admin_user, repo)
        assert [(o.class_name, o.global_slot) for o in await repo.get_daily_overrides(date_str)] == [("5А", 2)]
        await cb_ops_delete_override(_make_cq("cq3", f"ops_delov:{date_str}:0:2"), admin_user, repo)
        assert await repo.get_daily_overrides(date_str) == []

        # cb_ops_unshort
        assert (await repo.get_shortened_day(date_str)) is not None
        await cb_ops_unshort(_make_cq("cq4", f"ops_unshort:{date_str}"), admin_user, repo)
        assert (await repo.get_shortened_day(date_str)) is None

        # cb_ops_export_xlsx
        await cb_ops_export_xlsx(_make_cq("cq5", f"ops_xlsx:{date_str}"), admin_user, repo)
        doc_calls = [c for c in session.calls if isinstance(c, SendDocument)]
        assert len(doc_calls) == 1
        assert doc_calls[0].document.filename == f"raspisanie_na_{date_str}.xlsx"
        assert load_workbook(io.BytesIO(doc_calls[0].document.data)).sheetnames == ["1 смена", "2 смена", "Изменения"]

        # cb_ops_reset (clear_day_all)
        await repo.save_daily_override(
            DailyOverride(date_str=date_str, class_name="5А", day=0, global_slot=1, action="cancel", subject="Матем.")
        )
        await repo.set_shortened_day(ShortenedDayConfig(date_str=date_str, lesson_minutes=30, max_lessons=4))
        await cb_ops_reset(_make_cq("cq6", f"ops_rst:{date_str}"), admin_user, repo)
        assert await repo.get_daily_overrides(date_str) == []
        assert await repo.get_absent_teachers(date_str) == []
        assert (await repo.get_shortened_day(date_str)) is None

        # msg_year_menu checklist
        year_msg = Message(
            message_id=20,
            date=1700000001,
            chat=tg_chat,
            from_user=tg_user,
            text="🗓 Годовое расписание",
        ).as_(bot)
        await msg_year_menu(year_msg, admin_user, repo)
        send_calls = [c for c in session.calls if isinstance(c, SendMessage)]
        assert len(send_calls) == 1
        yr_text = send_calls[0].text
        for item in ("Годовое расписание", "Классы:", "Кабинеты:", "Учителя:", "Учебный план:", "Проверка данных:", "Годовая сетка:", "Настройки:"):
            assert item in yr_text
        assert [b.callback_data for row in send_calls[0].reply_markup.inline_keyboard for b in row] == [
            "year:data",
            "year:settings",
            "year:generate",
        ]
    finally:
        await bot.session.close()


@pytest.mark.asyncio
async def test_stage05_substitutions_subject2_and_curriculum_mirror(tmp_path) -> None:
    token = "123456:ABCdefGHIjklMNOpqrsTUVwxyz"
    db_path = tmp_path / "stage05_webapp.db"
    repo = SchoolRepository(db_path)
    await repo.init_db()

    classes = [SchoolClass(name="10В")]
    rooms = [
        Room(number="409", floor=4, room_type="physics"),
        Room(number="414", floor=4, room_type="informatics"),
    ]
    teachers = [
        Teacher(name="Ф1", subjects=["Физика"], home_room="409"),
        Teacher(name="И1", subjects=["Информ."], home_room="414"),
    ]
    await repo.replace_school_data(classes, rooms, teachers, [])
    await repo.save_daily_override(
        DailyOverride(
            date_str="2026-12-07",
            class_name="10В",
            day=0,
            global_slot=1,
            action="replace",
            subject="Физика",
            subject_2="Информ.",
            is_split=True,
            new_teacher_1="Ф1",
            new_room_1="409",
            new_teacher_2="И1",
            new_room_2="414",
            reason="Замена",
        )
    )
    await repo.upsert_user(BotUser(user_id=999, role="admin", is_admin=True))

    cfg = Config(bot_token=token, admin_ids={999}, db_path=db_path)
    app = create_webapp(repo, cfg)
    admin_hdr = {"X-Telegram-Init-Data": build_test_init_data({"id": 999, "first_name": "Admin"}, token)}

    # GET /api/substitutions exposes subject_2 on overrides
    r_subs = await _dispatch(app, "GET", "/api/substitutions?date=2026-12-07")
    assert r_subs.status == 200
    subs_data = json.loads(r_subs.text)
    assert len(subs_data["overrides"]) == 1
    ov = subs_data["overrides"][0]
    assert "subject_2" in ov
    assert ov["subject_2"] == "Информ."

    # POST /api/admin/year/curriculum create_mirror=True creates swapped mirror_item on new split item
    r_mir = await _dispatch(
        app,
        "POST",
        "/api/admin/year/curriculum",
        headers=admin_hdr,
        json_body={
            "action": "upsert",
            "id": None,
            "class_name": "10В",
            "subject": "Физика",
            "subject_2": "Информ.",
            "hours_per_week": 3,
            "teacher_1": "Ф1",
            "teacher_2": "И1",
            "required_room_1": "409",
            "required_room_2": "414",
            "is_split": True,
            "is_paired": False,
            "max_per_day": 1,
            "fixed_day": 2,
            "fixed_slot": 3,
            "create_mirror": True,
        },
    )
    assert r_mir.status == 200, r_mir.text
    mir_data = json.loads(r_mir.text)
    assert mir_data["ok"] is True
    assert "mirror_item" in mir_data
    main_item = mir_data["item"]
    mirror_item = mir_data["mirror_item"]
    assert main_item["id"] is not None and mirror_item["id"] is not None and mirror_item["id"] != main_item["id"]
    assert main_item["subject"] == "Физика" and main_item["subject_2"] == "Информ."
    assert main_item["teacher_1"] == "Ф1" and main_item["teacher_2"] == "И1"
    assert main_item["required_room_1"] == "409" and main_item["required_room_2"] == "414"

    assert mirror_item["class_name"] == "10В"
    assert mirror_item["subject"] == "Информ." and mirror_item["subject_2"] == "Физика"
    assert mirror_item["teacher_1"] == "И1" and mirror_item["teacher_2"] == "Ф1"
    assert mirror_item["required_room_1"] == "414" and mirror_item["required_room_2"] == "409"
    assert mirror_item["hours_per_week"] == 3 and mirror_item["is_split"] is True
    assert mirror_item["max_per_day"] == 1 and mirror_item["fixed_day"] == 2 and mirror_item["fixed_slot"] == 3
    assert len(await repo.get_curriculum()) == 2

    # Updating existing item by id with create_mirror=True does NOT create mirror_item
    r_upd = await _dispatch(
        app,
        "POST",
        "/api/admin/year/curriculum",
        headers=admin_hdr,
        json_body={
            "action": "upsert",
            "id": main_item["id"],
            "class_name": "10В",
            "subject": "Физика",
            "subject_2": "Информ.",
            "hours_per_week": 4,
            "teacher_1": "Ф1",
            "teacher_2": "И1",
            "required_room_1": "409",
            "required_room_2": "414",
            "is_split": True,
            "create_mirror": True,
        },
    )
    assert r_upd.status == 200
    assert "mirror_item" not in json.loads(r_upd.text)
    assert len(await repo.get_curriculum()) == 2

    # Creating new item with identical subjects and create_mirror=True does NOT create mirror_item
    r_same = await _dispatch(
        app,
        "POST",
        "/api/admin/year/curriculum",
        headers=admin_hdr,
        json_body={
            "action": "upsert",
            "id": None,
            "class_name": "10В",
            "subject": "Ин.яз.",
            "subject_2": "Ин.яз.",
            "hours_per_week": 2,
            "teacher_1": "Ф1",
            "teacher_2": "И1",
            "is_split": True,
            "create_mirror": True,
        },
    )
    assert r_same.status == 200
    assert "mirror_item" not in json.loads(r_same.text)
    assert len(await repo.get_curriculum()) == 3


def test_stage05_webapp_ui_fixes_and_js_syntax(tmp_path) -> None:
    index_html, js_paths, js_parts, js_bundle, html = _read_webapp_static_sources()
    for marker in ("fbSubmitting", "lessonSubjLabel", "subject_2", "create_mirror"):
        assert marker in html, f"Missing UI fix marker: {marker}"

    assert "max-width: 52%" not in html
    user_pill_css = re.search(r"\.user-pill\s*\{([^}]*)\}", html)
    assert user_pill_css is not None
    assert "max-width: none" in user_pill_css.group(1)

    _assert_js_files_and_bundle_syntax(tmp_path, js_paths, js_bundle)
    scripts = re.findall(r"<script>\s*(.*?)\s*</script>", index_html, flags=re.DOTALL) or [*js_parts, js_bundle]
    assert len(scripts) >= 1
    node_bin = shutil.which("node")
    if node_bin:
        for idx, js_code in enumerate(scripts):
            js_file = tmp_path / f"webapp_inline_{idx}.js"
            js_file.write_text(js_code, encoding="utf-8")
            proc = subprocess.run([node_bin, "--check", str(js_file)], capture_output=True, text=True, check=False)
            assert proc.returncode == 0, proc.stderr


@pytest.mark.asyncio
async def test_stage07_static_cache_etag_304_and_gzip_middleware(tmp_path) -> None:
    token = "123456:ABCdefGHIjklMNOpqrsTUVwxyz"
    db_path = tmp_path / "stage07_http.db"
    repo = SchoolRepository(db_path)
    await repo.init_db()
    try:
        classes, rooms, teachers, cur = build_seed_data()
        sub_cls = [c for c in classes if c.name in ("5А", "6А")]
        sub_cur = [i for i in cur if i.class_name in ("5А", "6А")]
        used_t = {i.teacher_1 for i in sub_cur} | {i.teacher_2 for i in sub_cur if i.teacher_2}
        sub_tch = [t for t in teachers if t.name in used_t]
        await repo.replace_school_data(sub_cls, rooms, sub_tch, sub_cur)
        res = solve_schedule(sub_cls, rooms, sub_tch, sub_cur)
        assert res.success
        await repo.save_master_schedule(res.lessons, res.canteen_assignments)
        await repo.upsert_user(BotUser(user_id=999, role="admin", is_admin=True))

        cfg = Config(bot_token=token, admin_ids={999}, db_path=db_path)
        app = create_webapp(repo, cfg)
        admin_hdr = {"X-Telegram-Init-Data": build_test_init_data({"id": 999, "first_name": "Admin"}, token)}

        async with TestClient(TestServer(app), auto_decompress=False) as client:
            r_index = await client.get("/", headers={"Accept-Encoding": "identity"})
            assert r_index.status == 200
            assert r_index.headers.get("Cache-Control") == "no-cache"
            assert "accept-encoding" in r_index.headers.get("Vary", "").lower()
            assert "Content-Encoding" not in r_index.headers
            html_shell = await r_index.text()
            m_css = re.search(r"/static/app\.css\?v=([0-9a-f]+)", html_shell)
            m_js = re.search(r"/static/app\.js\?v=([0-9a-f]+)", html_shell)
            assert m_css is not None and m_js is not None
            assert m_css.group(1) == m_js.group(1)
            version = m_css.group(1)

            r_index_gz = await client.get("/", headers={"Accept-Encoding": "gzip"})
            assert r_index_gz.status == 200
            assert r_index_gz.headers.get("Content-Encoding") == "gzip"
            assert "accept-encoding" in r_index_gz.headers.get("Vary", "").lower()
            assert gzip.decompress(await r_index_gz.read()).decode("utf-8") == html_shell

            for asset_path, expected_suffix in (
                (f"/static/app.css?v={version}", "css"),
                (f"/static/app.js?v={version}", "js"),
            ):
                r_raw = await client.get(asset_path, headers={"Accept-Encoding": "identity"})
                assert r_raw.status == 200
                etag = r_raw.headers.get("ETag")
                assert etag == f'"{version}-{expected_suffix}"'
                assert r_raw.headers.get("Cache-Control") == "public, max-age=31536000, immutable"
                assert "accept-encoding" in r_raw.headers.get("Vary", "").lower()
                assert "Content-Encoding" not in r_raw.headers
                raw_bytes = await r_raw.read()

                r_gz = await client.get(asset_path, headers={"Accept-Encoding": "gzip"})
                assert r_gz.status == 200
                assert r_gz.headers.get("Content-Encoding") == "gzip"
                assert "accept-encoding" in r_gz.headers.get("Vary", "").lower()
                assert gzip.decompress(await r_gz.read()) == raw_bytes

                r_304 = await client.get(asset_path, headers={"If-None-Match": etag})
                assert r_304.status == 304
                assert await r_304.read() == b""
                assert r_304.headers.get("ETag") == etag
                assert r_304.headers.get("Cache-Control") == "public, max-age=31536000, immutable"

                r_304_weak = await client.get(asset_path, headers={"If-None-Match": f'W/{etag}'})
                assert r_304_weak.status == 304

            r_css_mod = await client.get("/static/css/app.css", headers={"Accept-Encoding": "identity"})
            assert r_css_mod.status == 200
            assert ".user-pill" in await r_css_mod.text()

            r_js_mod = await client.get("/static/js/01-core.js", headers={"Accept-Encoding": "identity"})
            assert r_js_mod.status == 200
            assert "lessonSubjLabel" in await r_js_mod.text()

            r_boot_raw = await client.get("/api/bootstrap", headers={**admin_hdr, "Accept-Encoding": "identity"})
            assert r_boot_raw.status == 200
            assert r_boot_raw.content_type == "application/json"
            assert "Content-Encoding" not in r_boot_raw.headers
            assert "accept-encoding" in r_boot_raw.headers.get("Vary", "").lower()
            boot_raw_bytes = await r_boot_raw.read()
            assert len(boot_raw_bytes) >= 1024

            r_boot_gz = await client.get("/api/bootstrap", headers={**admin_hdr, "Accept-Encoding": "gzip"})
            assert r_boot_gz.status == 200
            assert r_boot_gz.content_type == "application/json"
            assert r_boot_gz.headers.get("Content-Encoding") == "gzip"
            assert "accept-encoding" in r_boot_gz.headers.get("Vary", "").lower()
            boot_decompressed = gzip.decompress(await r_boot_gz.read())
            assert boot_decompressed == boot_raw_bytes
            assert json.loads(boot_decompressed)["stats"]["classes"] == 2

            r_health_gz = await client.get("/api/health", headers={"Accept-Encoding": "gzip"})
            assert r_health_gz.status == 200
            assert "Content-Encoding" not in r_health_gz.headers
            assert json.loads(await r_health_gz.read()) == {"ok": True}
    finally:
        await repo.close()
