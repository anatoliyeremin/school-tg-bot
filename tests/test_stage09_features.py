from __future__ import annotations

import asyncio
from datetime import date, timedelta
import json
from pathlib import Path
import shutil
import subprocess

from aiohttp import web
from aiohttp.base_protocol import BaseProtocol
from aiohttp.streams import StreamReader
from aiohttp.test_utils import make_mocked_request
import pytest

from src.config import Config
from src.db.repository import SchoolRepository
from src.domain.models import (
    BotUser,
    CurriculumItem,
    Room,
    ScheduledLesson,
    SchoolClass,
    Teacher,
)
from src.services.schedule_edit import find_free_teachers_for_slot
from src.webapp.auth import build_test_init_data
from src.webapp.server import create_webapp


_TEST_TOKEN = "123456:ABCdefGHIjklMNOpqrsTUVwxyz"


async def _dispatch(
    app,
    method: str,
    path: str,
    *,
    headers: dict | None = None,
    json_body: dict | None = None,
    raw_body: bytes | None = None,
):
    payload = raw_body if raw_body is not None else b""
    hdrs = dict(headers or {})
    if json_body is not None:
        payload = json.dumps(json_body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    loop = asyncio.get_running_loop()
    reader = StreamReader(BaseProtocol(loop), max(2**16, len(payload) + 1024), loop=loop)
    reader.feed_data(payload)
    reader.feed_eof()
    req = make_mocked_request(method, path, headers=hdrs, payload=reader, app=app)
    return await app._handle(req)


def _build_multipart(fields: dict[str, str], files: dict[str, tuple[str, str, bytes]]) -> tuple[bytes, str]:
    boundary = "----Stage09Boundary7MA4YWxkTrZu0gW"
    chunks: list[bytes] = []
    for k, v in fields.items():
        chunks.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
            f"{v}\r\n".encode("utf-8")
        )
    for field_name, (filename, content_type, data) in files.items():
        chunks.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n".encode("utf-8")
            + data
            + b"\r\n"
        )
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _admin_headers(user_id: int = 999) -> dict[str, str]:
    return {"X-Telegram-Init-Data": build_test_init_data({"id": user_id, "first_name": "Admin"}, _TEST_TOKEN)}


def _user_headers(user_id: int = 111) -> dict[str, str]:
    return {"X-Telegram-Init-Data": build_test_init_data({"id": user_id, "first_name": "User"}, _TEST_TOKEN)}


def _next_weekday_iso(target_wd: int, *, start: date = date(2026, 9, 7)) -> str:
    cur = start
    while cur.weekday() != target_wd:
        cur += timedelta(days=1)
    return cur.isoformat()


