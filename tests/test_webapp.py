from __future__ import annotations

import asyncio
import base64
import io
import json
from urllib.parse import quote

import pytest
from aiogram.types import BufferedInputFile
from aiohttp import web
from aiohttp.base_protocol import BaseProtocol
from aiohttp.streams import StreamReader
from aiohttp.test_utils import make_mocked_request
from openpyxl import load_workbook


class _FakeBot:
    def __init__(self) -> None:
        self.sent_docs: list[tuple[int, BufferedInputFile, str | None]] = []
        self.sent_msgs: list[tuple[int, str]] = []

    async def send_document(self, chat_id: int, document: BufferedInputFile, caption: str | None = None, **kwargs):
        self.sent_docs.append((chat_id, document, caption))

    async def send_message(self, chat_id: int, text: str, **kwargs):
        self.sent_msgs.append((chat_id, text))

from src.config import Config
from src.data.school_seed import build_seed_data
from src.db.repository import SchoolRepository
from src.domain.models import BotUser
from src.services.canteen import build_canteen_schedule
from src.solver.scheduler import solve_schedule
from src.webapp.auth import build_test_init_data, validate_init_data
from src.webapp.server import create_webapp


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

    r_idx = await _dispatch(app, "GET", "/")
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
    assert json.loads(r_subs.text)["shortened"]["max_lessons"] == 4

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
    assert json.loads(r_yr.text)["stats"]["classes"] == 2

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
