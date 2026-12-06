from __future__ import annotations

import io
import zipfile

from openpyxl import load_workbook

from src.data.school_seed import build_seed_data
from src.domain.bells import get_day_bells
from src.domain.models import CurriculumItem, DailyOverride, Room, ScheduledLesson, SchoolClass, ShortenedDayConfig, Teacher
from src.services.excel_io import (
    export_day_schedule_workbook,
    export_schedule_workbook,
    export_substitutions_workbook,
    generate_template_workbook,
    parse_csv_or_zip_upload,
    parse_excel_upload,
)
from src.services.schedule_view import apply_overrides_and_shortened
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


def test_export_day_schedule_workbook_shifts_split_highlight_and_shortened() -> None:
    classes = [SchoolClass(name="5А"), SchoolClass(name="6А")]
    class_map = {c.name: c for c in classes}
    master_day = [
        ScheduledLesson(day=0, global_slot=1, class_name="5А", subject="Матем.", teacher_1="Иванова Е.А.", room_1="201"),
        ScheduledLesson(
            day=0, global_slot=2, class_name="5А", subject="Ин.яз.",
            teacher_1="Англ1 А.А.", room_1="115",
            is_split=True, subject_2="Ин.яз.", teacher_2="Англ2 Б.Б.", room_2="117",
        ),
        ScheduledLesson(day=0, global_slot=3, class_name="5А", subject="Рус.яз.", teacher_1="Русова Т.В.", room_1="203"),
        ScheduledLesson(day=0, global_slot=4, class_name="5А", subject="Биология", teacher_1="Био М.С.", room_1="204"),
        ScheduledLesson(day=0, global_slot=5, class_name="5А", subject="Ф/К", teacher_1="Физ К.О.", room_1="243"),
        ScheduledLesson(day=0, global_slot=8, class_name="6А", subject="История", teacher_1="Историков П.П.", room_1="301"),
        ScheduledLesson(day=0, global_slot=9, class_name="6А", subject="Матем.", teacher_1="Мат В.Н.", room_1="302"),
        ScheduledLesson(day=0, global_slot=10, class_name="6А", subject="Геогр.", teacher_1="Гео Л.А.", room_1="303"),
        ScheduledLesson(day=0, global_slot=11, class_name="6А", subject="Физика", teacher_1="Физ А.В.", room_1="304"),
        ScheduledLesson(day=0, global_slot=12, class_name="6А", subject="Литер.", teacher_1="Лит И.И.", room_1="305"),
    ]
    overrides = [
        DailyOverride(
            date_str="2026-12-07",
            class_name="5А",
            day=0,
            global_slot=1,
            action="replace",
            subject="Матем.",
            new_teacher_1="Заменова С.И.",
            new_room_1="205",
            reason="Болезнь",
        )
    ]

    eff, bells = apply_overrides_and_shortened(master_day, overrides, None, class_map)
    day_xlsx = export_day_schedule_workbook(
        "2026-12-07", eff, bells, classes, overrides, ["Иванова Е.А."]
    )
    wb = load_workbook(io.BytesIO(day_xlsx))
    assert wb.sheetnames == ["1 смена", "2 смена", "Изменения"]

    ws_s1 = wb["1 смена"]
    ws_s2 = wb["2 смена"]
    ws_chg = wb["Изменения"]

    assert ws_s1.cell(3, 3).value == "5А"
    assert ws_s2.cell(3, 3).value == "6А"
    assert ws_s1.max_row == 19  # 8 slots (rows 4..19)
    assert ws_s2.max_row == 17  # 7 slots (rows 4..17)

    # Substituted lesson at slot 1 (rows 4-5) gets amber _WARN_FILL (FEF3C7)
    assert ws_s1.cell(4, 3).value == "Матем. 205"
    assert ws_s1.cell(5, 3).value == "Заменова С.И."
    assert ws_s1.cell(4, 3).fill.fill_type == "solid"
    assert str(ws_s1.cell(4, 3).fill.fgColor.rgb).endswith("FEF3C7")
    assert str(ws_s1.cell(5, 3).fill.fgColor.rgb).endswith("FEF3C7")

    # Split lesson at slot 2 (rows 6-7)
    assert ws_s1.cell(6, 3).value == "Ин.яз. 115/117"
    assert ws_s1.cell(7, 3).value == "Англ1 / Англ2"

    # Shift 2 slot 8 (2nd slot row pair = rows 6-7)
    assert ws_s2.cell(6, 3).value == "История 301"
    assert ws_s2.cell(7, 3).value == "Историков П.П."

    # "Изменения" sheet contents
    chg_rows = [list(r) for r in ws_chg.iter_rows(values_only=True)]
    assert chg_rows[0][0] == "Лист замен и изменений на 2026-12-07"
    assert "Иванова Е.А." in str(chg_rows[1][0])
    assert ["Класс", "Смена", "Урок", "Действие", "Предмет", "Учитель (новый)", "Кабинет", "Причина"] in chg_rows
    assert ["5А", 1, 1, "Замена", "Матем.", "Заменова С.И.", "205", "Болезнь"] in chg_rows

    # Shortened day truncation (30 min, max 4 lessons)
    sh_cfg = ShortenedDayConfig(date_str="2026-12-07", lesson_minutes=30, max_lessons=4)
    eff_sh, bells_sh = apply_overrides_and_shortened(master_day, overrides, sh_cfg, class_map)
    sh_xlsx = export_day_schedule_workbook(
        "2026-12-07", eff_sh, bells_sh, classes, overrides, ["Иванова Е.А."], shortened_cfg=sh_cfg
    )
    wb_sh = load_workbook(io.BytesIO(sh_xlsx))
    ws1_sh = wb_sh["1 смена"]
    ws2_sh = wb_sh["2 смена"]
    ws_chg_sh = wb_sh["Изменения"]

    assert "СОКРАЩЁННЫЙ ДЕНЬ" in str(ws1_sh.cell(1, 1).value)
    assert ws1_sh.max_row == 11  # 4 slots (rows 4..11)
    assert ws1_sh.cell(4, 2).value == "08:00–08:30"
    assert all(ws1_sh.cell(r, 3).value != "Ф/К 243" for r in range(4, ws1_sh.max_row + 1))

    assert ws2_sh.max_row == 11  # 4 slots (local 1..4 = global 8..11)
    assert [ws2_sh.cell(r, 1).value for r in (4, 6, 8, 10)] == ["1.", "2.", "3.", "4."]
    assert all(ws2_sh.cell(r, 3).value != "Литер. 305" for r in range(4, ws2_sh.max_row + 1))

    chg_sh_text = " ".join(str(cell) for row in ws_chg_sh.iter_rows(values_only=True) for cell in row if cell)
    assert "30 мин" in chg_sh_text and "4 ур." in chg_sh_text