async def _init_stage09_app(tmp_path: Path):
    db_path = tmp_path / "stage09.db"
    repo = SchoolRepository(db_path)
    await repo.init_db()

    classes = [
        SchoolClass(name="5А", grade=5, shift=1, max_lessons_per_day=6),
        SchoolClass(name="5Б", grade=5, shift=1, max_lessons_per_day=6),
    ]
    rooms = [
        Room(number="101", floor=1, room_type="general"),
        Room(number="102", floor=1, room_type="general"),
        Room(number="301", floor=3, room_type="informatics"),
        Room(number="302", floor=3, room_type="informatics"),
    ]
    teachers = [
        Teacher(name="Иванова А.А.", subjects=["Математика"], home_room="101", max_hours_per_day=6),
        Teacher(name="Математик Свободный", subjects=["Математика"], home_room="102", max_hours_per_day=6),
        Teacher(name="Историк Свободный", subjects=["История"], home_room="102", max_hours_per_day=6),
        Teacher(name="Учитель Занятый", subjects=["Математика"], home_room="102", max_hours_per_day=6),
        Teacher(name="Учитель Выходной", subjects=["Математика"], unavailable_days=[0], max_hours_per_day=6),
        Teacher(name="Учитель СлотЗапрет", subjects=["Математика"], unavailable_slots=["0:1"], max_hours_per_day=6),
        Teacher(name="Учитель Лимит1", subjects=["Математика"], max_hours_per_day=1),
        Teacher(name="Смирнов Д.Д.", subjects=["Информ."], home_room="301", max_hours_per_day=6),
        Teacher(name="Волкова Е.Е.", subjects=["Информ."], home_room="302", max_hours_per_day=6),
    ]
    curriculum = [
        CurriculumItem(class_name="5А", subject="Математика", hours_per_week=2, teacher_1="Иванова А.А."),
        CurriculumItem(class_name="5Б", subject="История", hours_per_week=1, teacher_1="Историк Свободный"),
    ]
    await repo.replace_school_data(classes, rooms, teachers, curriculum)

    lessons = [
        ScheduledLesson(
            class_name="5А",
            day=0,
            global_slot=1,
            subject="Математика",
            teacher_1="Иванова А.А.",
            room_1="101",
        ),
        ScheduledLesson(
            class_name="5Б",
            day=0,
            global_slot=1,
            subject="Математика",
            teacher_1="Учитель Занятый",
            room_1="102",
        ),
        ScheduledLesson(
            class_name="5Б",
            day=0,
            global_slot=2,
            subject="Математика",
            teacher_1="Учитель Лимит1",
            room_1="102",
        ),
        ScheduledLesson(
            class_name="5А",
            day=0,
            global_slot=2,
            subject="Информ.",
            is_split=True,
            teacher_1="Смирнов Д.Д.",
            room_1="301",
            teacher_2="Волкова Е.Е.",
            room_2="302",
        ),
    ]
    await repo.save_master_schedule(lessons, [])
    await repo.upsert_user(BotUser(user_id=999, role="admin", is_admin=True))
    await repo.upsert_user(BotUser(user_id=111, role="student", class_name="5А", is_admin=False))
    await repo.upsert_user(BotUser(user_id=222, role="student", class_name="5Б", is_admin=False))

    cfg = Config(bot_token=_TEST_TOKEN, admin_ids={999}, db_path=db_path)
    app = create_webapp(repo, cfg)
    return repo, app


# ---------------------------------------------------------------------------
# #23: Free Teachers & Change Teacher
# ---------------------------------------------------------------------------


def test_find_free_teachers_classification_and_reasons() -> None:
    teachers = [
        Teacher(name="А. Предметник", subjects=["Математика"]),
        Teacher(name="Б. ДругойПредмет", subjects=["История"]),
        Teacher(name="В. Отсутствует", subjects=["Математика"]),
        Teacher(name="Г. ЗанятВ5Б", subjects=["Математика"]),
        Teacher(name="Д. Выходной", subjects=["Математика"], unavailable_days=[0]),
        Teacher(name="Е. СлотЗапрет", subjects=["Математика"], unavailable_slots=["0:1"]),
        Teacher(name="Ж. ЛимитДня", subjects=["Математика"], max_hours_per_day=1),
        Teacher(name="З. ВтораяГруппа", subjects=["Математика"]),
    ]
    all_day_lessons = [
        ScheduledLesson(
            class_name="5А",
            day=0,
            global_slot=1,
            subject="Математика",
            is_split=True,
            teacher_1="А. Предметник",
            room_1="101",
            teacher_2="З. ВтораяГруппа",
            room_2="102",
        ),
        ScheduledLesson(
            class_name="5Б",
            day=0,
            global_slot=1,
            subject="Математика",
            teacher_1="Г. ЗанятВ5Б",
            room_1="103",
        ),
        ScheduledLesson(
            class_name="5Б",
            day=0,
            global_slot=2,
            subject="Математика",
            teacher_1="Ж. ЛимитДня",
            room_1="103",
        ),
    ]
    lessons_in_slot = [l for l in all_day_lessons if l.global_slot == 1]

    res = find_free_teachers_for_slot(
        lessons_in_slot,
        all_day_lessons,
        teachers,
        day=0,
        slot=1,
        subject="математика",
        current_teacher="А. Предметник",
        exclude_teacher="З. ВтораяГруппа",
        absent_teachers={"В. Отсутствует"},
    )

    assert [t["name"] for t in res["subject_specialists"]] == ["А. Предметник"]
    assert res["subject_specialists"][0]["is_current"] is True
    assert [t["name"] for t in res["other_free"]] == ["Б. ДругойПредмет"]
    assert res["total_free"] == 2

    reasons_by_name = {t["name"]: t["reason"] for t in res["busy_or_unavailable"]}
    assert "Ведёт урок в 5Б" in reasons_by_name["Г. ЗанятВ5Б"]
    assert reasons_by_name["В. Отсутствует"] == "Отсутствует"
    assert reasons_by_name["Д. Выходной"] == "Методический/выходной день"
    assert reasons_by_name["Е. СлотЗапрет"] == "Запрещённый слот"
    assert reasons_by_name["Ж. ЛимитДня"] == "Достигнут лимит часов/день"
    assert reasons_by_name["З. ВтораяГруппа"] == "Ведёт другую подгруппу"


