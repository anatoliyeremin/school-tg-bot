from __future__ import annotations

import io
import zipfile

from openpyxl import load_workbook

from src.data.school_seed import build_seed_data
from src.domain.models import DailyOverride
from src.services.excel_io import (
    export_schedule_workbook,
    export_substitutions_workbook,
    generate_template_workbook,
    parse_csv_or_zip_upload,
    parse_excel_upload,
)
from src.solver.scheduler import solve_schedule


def test_excel_template_roundtrip() -> None:
    empty_bytes = generate_template_workbook(prefilled=False)
    empty_parsed = parse_excel_upload(empty_bytes)
    assert not empty_parsed.errors
    assert len(empty_parsed.classes) == 2

    seed_bytes = generate_template_workbook(prefilled=True)
    seed_parsed = parse_excel_upload(seed_bytes)
    assert not seed_parsed.errors
    orig_cls, orig_rooms, orig_teachers, orig_cur = build_seed_data()
    assert len(seed_parsed.classes) == len(orig_cls) == 45
    assert len(seed_parsed.rooms) == len(orig_rooms)
    assert len(seed_parsed.teachers) == len(orig_teachers)
    assert len(seed_parsed.curriculum) == len(orig_cur)


def test_zip_csv_upload() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("классы.csv", "Класс;Количество\n5А;25\n")
        zf.writestr("кабинеты.csv", "Номер;Этаж;Тип\n203;2;general\n")
        zf.writestr("учителя.csv", "ФИО;Предметы;Кабинет\nИванова Е.А.;Рус.яз.;203\n")
        zf.writestr("учебный_план.csv", "Класс;Предмет;Часов;Учитель_1\n5А;Рус.яз.;3;Иванова Е.А.\n")
    parsed = parse_csv_or_zip_upload("school_csv.zip", buf.getvalue())
    assert not parsed.errors
    assert len(parsed.classes) == 1
    assert len(parsed.curriculum) == 1


def test_export_schedule_and_substitutions_workbooks() -> None:
    # Solve a small schedule and export both master workbook and substitutions workbook
    cls, rooms, teachers, cur = build_seed_data()
    small_cls = [c for c in cls if c.name in ("5А", "6А")]
    small_cur = [i for i in cur if i.class_name in ("5А", "6А")]
    used_t = {i.teacher_1 for i in small_cur} | {i.teacher_2 for i in small_cur if i.teacher_2}
    small_t = [t for t in teachers if t.name in used_t]

    res = solve_schedule(small_cls, rooms, small_t, small_cur)
    assert res.success

    xlsx = export_schedule_workbook(res.lessons, small_cls, small_t, rooms, res.canteen_assignments)
    wb = load_workbook(io.BytesIO(xlsx))
    assert set(wb.sheetnames) == {"1 смена", "2 смена", "По параллелям", "Учителя", "Кабинеты", "Столовая", "Звонки"}
    ws_s1 = wb["1 смена"]
    assert len(ws_s1.merged_cells.ranges) > 0
    assert any(ws_s1.cell(r, 4).value for r in range(4, 20))

    ovs = [
        DailyOverride(
            date_str="2026-12-07",
            class_name="5А",
            day=0,
            global_slot=2,
            action="replace",
            subject="Рус.яз.",
            new_teacher_1="Петрова О.В.",
            new_room_1="204",
            reason="Болезнь",
        )
    ]
    sub_xlsx = export_substitutions_workbook("2026-12-07", ovs, ["Иванова Е.А."])
    wb_sub = load_workbook(io.BytesIO(sub_xlsx))
    assert "Лист замен" in wb_sub.sheetnames