def test_subject2_column_roundtrip_and_slash_autoparse() -> None:
    classes = [SchoolClass(name="10В")]
    rooms = [
        Room(number="409", floor=4, room_type="physics"),
        Room(number="414", floor=4, room_type="informatics"),
        Room(number="243", floor=2, room_type="gym", capacity=2),
    ]
    teachers = [
        Teacher(name="Физ Г.П.", home_room="409"),
        Teacher(name="Инф В.И.", home_room="414"),
        Teacher(name="Физрук О.О.", home_room="243"),
    ]
    curriculum = [
        CurriculumItem(
            class_name="10В",
            subject="Физика",
            subject_2="Информ.",
            hours_per_week=3,
            teacher_1="Физ Г.П.",
            is_split=True,
            teacher_2="Инф В.И.",
        ),
        CurriculumItem(
            class_name="10В",
            subject="Ин.яз.",
            subject_2="Ин.яз.",
            hours_per_week=2,
            teacher_1="Физ Г.П.",
            is_split=True,
            teacher_2="Инф В.И.",
        ),
        CurriculumItem(
            class_name="10В",
            subject="Ф/К",
            hours_per_week=2,
            teacher_1="Физрук О.О.",
        ),
    ]

    tpl_bytes = generate_template_workbook(classes=classes, rooms=rooms, teachers=teachers, curriculum=curriculum)
    wb = load_workbook(io.BytesIO(tpl_bytes))
    ws_cur = wb["Учебный_план"]
    assert ws_cur.cell(1, 13).value == "Предмет_2"
    assert ws_cur.cell(2, 13).value == "Информ."
    assert ws_cur.cell(3, 13).value in (None, "")
    assert ws_cur.cell(4, 13).value in (None, "")

    parsed = parse_excel_upload(tpl_bytes)
    assert not parsed.errors
    p0, p1, p2 = parsed.curriculum
    assert p0.subject == "Физика" and p0.subject_2 == "Информ." and p0.is_split is True
    assert p1.subject == "Ин.яз." and p1.subject_2 == "Ин.яз." and p1.is_split is True
    assert p2.subject == "Ф/К" and p2.subject_2 is None and p2.is_split is False

    seed_parsed = parse_excel_upload(generate_template_workbook(prefilled=True))
    assert not seed_parsed.errors
    assert any(
        i.class_name == "10В" and i.subject == "Физика" and i.subject_2 == "Информ." and i.is_split
        for i in seed_parsed.curriculum
    )
    assert any(
        i.class_name == "11В" and i.subject == "Физика" and i.subject_2 == "Информ." and i.is_split
        for i in seed_parsed.curriculum
    )

    # Test slash auto-parse & strict protection of Ф/К and short (<2 char) tokens
    ws_cur.delete_rows(2, ws_cur.max_row)
    rows_to_test = [
        ["10В", "Физика / Информ.", 3, "Физ Г.П.", "Нет", "Инф В.И.", "Нет", 2, "", "", "", "", ""],
        ["10В", "Ф/К", 2, "Физрук О.О.", "Нет", "", "Нет", 1, "", "", "", "", ""],
        ["10В", "ф/к", 1, "Физрук О.О.", "Нет", "", "Нет", 1, "", "", "", "", ""],
        ["10В", "А / Биология", 1, "Физ Г.П.", "Нет", "", "Нет", 1, "", "", "", "", ""],
        ["10В", "А/Б", 1, "Физ Г.П.", "Нет", "", "Нет", 1, "", "", "", "", ""],
        ["10В", "Химия", 2, "Физ Г.П.", "Нет", "Инф В.И.", "Нет", 2, "", "", "", "", "Биология"],
    ]
    for r in rows_to_test:
        ws_cur.append(r)

    buf = io.BytesIO()
    wb.save(buf)
    parsed_slash = parse_excel_upload(buf.getvalue())
    assert not parsed_slash.errors
    items = parsed_slash.curriculum
    assert len(items) == 6

    assert items[0].subject == "Физика" and items[0].subject_2 == "Информ." and items[0].is_split is True
    assert items[1].subject == "Ф/К" and items[1].subject_2 is None and items[1].is_split is False
    assert items[2].subject == "ф/к" and items[2].subject_2 is None and items[2].is_split is False
    assert items[3].subject == "А / Биология" and items[3].subject_2 is None and items[3].is_split is False
    assert items[4].subject == "А/Б" and items[4].subject_2 is None and items[4].is_split is False
    assert items[5].subject == "Химия" and items[5].subject_2 == "Биология" and items[5].is_split is True