async def test_webapp_free_teachers_and_change_teacher_day_and_master(tmp_path: Path) -> None:
    repo, app = await _init_stage09_app(tmp_path)
    try:
        mon_iso = _next_weekday_iso(0)

        with pytest.raises(web.HTTPForbidden):
            await _dispatch(
                app,
                "GET",
                "/api/admin/free-teachers?day=0&slot=1&subject=Математика",
                headers=_user_headers(),
            )

        r_ft = await _dispatch(
            app,
            "GET",
            "/api/admin/free-teachers?day=0&slot=1&subject=Математика&current_teacher=Иванова+А.А.",
            headers=_admin_headers(),
        )
        assert r_ft.status == 200
        ft_data = json.loads(r_ft.text)
        spec_names = {t["name"] for t in ft_data["subject_specialists"]}
        other_names = {t["name"] for t in ft_data["other_free"]}
        assert "Математик Свободный" in spec_names
        assert "Историк Свободный" in other_names

        # Validation failures (busy, unavail day, unavail slot, daily cap, same split teacher)
        r_busy = await _dispatch(
            app,
            "POST",
            "/api/admin/schedule/change-teacher",
            headers=_admin_headers(),
            json_body={
                "scope": "master",
                "class_name": "5А",
                "day": 0,
                "global_slot": 1,
                "new_teacher_1": "Учитель Занятый",
            },
        )
        assert r_busy.status == 400

        r_cap = await _dispatch(
            app,
            "POST",
            "/api/admin/schedule/change-teacher",
            headers=_admin_headers(),
            json_body={
                "scope": "master",
                "class_name": "5А",
                "day": 0,
                "global_slot": 1,
                "new_teacher_1": "Учитель Лимит1",
            },
        )
        assert r_cap.status == 400

        r_same_split = await _dispatch(
            app,
            "POST",
            "/api/admin/schedule/change-teacher",
            headers=_admin_headers(),
            json_body={
                "scope": "master",
                "class_name": "5А",
                "day": 0,
                "global_slot": 2,
                "group": 2,
                "new_teacher_2": "Смирнов Д.Д.",
            },
        )
        assert r_same_split.status == 400

        # Valid scope="day" change -> creates DailyOverride without altering master_schedule
        r_day = await _dispatch(
            app,
            "POST",
            "/api/admin/schedule/change-teacher",
            headers=_admin_headers(),
            json_body={
                "scope": "day",
                "date": mon_iso,
                "class_name": "5А",
                "global_slot": 1,
                "new_teacher_1": "Математик Свободный",
            },
        )
        assert r_day.status == 200
        ovs = await repo.get_daily_overrides(mon_iso, class_name="5А")
        assert len(ovs) == 1
        assert ovs[0].new_teacher_1 == "Математик Свободный"
        master_mon1 = next(
            l for l in await repo.get_master_schedule(class_name="5А", day=0) if l.global_slot == 1
        )
        assert master_mon1.teacher_1 == "Иванова А.А."

        # Valid scope="master" split group 2 change -> updates master_schedule.teacher_2
        r_master = await _dispatch(
            app,
            "POST",
            "/api/admin/schedule/change-teacher",
            headers=_admin_headers(),
            json_body={
                "scope": "master",
                "class_name": "5А",
                "day": 0,
                "global_slot": 2,
                "group": 2,
                "new_teacher_2": "Историк Свободный",
            },
        )
        assert r_master.status == 200
        master_mon2 = next(
            l for l in await repo.get_master_schedule(class_name="5А", day=0) if l.global_slot == 2
        )
        assert master_mon2.teacher_1 == "Смирнов Д.Д."
        assert master_mon2.teacher_2 == "Историк Свободный"
    finally:
        await repo.close()


