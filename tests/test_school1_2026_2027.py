from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from aiohttp.test_utils import make_mocked_request

from src.config import Config
from src.db.repository import SchoolRepository
from src.domain.school1_2026_2027 import (
    OFFICIAL_SCHOOL1_CANTEEN_2026_2027,
    OFFICIAL_SCHOOL1_HOMEROOM_2026_2027,
    SCHOOL1_COMPENSATION_DAYS_2026_2027,
    get_calendar_status,
)
from src.services.excel_io import parse_excel_upload
from src.services.schedule_view import date_to_weekday
from src.solver.validator import validate_school_data
from src.webapp.server import create_webapp


async def _dispatch(app, method: str, path: str):
    req = make_mocked_request(method, path, app=app)
    match_info = await app.router.resolve(req)
    req._match_info = match_info
    return await match_info.handler(req)


def test_official_homeroom_and_canteen_cover_all_45_classes() -> None:
    assert len(OFFICIAL_SCHOOL1_HOMEROOM_2026_2027) == 45
    assert len(set(OFFICIAL_SCHOOL1_HOMEROOM_2026_2027.values())) == 45

    shifts = OFFICIAL_SCHOOL1_CANTEEN_2026_2027["shifts"]
    s1_classes = [c for row in shifts["1"] for c in row["classes"]]  # type: ignore[index]
    s2_classes = [c for row in shifts["2"] for c in row["classes"]]  # type: ignore[index]

    assert len(s1_classes) == len(set(s1_classes)) == 23
    assert len(s2_classes) == len(set(s2_classes)) == 22
    assert set(s1_classes) | set(s2_classes) == set(OFFICIAL_SCHOOL1_HOMEROOM_2026_2027.keys())


def test_compensation_days_route_to_monday() -> None:
    assert len(SCHOOL1_COMPENSATION_DAYS_2026_2027) == 4
    for d_str in ("2026-11-07", "2027-02-20", "2027-05-15", "2027-05-26"):
        assert date_to_weekday(d_str) == 0
        st = get_calendar_status(d_str)
        assert st["kind"] == "compensation"
        assert st["compensation"] is not None

    with pytest.raises(ValueError):
        date_to_weekday("2026-11-14")


@pytest.mark.asyncio
async def test_bells_api_returns_calendar_and_official_canteen(tmp_path: Path) -> None:
    repo = SchoolRepository(tmp_path / "school1_test.db")
    await repo.init_db()
    cfg = Config(bot_token="123456:TESTTOKEN", db_path=tmp_path / "school1_test.db")
    app = create_webapp(repo, cfg)
    resp = await _dispatch(app, "GET", "/api/bells?date=2026-11-07")
    assert resp.status == 200
    data = json.loads(resp.text)
    assert "calendar" in data
    assert "official_canteen" in data
    assert data["calendar"]["selected_status"]["kind"] == "compensation"
    assert data["calendar"]["selected_status"]["compensation"]["replaces"] == "02.11.2026 (Пн)"

    tpl_resp = await _dispatch(app, "GET", "/api/export/template.xlsx?mode=school1")
    assert tpl_resp.status == 200
    assert "shablon_school1_2026_2027_real.xlsx" in tpl_resp.headers.get("Content-Disposition", "")


def test_school1_real_workbook_parses_and_validates() -> None:
    xlsx_path = Path(__file__).resolve().parents[1] / "data" / "shablon_school1_2026_2027_real.xlsx"
    assert xlsx_path.exists()

    parsed = parse_excel_upload(xlsx_path.read_bytes())
    assert parsed.errors == []
    assert len(parsed.classes) == 45
    assert len(parsed.rooms) >= 40
    assert len(parsed.curriculum) >= 700

    for item in parsed.curriculum:
        assert not re.match(r"^\d{2}\.\d{2}", item.subject)
        assert item.subject not in {"---", "(индивидуальныйпроект)"}

    val = validate_school_data(parsed.classes, parsed.rooms, parsed.teachers, parsed.curriculum)
    assert val.errors == []