def test_export_workbooks_display_subject_pair() -> None:
    classes = [SchoolClass(name="10В")]
    rooms = [
        Room(number="409", floor=4, room_type="physics"),
        Room(number="414", floor=4, room_type="informatics"),
    ]
    teachers = [
        Teacher(name="Громов П.Л.", home_room="409"),
        Teacher(name="Воронов И.С.", home_room="414"),
    ]
    les = ScheduledLesson(
        day=0,
        global_slot=1,
        class_name="10В",
        subject="Физика",
        teacher_1="Громов П.Л.",
        room_1="409",
        is_split=True,
        subject_2="Информ.",
        teacher_2="Воронов И.С.",
        room_2="414",
        is_substituted=True,
    )

    master_wb = load_workbook(io.BytesIO(export_schedule_workbook([les], classes, teachers, rooms, [])))
    ws_m1 = master_wb["1 смена"]
    assert ws_m1.cell(4, 4).value == "Физика / Информ. 409/414"
    assert ws_m1.cell(5, 4).value == "Громов / Воронов"
    ws_par = master_wb["По параллелям"]
    assert ws_par.cell(3, 3).value == "Физика / Информ.  409/414"

    ov = DailyOverride(
        date_str="2026-12-07",
        class_name="10В",
        day=0,
        global_slot=1,
        action="replace",
        subject="Физика",
        subject_2="Информ.",
        is_split=True,
        new_teacher_1="Громов П.Л.",
        new_room_1="409",
        new_teacher_2="Воронов И.С.",
        new_room_2="414",
        reason="Замена",
    )
    day_wb = load_workbook(
        io.BytesIO(export_day_schedule_workbook("2026-12-07", [les], get_day_bells(0), classes, [ov], ["Сафонов И.О."]))
    )
    assert day_wb["1 смена"].cell(4, 3).value == "Физика / Информ. 409/414"
    assert day_wb["1 смена"].cell(5, 3).value == "Громов / Воронов"
    chg_rows = [list(r) for r in day_wb["Изменения"].iter_rows(values_only=True)]
    assert ["10В", 1, 1, "Замена", "Физика / Информ.", "Громов П.Л. / Воронов И.С.", "409 / 414", "Замена"] in chg_rows

    sub_wb = load_workbook(io.BytesIO(export_substitutions_workbook("2026-12-07", [ov], ["Сафонов И.О."])))
    sub_rows = [list(r) for r in sub_wb["Лист замен"].iter_rows(values_only=True)]
    assert ["10В", 1, 1, "Замена", "Физика / Информ.", "Громов П.Л. / Воронов И.С.", "409 / 414", "Замена"] in sub_rows