# ---------------------------------------------------------------------------
# #28: Feedback Photo Attachments
# ---------------------------------------------------------------------------


async def test_webapp_feedback_multipart_photo_and_auth(tmp_path: Path) -> None:
    repo, app = await _init_stage09_app(tmp_path)
    try:
        png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4"
        body_ok, ctype_ok = _build_multipart(
            {"title": "Скрин расписания", "details": "Вот деталь", "category": "ui", "priority": "normal"},
            {"photo": ("screen.png", "image/png", png_bytes)},
        )
        r_up = await _dispatch(
            app,
            "POST",
            "/api/feedback",
            headers={**_user_headers(111), "Content-Type": ctype_ok},
            raw_body=body_ok,
        )
        assert r_up.status == 200
        created = json.loads(r_up.text)["item"]
        assert created["has_photo"] is True
        assert created["photo_url"] == f"/api/feedback/{created['id']}/photo"
        assert (tmp_path / "feedback_photos" / created["photo_path"]).is_file()

        # Owner can read photo
        r_owner = await _dispatch(app, "GET", created["photo_url"], headers=_user_headers(111))
        assert r_owner.status == 200
        assert r_owner.body == png_bytes

        # Admin can read photo
        r_adm = await _dispatch(app, "GET", created["photo_url"], headers=_admin_headers(999))
        assert r_adm.status == 200
        assert r_adm.body == png_bytes

        # Different non-admin user gets 403
        with pytest.raises(web.HTTPForbidden):
            await _dispatch(app, "GET", created["photo_url"], headers=_user_headers(222))

        # Invalid image bytes rejected with 400
        bad_body, bad_ctype = _build_multipart(
            {"title": "Не картинка"},
            {"photo": ("evil.txt", "text/plain", b"not an image")},
        )
        r_bad = await _dispatch(
            app,
            "POST",
            "/api/feedback",
            headers={**_user_headers(111), "Content-Type": bad_body and bad_ctype},
            raw_body=bad_body,
        )
        assert r_bad.status == 400

        # Oversized photo > 5MB rejected with 400
        big_body, big_ctype = _build_multipart(
            {"title": "Большой файл"},
            {"photo": ("big.png", "image/png", b"\x89PNG\r\n\x1a\n" + b"0" * (5 * 1024 * 1024 + 32))},
        )
        r_big = await _dispatch(
            app,
            "POST",
            "/api/feedback",
            headers={**_user_headers(111), "Content-Type": big_ctype},
            raw_body=big_body,
        )
        assert r_big.status == 400

        # Legacy JSON POST without photo still works
        r_json = await _dispatch(
            app,
            "POST",
            "/api/feedback",
            headers=_user_headers(111),
            json_body={"title": "Текстовая заметка", "category": "feature", "priority": "low"},
        )
        assert r_json.status == 200
        json_item = json.loads(r_json.text)["item"]
        assert json_item["has_photo"] is False
        assert json_item["photo_url"] == ""
    finally:
        await repo.close()


# ---------------------------------------------------------------------------
# #31: Interactive Year Solve Draft Preview / Apply / Discard
# ---------------------------------------------------------------------------


async def test_webapp_year_generate_preview_apply_and_discard(tmp_path: Path) -> None:
    repo, app = await _init_stage09_app(tmp_path)
    try:
        before_count = await repo.count_master_lessons()
        assert before_count == 4

        # Preview solve does NOT overwrite master_schedule
        r_prev1 = await _dispatch(
            app,
            "POST",
            "/api/admin/year/generate",
            headers=_admin_headers(),
            json_body={"preserve_days": False, "preview": True},
        )
        assert r_prev1.status == 200
        p1 = json.loads(r_prev1.text)
        assert p1["preview"] is True
        assert p1["draft_id"]
        assert p1["classes"] == ["5А", "5Б"]
        assert "5А" in p1["summary_by_class"]
        assert await repo.count_master_lessons() == 4

        # Discard leaves master_schedule untouched
        r_disc = await _dispatch(
            app,
            "POST",
            "/api/admin/year/generate/discard",
            headers=_admin_headers(),
            json_body={"draft_id": p1["draft_id"]},
        )
        assert r_disc.status == 200
        assert await repo.count_master_lessons() == 4

        # Second preview -> apply updates master_schedule (from 4 existing to 3 curriculum lessons)
        r_prev2 = await _dispatch(
            app,
            "POST",
            "/api/admin/year/generate",
            headers=_admin_headers(),
            json_body={"preserve_days": False, "preview": True},
        )
        assert r_prev2.status == 200
        draft_id2 = json.loads(r_prev2.text)["draft_id"]

        r_apply = await _dispatch(
            app,
            "POST",
            "/api/admin/year/generate/apply",
            headers=_admin_headers(),
            json_body={"draft_id": draft_id2},
        )
        assert r_apply.status == 200
        assert await repo.count_master_lessons() == 3

        # Re-applying consumed draft returns 404
        r_again = await _dispatch(
            app,
            "POST",
            "/api/admin/year/generate/apply",
            headers=_admin_headers(),
            json_body={"draft_id": draft_id2},
        )
        assert r_again.status == 404
    finally:
        await repo.close()


# ---------------------------------------------------------------------------
# #22–#31: Frontend JS Syntax & Node.js vm Runtime E2E
# ---------------------------------------------------------------------------


def test_frontend_stage09_js_syntax_and_vm_e2e() -> None:
    node_bin = shutil.which("node")
    assert node_bin is not None, "Node.js binary is required for Stage 09 JS verification"

    js_paths = sorted(Path("src/webapp/static/js").glob("0*.js"), key=lambda p: p.name)
    assert len(js_paths) >= 6
    for jp in js_paths:
        res = subprocess.run([node_bin, "--check", str(jp)], capture_output=True, text=True, check=False)
        assert res.returncode == 0, f"node --check failed for {jp}: {res.stderr}"

    bundled_js = "\n;\n".join(jp.read_text(encoding="utf-8") for jp in js_paths)
    chk_bundle = subprocess.run([node_bin, "--check", "-"], input=bundled_js, capture_output=True, text=True, check=False)
    assert chk_bundle.returncode == 0, f"node --check failed on bundle: {chk_bundle.stderr}"

    node_script = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const jsFiles = JSON.parse(process.argv[1]);

function makeStubEl(tag = 'div', id = '') {
  return {
    tagName: String(tag).toUpperCase(),
    id,
    className: '',
    innerHTML: '',
    textContent: '',
    value: '',
    style: {},
    dataset: {},
    children: [],
    classList: {
      add() {},
      remove() {},
      toggle() {},
      contains() { return false; },
    },
    addEventListener() {},
    removeEventListener() {},
    appendChild(child) { this.children.push(child); return child; },
    remove() {},
    querySelector() { return null; },
    querySelectorAll() { return []; },
    closest() { return null; },
    setAttribute() {},
    getAttribute() { return ''; },
    scrollIntoView() {},
  };
}

const byId = new Map();
const docStub = {
  body: makeStubEl('body'),
  getElementById(id) {
    if (!byId.has(id)) byId.set(id, makeStubEl('div', id));
    return byId.get(id);
  },
  createElement(tag) { return makeStubEl(tag); },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  addEventListener() {},
  removeEventListener() {},
};

const ctx = {
  console, Date, Math, JSON, Array, Object, String, Number, Boolean,
  Map, Set, RegExp, Error, Promise, URLSearchParams, URL: { createObjectURL() { return 'blob:test'; }, revokeObjectURL() {} },
  parseInt, parseFloat, isNaN, isFinite, encodeURIComponent, decodeURIComponent,
  setTimeout, clearTimeout,
  document: docStub,
  localStorage: { getItem() { return null; }, setItem() {} },
  Telegram: null,
  fetch: () => Promise.reject(new Error('offline')),
  open() {},
  addEventListener() {},
  removeEventListener() {},
};
ctx.window = ctx;
ctx.globalThis = ctx;
vm.createContext(ctx);
for (const filePath of jsFiles) {
  vm.runInContext(fs.readFileSync(filePath, 'utf8'), ctx, { filename: filePath });
}

function decodeHtml(s) {
  return String(s || '')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>');
}

function parseElementsByAttr(html, markerAttr) {
  const out = [];
  const tagRe = /<[a-zA-Z0-9]+\b[^>]*>/g;
  let tm;
  while ((tm = tagRe.exec(html)) !== null) {
    const tag = tm[0];
    if (!tag.includes(markerAttr)) continue;
    const ds = {};
    const attrRe = /data-([a-z0-9-]+)="([^"]*)"/g;
    let am;
    while ((am = attrRe.exec(tag)) !== null) {
      const camel = am[1].replace(/-([a-z0-9])/g, (_, ch) => ch.toUpperCase());
      ds[camel] = decodeHtml(am[2]);
    }
    out.push({ tag, dataset: ds });
  }
  return out;
}

const S = vm.runInContext('S', ctx);
S.boot = {
  user: { is_admin: true },
  is_admin: true,
  day_names: ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница'],
  day_short: ['Пн', 'Вт', 'Ср', 'Чт', 'Пт'],
  dates: ['2026-10-05', '2026-10-06', '2026-10-07'],
  day_activity: {},
  calendar_meta: { periods: [], compensation_days: [{ date: '2026-11-07', label: 'Перенос' }] },
  classes: [{ name: '5А', grade: 5, shift: 1 }],
  teachers: [{ name: 'Иванова А.А.' }, { name: 'Смирнов Д.Д.' }],
  rooms: [{ number: '101' }, { number: '301' }],
  settings: { sanpin_enabled: true, canteen_tables: 8 },
  stats: { classes: 1, rooms: 2, teachers: 2, lessons: 2 },
};

// 1. #22 Inline year editor (edit below item, new at top)
S.tab = 'admin';
S.yearTab = 'curriculum';
S.yearData = {
  classes: [{ name: '5А', shift: 1, max_lessons_per_day: 6, student_count: 25 }],
  rooms: [{ number: '101', floor: 1, room_type: 'general', capacity: 1, description: '' }],
  teachers: [{ name: 'Иванова А.А.', subjects: ['Математика'], home_room: '101', max_hours_per_day: 6, unavailable_days: [], unavailable_slots: [] }],
  curriculum: [
    { id: 10, class_name: '5А', subject: 'Математика', hours_per_week: 4, teacher_1: 'Иванова А.А.', is_split: false, is_paired: false },
    { id: 11, class_name: '5А', subject: 'История', hours_per_week: 2, teacher_1: 'Смирнов Д.Д.', is_split: false, is_paired: false },
  ],
  room_types: [{ key: 'general', label: 'Обычный' }],
  stats: { classes: 1, rooms: 1, teachers: 1, curriculum: 2, master_lessons: 2 },
  validation: { ready_steps: {}, is_valid: true, errors: [], warnings: [] },
};
S.yearEditObj = { kind: 'cur', isNew: false, data: JSON.parse(JSON.stringify(S.yearData.curriculum[0])) };
const adminHtmlInline = ctx.renderAdmin();
assert.strictEqual((adminHtmlInline.match(/id="yearEditForm"/g) || []).length, 1);
assert.ok(adminHtmlInline.includes('class="inline-editor-wrap"'));
const idxList = adminHtmlInline.indexOf('id="yearList"');
const idxForm = adminHtmlInline.indexOf('id="yearEditForm"');
assert.ok(idxForm > idxList, 'Inline editor must appear inside #yearList below the item, not at the top');

S.yearEditObj = { kind: 'cur', isNew: true, data: null };
const adminHtmlNew = ctx.renderAdmin();
assert.strictEqual((adminHtmlNew.match(/id="yearEditForm"/g) || []).length, 1);
assert.ok(adminHtmlNew.indexOf('id="yearEditForm"') < adminHtmlNew.indexOf('id="yearList"'));

// 2. #31 Year draft preview card in wizard & solve
S.yearTab = 'wizard';
S.yearDraft = {
  draft_id: 'draft123',
  classes: ['5А'],
  metrics: { total_lessons: 12, solve_time_sec: 0.4, window_count: 0 },
  warnings: [],
  summary_by_class: {
    '5А': {
      '0': [{ local_slot: 1, global_slot: 1, subject: 'Математика', teacher_1: 'Иванова А.А.', room_1: '101', is_split: false }],
      '1': [], '2': [], '3': [], '4': [],
    },
  },
};
S.yearDraftClass = '5А';
const wizHtml = ctx.buildYearWizardHtml(S.yearData);
assert.ok(wizHtml.includes('id="yearDraftPreviewCard"'));
assert.ok(wizHtml.includes('id="yearDraftClassSelect"'));
assert.ok(wizHtml.includes('data-action="applyYearDraft"'));
assert.ok(wizHtml.includes('data-action="discardYearDraft"'));

// 3. #23 Free teacher & #27 quick action extractors + #25 Class Week Grid + #26 reason banner
S.tab = 'sched';
S.mode = 'class';
S.selectedClass = '5А';
S.selectedDay = -1;
S.editMode = false;
S.schedData = {
  class: { name: '5А', shift: 1 },
  date: null,
  effective_day: null,
  days: [
    { day: 0, name: 'Понедельник', lessons: [{ day: 0, global_slot: 1, local_slot: 1, time: '08:00-08:40', subject: 'Математика', teacher_1: 'Иванова А.А.', room_1: '101', is_split: false }] },
    { day: 1, name: 'Вторник', lessons: [{ day: 1, global_slot: 1, local_slot: 1, time: '08:00-08:40', subject: 'История', teacher_1: 'Смирнов Д.Д.', room_1: '102', is_split: false }] },
    { day: 2, name: 'Среда', lessons: [] },
    { day: 3, name: 'Четверг', lessons: [] },
    { day: 4, name: 'Пятница', lessons: [] },
  ],
};
const weekHtml = ctx.buildSchedBodyHtml();
assert.ok(weekHtml.includes('id="classWeekGrid"'));
assert.ok(weekHtml.includes('data-pick-day="-1"'));
const ftEls = parseElementsByAttr(weekHtml, 'data-pick-free-teacher');
assert.ok(ftEls.length >= 2);
const ftCtx = ctx._extractFreeTeacherCtx(ftEls[0]);
assert.strictEqual(ftCtx.day, 0);
assert.strictEqual(ftCtx.slot, 1);
assert.strictEqual(ftCtx.teacher1, 'Иванова А.А.');
assert.strictEqual(ftCtx.scope, 'master');

const lqEls = parseElementsByAttr(weekHtml, 'data-lesson-quick');
assert.ok(lqEls.length >= 2);
const lqCtx = ctx._extractLessonQuickCtx(lqEls[0]);
assert.strictEqual(lqCtx.class_name, '5А');
assert.strictEqual(lqCtx.day, 0);
assert.strictEqual(lqCtx.slot, 1);

// Edit mode with invalid reason banner & help card (#25/#26)
S.editMode = true;
S.swapHelpOpen = true;
S.swapSource = { class_name: '5А', day: 0, slot: 1, subject: 'Математика', scope: 'master', date: '' };
S.swapTargets = {
  valid: [{ day: 1, slot: 2, kind: 'move', room_changes: [] }],
  invalid: [{ day: 1, slot: 1, reason: 'Смирнов Д.Д. занят в 5Б' }],
};
S.swapReasonMsg = { class_name: '5А', day: 1, slot: 1, reason: 'Смирнов Д.Д. занят в 5Б' };
const editWeekHtml = ctx.buildSchedBodyHtml();
assert.ok(editWeekHtml.includes('id="swapHelpCard"'));
assert.ok(editWeekHtml.includes('id="swapReasonBanner"'));
assert.ok(editWeekHtml.includes('data-sw-reason="Смирнов Д.Д. занят в 5Б"'));
assert.ok(editWeekHtml.includes('class="d-sw-badge">+1</span>'));

// 4. #29 & #30 Clean Day UI + Single Hero Date Selector + backward compat IDs
S.tab = 'subs';
S.selectedDate = '2026-10-05';
S.subsData = { date: '2026-10-05', absent_teachers: [], overrides: [], affected_count: 0 };
S.bellsData = { presets: [] };
const subsHtml = ctx.renderSubs();
assert.ok(subsHtml.includes('class="day-date-hero"'));
assert.ok(subsHtml.includes('id="calPickerTrigger"'));
assert.ok(subsHtml.includes('id="subDateSelect"'));
assert.ok(subsHtml.includes('id="dayDatePicker"'));
assert.ok(subsHtml.includes('class="day-actions-grid"'));
assert.strictEqual(ctx._stepSchoolIso('2026-10-09', 1), '2026-10-12'); // Fri -> Mon skipping weekend
assert.strictEqual(ctx._stepSchoolIso('2026-10-12', -1), '2026-10-09'); // Mon -> Fri

// 5. #28 Feedback photo upload & list button + draft title/details preservation
S.feedbackTab = 'new';
S.fbDraftTitle = 'Мой заголовок';
S.fbDraftDetails = 'Мои детали';
ctx.renderFeedbackSheet();
const fbHtmlNew = docStub.getElementById('feedbackSheet').innerHTML;
assert.ok(fbHtmlNew.includes('id="fbPhotoInput"'));
assert.ok(fbHtmlNew.includes('value="Мой заголовок"'));
assert.ok(fbHtmlNew.includes('>Мои детали</textarea>'));

S.feedbackTab = 'list';
S.feedbackItems = [{ id: 77, title: 'С фото', status: 'new', has_photo: true, photo_url: '/api/feedback/77/photo' }];
ctx.renderFeedbackSheet();
const fbHtmlList = docStub.getElementById('feedbackSheet').innerHTML;
assert.ok(fbHtmlList.includes('data-view-fb-photo="77"'));

// 6. Teacher split group 2 quick action & selectedDay=-1 normalization on mode switch
S.tab = 'sched';
S.mode = 'teacher';
S.selectedTeacher = 'Волкова Е.Е.';
S.selectedDay = 0;
S.editMode = false;
S.schedData = {
  teacher: { name: 'Волкова Е.Е.', home_room: '302', subjects: ['Информ.'] },
  date: null,
  effective_day: null,
  days: [
    { day: 0, name: 'Понедельник', lessons: [{ day: 0, global_slot: 2, local_slot: 2, shift: 1, time: '08:50-09:30', class_name: '5А', subject: 'Информ.', is_split: true, group: 2, room: '302', room_1: '301', room_2: '302' }] },
    { day: 1, name: 'Вторник', lessons: [] },
    { day: 2, name: 'Среда', lessons: [] },
    { day: 3, name: 'Четверг', lessons: [] },
    { day: 4, name: 'Пятница', lessons: [] },
  ],
};
const tchHtml = ctx.buildSchedBodyHtml();
const tchLqEls = parseElementsByAttr(tchHtml, 'data-lesson-quick');
assert.strictEqual(tchLqEls.length, 1);
const tchLqCtx = ctx._extractLessonQuickCtx(tchLqEls[0]);
assert.strictEqual(tchLqCtx.group, 2);
assert.strictEqual(tchLqCtx.teacher1, '');
assert.strictEqual(tchLqCtx.teacher2, 'Волкова Е.Е.');

S.selectedDay = -1;
S.mode = 'room';
S.selectedRoom = '101';
ctx.loadCurrentSchedule().catch(() => null);
assert.ok(S.selectedDay >= 0 && S.selectedDay <= 4, 'Leaving class week view must normalize selectedDay to 0..4');
"""

    run_vm = subprocess.run(
        [node_bin, "-e", node_script, json.dumps([str(p) for p in js_paths])],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run_vm.returncode == 0, f"Stage 09 Node vm test failed:\n{run_vm.stdout}\n{run_vm.stderr}"
