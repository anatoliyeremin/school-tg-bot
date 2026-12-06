from __future__ import annotations

import csv
import io
import zipfile
from dataclasses import dataclass, field

from datetime import datetime

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from src.data.school_seed import build_seed_data
from src.domain.bells import BellSlot, get_day_bells
from src.domain.constants import DAY_NAMES_RU, ROOM_TYPES, get_shift_for_grade, parse_grade_from_class_name
from src.domain.models import (
    CanteenAssignment,
    CurriculumItem,
    DailyOverride,
    Room,
    ScheduledLesson,
    SchoolClass,
    ShortenedDayConfig,
    SolverSettings,
    Teacher,
)
from src.services.schedule_view import _format_subject_pair

_DAY_TO_INDEX: dict[str, int] = {
    "0": 0, "пн": 0, "понедельник": 0,
    "1": 1, "вт": 1, "вторник": 1,
    "2": 2, "ср": 2, "среда": 2,
    "3": 3, "чт": 3, "четверг": 3,
    "4": 4, "пт": 4, "пятница": 4,
}

_HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
_HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)
_SUBHEADER_FILL = PatternFill("solid", fgColor="D9E1F2")
_WARN_FILL = PatternFill("solid", fgColor="FEF3C7")
_VD_FILL = PatternFill("solid", fgColor="FFF8E1")
_ALT_FILL = PatternFill("solid", fgColor="F9FAFB")
_DAY_COL_FILL = PatternFill("solid", fgColor="EDF2F7")
_PARALLEL_FILLS = [
    PatternFill("solid", fgColor="E2F0D9"),
    PatternFill("solid", fgColor="DDEBF7"),
    PatternFill("solid", fgColor="EAE4F7"),
    PatternFill("solid", fgColor="FCE4D6"),
]
_THIN_SIDE = Side(style="thin", color="D1D5DB")
_MED_DARK = Side(style="medium", color="374151")
_BORDER = Border(left=_THIN_SIDE, right=_THIN_SIDE, top=_THIN_SIDE, bottom=_THIN_SIDE)


@dataclass
class ParsedUploadResult:
    classes: list[SchoolClass] = field(default_factory=list)
    rooms: list[Room] = field(default_factory=list)
    teachers: list[Teacher] = field(default_factory=list)
    curriculum: list[CurriculumItem] = field(default_factory=list)
    settings: SolverSettings | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _style_header_row(ws, row_idx: int, col_count: int) -> None:
    for col in range(1, col_count + 1):
        cell = ws.cell(row=row_idx, column=col)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = _BORDER
    ws.row_dimensions[row_idx].height = 26


def _auto_fit_columns(ws, min_width: int = 12, max_width: int = 42) -> None:
    for col in ws.columns:
        col_letter = get_column_letter(col[0].column)
        longest = 0
        for cell in col:
            val = str(cell.value or "")
            for line in val.splitlines():
                if len(line) > longest:
                    longest = len(line)
        ws.column_dimensions[col_letter].width = max(min_width, min(max_width, longest + 4))


def _parse_bool(val: object) -> bool:
    if isinstance(val, bool):
        return val
    s = str(val or "").strip().lower()
    return s in {"1", "да", "yes", "true", "+", "y"}


def _parse_day_value(val: object) -> int | None:
    if val is None:
        return None
    s = str(val).strip().lower()
    if not s:
        return None
    if s in _DAY_TO_INDEX:
        return _DAY_TO_INDEX[s]
    raise ValueError(f"Неизвестный день недели '{val}' (ожидается Пн–Пт или 0–4)")


def _parse_days_list(val: object) -> list[int]:
    if val is None:
        return []
    s = str(val).strip()
    if not s:
        return []
    result: list[int] = []
    for part in s.replace(";", ",").split(","):
        part = part.strip()
        if part:
            d = _parse_day_value(part)
            if d is not None:
                result.append(d)
    return sorted(set(result))


def generate_template_workbook(
    prefilled: bool = False,
    *,
    classes: list[SchoolClass] | None = None,
    rooms: list[Room] | None = None,
    teachers: list[Teacher] | None = None,
    curriculum: list[CurriculumItem] | None = None,
    settings: SolverSettings | None = None,
) -> bytes:
    """Create a styled .xlsx input template (empty, demo 45-class seed, or populated from current DB)."""
    wb = Workbook()
    ws_info = wb.active
    ws_info.title = "Инструкция"
    instructions = [
        ("Шаблон исходных данных для школьного расписания", ""),
        ("Лист «Классы»", "Укажите названия классов (например 5А, 6Б, 10В). Смена (5,9,10,11 -> 1; 6,7,8 -> 2) и макс. уроков/день определяются автоматически."),
        ("Лист «Кабинеты»", "Номер кабинета, этаж, основной тип (general, gym, chemistry, physics, informatics, technology, foreign_lang, music, art, biology, obzr), доп. типы через запятую, вместимость (классов одновременно)."),
        ("Лист «Учителя»", "ФИО, предметы, закреплённый кабинет, макс. часов/день, желаемый выходной (Пн–Пт), лёгкие дни, недоступные дни, предпочт. смена, макс. часов/неделю, классное руководство."),
        ("Лист «Учебный_план»", "Класс, предмет, часов/неделю, Учитель 1, Деление (Да/Нет), Учитель 2, Пара (Да/Нет), Макс. в день, Фикс. день (Пн–Пт), Фикс. слот (1..13), Обяз_кабинет_1, Обяз_кабинет_2, Предмет_2 (для 2-й подгруппы, если отличается)."),
        ("Лист «Настройки»", "sanpin_enabled (Да/Нет), canteen_tables (число столов в столовой, по умолч. 8), solver_time_limit (сек)."),
    ]
    for r_idx, (title, desc) in enumerate(instructions, start=1):
        c1 = ws_info.cell(row=r_idx, column=1, value=title)
        c2 = ws_info.cell(row=r_idx, column=2, value=desc)
        c1.font = Font(bold=True, size=12 if r_idx == 1 else 10)
        c2.alignment = Alignment(wrap_text=True)
    ws_info.column_dimensions["A"].width = 28
    ws_info.column_dimensions["B"].width = 95

    if classes is not None and len(classes) > 0:
        has_data = True
        rooms = rooms or []
        teachers = teachers or []
        curriculum = curriculum or []
    elif prefilled:
        has_data = True
        classes, rooms, teachers, curriculum = build_seed_data()
    else:
        has_data = False
        classes, rooms, teachers, curriculum = [], [], [], []

    # 1. Классы
    ws_cls = wb.create_sheet("Классы")
    cls_headers = ["Класс", "Количество_учеников", "Смена_(авто)", "Макс_уроков_(авто)"]
    ws_cls.append(cls_headers)
    _style_header_row(ws_cls, 1, len(cls_headers))
    ws_cls.freeze_panes = "A2"
    if has_data:
        for c in classes:
            ws_cls.append([c.name, c.student_count, c.shift, c.max_lessons_per_day])
    else:
        ws_cls.append(["5А", 25, 1, 6])
        ws_cls.append(["6А", 25, 2, 6])
    _auto_fit_columns(ws_cls)

    # 2. Кабинеты
    ws_rooms = wb.create_sheet("Кабинеты")
    room_headers = ["Номер", "Этаж", "Тип_кабинета", "Доп_типы", "Вместимость", "Описание"]
    ws_rooms.append(room_headers)
    _style_header_row(ws_rooms, 1, len(room_headers))
    ws_rooms.freeze_panes = "A2"
    dv_rtype = DataValidation(type="list", formula1=f'"{",".join(ROOM_TYPES)}"', allow_blank=False)
    ws_rooms.add_data_validation(dv_rtype)
    dv_rtype.add("C2:C200")
    if has_data:
        for r in rooms:
            ws_rooms.append([r.number, r.floor, r.room_type, ", ".join(r.secondary_types), r.capacity, r.description])
    else:
        ws_rooms.append(["203", 2, "general", "", 1, "Русский язык и литература"])
        ws_rooms.append(["243", 2, "gym", "", 3, "Спортивный зал"])
    _auto_fit_columns(ws_rooms)

    # 3. Учителя
    ws_t = wb.create_sheet("Учителя")
    t_headers = [
        "ФИО", "Предметы", "Закрепленный_кабинет", "Макс_часов_в_день",
        "Желаемый_выходной", "Легкие_дни", "Недоступные_дни", "Предпочт_смена",
        "Макс_часов_в_неделю", "Классное_руководство",
    ]
    ws_t.append(t_headers)
    _style_header_row(ws_t, 1, len(t_headers))
    ws_t.freeze_panes = "A2"
    day_names_csv = "Пн,Вт,Ср,Чт,Пт"
    dv_day = DataValidation(type="list", formula1=f'"{day_names_csv}"', allow_blank=True)
    ws_t.add_data_validation(dv_day)
    dv_day.add("E2:E200")
    if has_data:
        day_short = {0: "Пн", 1: "Вт", 2: "Ср", 3: "Чт", 4: "Пт"}
        for t in teachers:
            ws_t.append([
                t.name,
                ", ".join(t.subjects),
                t.home_room or "",
                t.max_hours_per_day,
                day_short[t.preferred_day_off] if t.preferred_day_off is not None else "",
                ", ".join(day_short[d] for d in t.preferred_light_days),
                ", ".join(day_short[d] for d in t.unavailable_days),
                t.preferred_shift or "",
                t.max_hours_per_week if t.max_hours_per_week is not None else "",
                t.homeroom_class or "",
            ])
    else:
        ws_t.append(["Иванова Е.А.", "Рус.яз., Литерат.", "203", 7, "Пт", "", "", 1, 25, "5А"])
    _auto_fit_columns(ws_t)

    # 4. Учебный_план
    ws_cur = wb.create_sheet("Учебный_план")
    cur_headers = [
        "Класс", "Предмет", "Часов_в_неделю", "Учитель_1", "Деление",
        "Учитель_2", "Пара", "Макс_в_день", "Фикс_день", "Фикс_слот",
        "Обяз_кабинет_1", "Обяз_кабинет_2", "Предмет_2",
    ]
    ws_cur.append(cur_headers)
    _style_header_row(ws_cur, 1, len(cur_headers))
    ws_cur.freeze_panes = "A2"
    dv_bool = DataValidation(type="list", formula1='"Да,Нет"', allow_blank=True)
    ws_cur.add_data_validation(dv_bool)
    dv_bool.add("E2:E2000")
    dv_bool.add("G2:G2000")
    if has_data:
        day_short = {0: "Пн", 1: "Вт", 2: "Ср", 3: "Чт", 4: "Пт"}
        for item in curriculum:
            subj_2_val = item.subject_2 if (item.subject_2 and item.subject_2 != item.subject) else ""
            ws_cur.append([
                item.class_name,
                item.subject,
                item.hours_per_week,
                item.teacher_1,
                "Да" if item.is_split else "Нет",
                item.teacher_2 or "",
                "Да" if item.is_paired else "Нет",
                item.max_per_day,
                day_short[item.fixed_day] if item.fixed_day is not None else "",
                item.fixed_slot if item.fixed_slot is not None else "",
                item.required_room_1 or "",
                item.required_room_2 or "",
                subj_2_val,
            ])
    else:
        ws_cur.append(["5А", "Рус.яз.", 5, "Иванова Е.А.", "Нет", "", "Нет", 2, "", "", "", "", ""])
    _auto_fit_columns(ws_cur)
    ws_cur.column_dimensions["M"].width = max(ws_cur.column_dimensions["M"].width or 0, 16)

    # 5. Настройки
    ws_cfg = wb.create_sheet("Настройки")
    ws_cfg.append(["Параметр", "Значение"])
    _style_header_row(ws_cfg, 1, 2)
    cfg = settings or SolverSettings()
    ws_cfg.append(["sanpin_enabled", "Да" if cfg.sanpin_enabled else "Нет"])
    ws_cfg.append(["canteen_tables", cfg.canteen_tables])
    ws_cfg.append(["solver_time_limit", cfg.solver_time_limit])
    _auto_fit_columns(ws_cfg)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _parse_rows_into_result(
    res: ParsedUploadResult,
    *,
    cls_rows: list[list[object]] | None = None,
    room_rows: list[list[object]] | None = None,
    teacher_rows: list[list[object]] | None = None,
    cur_rows: list[list[object]] | None = None,
    cfg_rows: list[list[object]] | None = None,
) -> None:
    if cls_rows:
        for r_idx, row in enumerate(cls_rows, start=2):
            if not row or not str(row[0] or "").strip():
                continue
            try:
                name = str(row[0]).strip()
                cnt = int(row[1]) if len(row) > 1 and str(row[1] or "").strip() else 25
                res.classes.append(SchoolClass(name=name, student_count=cnt))
            except Exception as exc:
                res.errors.append(f"Классы (строка {r_idx}): {exc}")

    if room_rows:
        for r_idx, row in enumerate(room_rows, start=2):
            if not row or not str(row[0] or "").strip():
                continue
            try:
                num = str(row[0]).strip()
                floor = int(row[1]) if len(row) > 1 and str(row[1] or "").strip() else 1
                rtype = str(row[2]).strip() if len(row) > 2 and str(row[2] or "").strip() else "general"
                sec_raw = str(row[3] or "") if len(row) > 3 else ""
                sec_types = [p.strip() for p in sec_raw.replace(";", ",").split(",") if p.strip()]
                cap = int(row[4]) if len(row) > 4 and str(row[4] or "").strip() else 1
                desc = str(row[5] or "").strip() if len(row) > 5 else ""
                res.rooms.append(Room(number=num, floor=floor, room_type=rtype, secondary_types=sec_types, capacity=cap, description=desc))
            except Exception as exc:
                res.errors.append(f"Кабинеты (строка {r_idx}): {exc}")

    if teacher_rows:
        for r_idx, row in enumerate(teacher_rows, start=2):
            if not row or not str(row[0] or "").strip():
                continue
            try:
                name = str(row[0]).strip()
                subj_raw = str(row[1] or "") if len(row) > 1 else ""
                subjects = [s.strip() for s in subj_raw.replace(";", ",").split(",") if s.strip()]
                home_room = str(row[2]).strip() if len(row) > 2 and str(row[2] or "").strip() else None
                max_hrs = int(row[3]) if len(row) > 3 and str(row[3] or "").strip() else 7
                pref_off = _parse_day_value(row[4]) if len(row) > 4 else None
                light_days = _parse_days_list(row[5]) if len(row) > 5 else []
                unavail_days = _parse_days_list(row[6]) if len(row) > 6 else []
                pref_shift = int(row[7]) if len(row) > 7 and str(row[7] or "").strip() else None
                max_week = int(row[8]) if len(row) > 8 and str(row[8] or "").strip() else None
                homeroom = str(row[9]).strip() if len(row) > 9 and str(row[9] or "").strip() else None
                res.teachers.append(
                    Teacher(
                        name=name,
                        subjects=subjects,
                        home_room=home_room,
                        max_hours_per_day=max_hrs,
                        max_hours_per_week=max_week,
                        homeroom_class=homeroom,
                        preferred_day_off=pref_off,
                        preferred_light_days=light_days,
                        unavailable_days=unavail_days,
                        preferred_shift=pref_shift,
                    )
                )
            except Exception as exc:
                res.errors.append(f"Учителя (строка {r_idx}): {exc}")

    if cur_rows:
        for r_idx, row in enumerate(cur_rows, start=2):
            if not row or not str(row[0] or "").strip():
                continue
            try:
                cls_name = str(row[0]).strip()
                subj = str(row[1] or "").strip()
                hrs = int(row[2])
                t1 = str(row[3] or "").strip()
                is_split = _parse_bool(row[4]) if len(row) > 4 else False
                t2 = str(row[5]).strip() if len(row) > 5 and str(row[5] or "").strip() else None
                is_paired = _parse_bool(row[6]) if len(row) > 6 else False
                max_day = int(row[7]) if len(row) > 7 and str(row[7] or "").strip() else 2
                f_day = _parse_day_value(row[8]) if len(row) > 8 else None
                f_slot = int(row[9]) if len(row) > 9 and str(row[9] or "").strip() else None
                req_r1 = str(row[10]).strip() if len(row) > 10 and str(row[10] or "").strip() else None
                req_r2 = str(row[11]).strip() if len(row) > 11 and str(row[11] or "").strip() else None
                raw_subj2 = str(row[12]).strip() if len(row) > 12 and str(row[12] or "").strip() else None

                if raw_subj2 is not None:
                    if raw_subj2 != subj:
                        subj2 = raw_subj2
                        is_split = True
                    else:
                        subj2 = subj if is_split else None
                elif "/" in subj and subj.strip().upper() != "Ф/К":
                    part1, part2 = subj.split("/", 1)
                    p1, p2 = part1.strip(), part2.strip()
                    if len(p1) >= 2 and len(p2) >= 2:
                        subj = p1
                        subj2 = p2
                        is_split = True
                    else:
                        subj2 = subj if is_split else None
                else:
                    subj2 = subj if is_split else None

                res.curriculum.append(
                    CurriculumItem(
                        class_name=cls_name,
                        subject=subj,
                        hours_per_week=hrs,
                        teacher_1=t1,
                        is_split=is_split,
                        teacher_2=t2,
                        subject_2=subj2,
                        is_paired=is_paired,
                        max_per_day=max_day,
                        fixed_day=f_day,
                        fixed_slot=f_slot,
                        required_room_1=req_r1,
                        required_room_2=req_r2,
                    )
                )
            except Exception as exc:
                res.errors.append(f"Учебный_план (строка {r_idx}): {exc}")

    if cfg_rows:
        sanpin = False
        tables = 8
        t_limit = 25
        for row in cfg_rows:
            if not row or not row[0]:
                continue
            key = str(row[0]).strip().lower()
            val = row[1] if len(row) > 1 else ""
            if key == "sanpin_enabled":
                sanpin = _parse_bool(val)
            elif key == "canteen_tables" and str(val).strip():
                tables = int(val)
            elif key == "solver_time_limit" and str(val).strip():
                t_limit = int(val)
        res.settings = SolverSettings(sanpin_enabled=sanpin, canteen_tables=tables, solver_time_limit=t_limit)


def parse_excel_upload(file_bytes: bytes) -> ParsedUploadResult:
    res = ParsedUploadResult()
    try:
        wb = load_workbook(io.BytesIO(file_bytes), data_only=True)
    except Exception as exc:
        res.errors.append(f"Не удалось прочитать Excel-файл: {exc}")
        return res

    required_sheets = ("Классы", "Кабинеты", "Учителя", "Учебный_план")
    for name in required_sheets:
        if name not in wb.sheetnames:
            res.errors.append(f"В файле отсутствует обязательный лист «{name}».")
    if res.errors:
        return res

    def read_sheet(sheet_name: str) -> list[list[object]]:
        ws = wb[sheet_name]
        rows = list(ws.iter_rows(min_row=2, values_only=True))
        return [list(r) for r in rows]

    _parse_rows_into_result(
        res,
        cls_rows=read_sheet("Классы"),
        room_rows=read_sheet("Кабинеты"),
        teacher_rows=read_sheet("Учителя"),
        cur_rows=read_sheet("Учебный_план"),
        cfg_rows=read_sheet("Настройки") if "Настройки" in wb.sheetnames else None,
    )
    return res


def _decode_csv_bytes(raw: bytes) -> list[list[object]]:
    text = raw.decode("utf-8-sig", errors="replace")
    sample = text[:1024]
    delimiter = ";" if sample.count(";") > sample.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows = list(reader)
    return [list(r) for r in rows[1:]] if len(rows) > 1 else []


def parse_csv_or_zip_upload(filename: str, file_bytes: bytes) -> ParsedUploadResult:
    res = ParsedUploadResult()
    lower = filename.lower()
    if lower.endswith(".zip"):
        try:
            with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                kwargs: dict[str, list[list[object]]] = {}
                for member in zf.namelist():
                    m_low = member.lower()
                    if not m_low.endswith(".csv"):
                        continue
                    rows = _decode_csv_bytes(zf.read(member))
                    if "класс" in m_low or "class" in m_low:
                        kwargs["cls_rows"] = rows
                    elif "кабин" in m_low or "room" in m_low:
                        kwargs["room_rows"] = rows
                    elif "учител" in m_low or "teacher" in m_low:
                        kwargs["teacher_rows"] = rows
                    elif "план" in m_low or "curric" in m_low:
                        kwargs["cur_rows"] = rows
                _parse_rows_into_result(res, **kwargs)
                if not (res.classes and res.rooms and res.teachers and res.curriculum):
                    res.errors.append("ZIP должен содержать CSV-файлы: классы, кабинеты, учителя, учебный_план.")
        except Exception as exc:
            res.errors.append(f"Ошибка чтения ZIP с CSV: {exc}")
        return res

    res.errors.append(
        "Один CSV-файл не содержит все 4 таблицы (Классы, Кабинеты, Учителя, Учебный_план). "
        "Загрузите заполненный .xlsx шаблон или .zip архив с 4 CSV-файлами."
    )
    return res


def _short_teacher(name: str | None) -> str:
    if not name:
        return ""
    return name.strip()


def _format_cell_lesson(les: ScheduledLesson) -> tuple[str, str]:
    """Return (top_line: bold subject + room, bottom_line: teacher(s))."""
    subj_txt = _format_subject_pair(les.subject, les.subject_2, les.is_split)
    if les.is_split and les.teacher_2:
        rooms = f"{les.room_1}/{les.room_2}" if les.room_2 and les.room_2 != les.room_1 else les.room_1
        top = f"{subj_txt} {rooms}".strip()
        t1 = les.teacher_1.split()[0] if les.teacher_1 else ""
        t2 = les.teacher_2.split()[0] if les.teacher_2 else ""
        bottom = f"{t1} / {t2}".strip(" /")
        return top, bottom
    top = f"{subj_txt} {les.room_1}".strip()
    return top, _short_teacher(les.teacher_1)


def _is_vd_subject(subject: str) -> bool:
    s = subject.lower()
    return "вд" in s or "разговор" in s or "горизонт" in s


def _safe_merge(ws, min_row: int, max_row: int, min_col: int, max_col: int) -> None:
    if max_row > min_row or max_col > min_col:
        ws.merge_cells(start_row=min_row, start_column=min_col, end_row=max_row, end_column=max_col)


def _apply_region_border(
    ws,
    min_row: int,
    max_row: int,
    min_col: int,
    max_col: int,
    *,
    bottom_side: Side | None = None,
) -> None:
    for r in range(min_row, max_row + 1):
        b_side = bottom_side if (bottom_side is not None and r == max_row) else _THIN_SIDE
        for c in range(min_col, max_col + 1):
            ws.cell(row=r, column=c).border = Border(
                left=_THIN_SIDE,
                right=_THIN_SIDE,
                top=_THIN_SIDE,
                bottom=b_side,
            )


def _configure_landscape_print(ws, *, title_rows: str | None = None) -> None:
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    if title_rows:
        ws.print_title_rows = title_rows


def export_schedule_workbook(
    lessons: list[ScheduledLesson],
    classes: list[SchoolClass],
    teachers: list[Teacher],
    rooms: list[Room],
    canteen: list[CanteenAssignment],
    title: str = "Общее расписание школы",
) -> bytes:
    """Export complete school schedule combining СУНЦ 2-row matrix + official parallel PDF blocks."""
    wb = Workbook()
    first_sheet = wb.active
    first_sheet.title = "1 смена"

    lessons_map: dict[tuple[str, int, int], ScheduledLesson] = {
        (l.class_name, l.day, l.global_slot): l for l in lessons
    }

    def fill_shift_sheet(ws, shift: int) -> None:
        shift_classes = sorted(
            [c for c in classes if c.shift == shift],
            key=lambda c: (c.grade, c.name),
        )
        grades_lbl = "5, 9, 10, 11 классы" if shift == 1 else "6, 7, 8 классы"
        total_cols = max(4, 3 + len(shift_classes))

        # Row 1: Banner
        banner_cell = ws.cell(row=1, column=1, value=f"{shift} СМЕНА — {title.upper()} ({grades_lbl})")
        banner_cell.fill = _HEADER_FILL
        banner_cell.font = Font(color="FFFFFF", bold=True, size=13)
        banner_cell.alignment = Alignment(horizontal="center", vertical="center")
        for c in range(2, total_cols + 1):
            ws.cell(row=1, column=c).fill = _HEADER_FILL
        _safe_merge(ws, 1, 1, 1, total_cols)
        ws.row_dimensions[1].height = 28

        if not shift_classes:
            ws.cell(row=2, column=1, value="Нет классов в этой смене").font = Font(italic=True, color="6B7280")
            return

        # Row 2: Parallel group headers
        p_lbl = ws.cell(row=2, column=1, value="Параллели")
        p_lbl.fill = _SUBHEADER_FILL
        p_lbl.font = Font(bold=True, size=9, color="374151")
        p_lbl.alignment = Alignment(horizontal="center", vertical="center")
        for c in (2, 3):
            ws.cell(row=2, column=c).fill = _SUBHEADER_FILL
        _safe_merge(ws, 2, 2, 1, 3)

        col_idx = 4
        grade_idx = 0
        distinct_grades: list[int] = []
        for cls in shift_classes:
            if not distinct_grades or distinct_grades[-1] != cls.grade:
                distinct_grades.append(cls.grade)
        for g in distinct_grades:
            group_cols = [c for c in shift_classes if c.grade == g]
            start_c = col_idx
            end_c = col_idx + len(group_cols) - 1
            fill = _PARALLEL_FILLS[grade_idx % len(_PARALLEL_FILLS)]
            cell = ws.cell(row=2, column=start_c, value=f"{g} классы")
            cell.fill = fill
            cell.font = Font(bold=True, size=10, color="1F2937")
            cell.alignment = Alignment(horizontal="center", vertical="center")
            for cc in range(start_c, end_c + 1):
                ws.cell(row=2, column=cc).fill = fill
                ws.cell(row=2, column=cc).border = _BORDER
            _safe_merge(ws, 2, 2, start_c, end_c)
            col_idx = end_c + 1
            grade_idx += 1
        _apply_region_border(ws, 2, 2, 1, 3)
        ws.row_dimensions[2].height = 22

        # Row 3: Column headers
        fixed_headers = ["День", "№", "Время"]
        for i, h in enumerate(fixed_headers, start=1):
            hc = ws.cell(row=3, column=i, value=h)
            hc.fill = _SUBHEADER_FILL
            hc.font = Font(bold=True, size=10, color="111827")
            hc.alignment = Alignment(horizontal="center", vertical="center")
            hc.border = _BORDER
        for c_offset, cls in enumerate(shift_classes):
            cc = ws.cell(row=3, column=4 + c_offset, value=cls.name)
            cc.fill = _SUBHEADER_FILL
            cc.font = Font(bold=True, size=11, color="111827")
            cc.alignment = Alignment(horizontal="center", vertical="center")
            cc.border = _BORDER
        ws.row_dimensions[3].height = 24
        ws.freeze_panes = "D4"

        slot_range = list(range(1, 9)) if shift == 1 else list(range(7, 14))
        row_cursor = 4
        subj_font = Font(bold=True, size=9.5, color="111827")
        teach_font = Font(size=8.5, color="4B5563")
        day_font = Font(bold=True, size=10, color="1F2937")
        num_font = Font(bold=True, size=9.5, color="1F2937")
        time_font = Font(size=8.5, color="374151")

        for d in range(5):
            bells = get_day_bells(d)
            day_start_row = row_cursor
            for slot_pos, s in enumerate(slot_range):
                top_r = row_cursor
                bot_r = row_cursor + 1
                is_last_slot = slot_pos == len(slot_range) - 1
                local_num = s if shift == 1 else (s - 7)
                b = bells.get(s)

                c_num = ws.cell(row=top_r, column=2, value=f"{local_num}.")
                c_num.font = num_font
                c_num.alignment = Alignment(horizontal="center", vertical="center")
                _safe_merge(ws, top_r, bot_r, 2, 2)

                c_time = ws.cell(row=top_r, column=3, value=b.time_range if b else "")
                c_time.font = time_font
                c_time.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                _safe_merge(ws, top_r, bot_r, 3, 3)

                for c_offset, cls in enumerate(shift_classes):
                    col_n = 4 + c_offset
                    les = lessons_map.get((cls.name, d, s))
                    top_cell = ws.cell(row=top_r, column=col_n)
                    bot_cell = ws.cell(row=bot_r, column=col_n)
                    if les:
                        top_txt, bot_txt = _format_cell_lesson(les)
                        top_cell.value = top_txt
                        bot_cell.value = bot_txt
                        top_cell.font = subj_font
                        bot_cell.font = teach_font
                        if les.is_substituted:
                            fill = _WARN_FILL
                        elif _is_vd_subject(les.subject):
                            fill = _VD_FILL
                        else:
                            fill = _ALT_FILL if slot_pos % 2 == 1 else None
                    else:
                        top_cell.value = ""
                        bot_cell.value = ""
                        fill = _ALT_FILL if slot_pos % 2 == 1 else None

                    if fill is not None:
                        top_cell.fill = fill
                        bot_cell.fill = fill
                    top_cell.alignment = Alignment(horizontal="center", vertical="bottom", wrap_text=True)
                    bot_cell.alignment = Alignment(horizontal="center", vertical="top", wrap_text=True)

                ws.row_dimensions[top_r].height = 17
                ws.row_dimensions[bot_r].height = 15
                _apply_region_border(
                    ws,
                    top_r,
                    bot_r,
                    2,
                    total_cols,
                    bottom_side=_MED_DARK if is_last_slot else None,
                )
                row_cursor += 2

            day_end_row = row_cursor - 1
            d_cell = ws.cell(row=day_start_row, column=1, value=DAY_NAMES_RU[d])
            d_cell.font = day_font
            d_cell.fill = _DAY_COL_FILL
            d_cell.alignment = Alignment(horizontal="center", vertical="center", text_rotation=90)
            for rr in range(day_start_row + 1, day_end_row + 1):
                ws.cell(row=rr, column=1).fill = _DAY_COL_FILL
            _safe_merge(ws, day_start_row, day_end_row, 1, 1)
            _apply_region_border(ws, day_start_row, day_end_row, 1, 1, bottom_side=_MED_DARK)

        ws.column_dimensions["A"].width = 4.8
        ws.column_dimensions["B"].width = 4.5
        ws.column_dimensions["C"].width = 13.0
        for c_offset in range(len(shift_classes)):
            ws.column_dimensions[get_column_letter(4 + c_offset)].width = 16.5
        _configure_landscape_print(ws, title_rows="1:3")

    fill_shift_sheet(first_sheet, 1)
    ws_s2 = wb.create_sheet("2 смена")
    fill_shift_sheet(ws_s2, 2)

    # По параллелям (печатная матрица в стиле официальных PDF школы)
    ws_par = wb.create_sheet("По параллелям")
    by_grade: dict[int, list[SchoolClass]] = {}
    for c in sorted(classes, key=lambda x: (x.grade, x.name)):
        by_grade.setdefault(c.grade, []).append(c)

    blocks_spec: list[tuple[str, int, list[SchoolClass]]] = []
    for g in sorted(by_grade):
        if g in (10, 11):
            continue
        blocks_spec.append((f"{g} классы", get_shift_for_grade(g), by_grade[g]))
    c10 = by_grade.get(10, [])
    c11 = by_grade.get(11, [])
    if c10 or c11:
        if len(c10) + len(c11) <= 10:
            blocks_spec.append(("10–11 классы", 1, c10 + c11))
        else:
            if c10:
                blocks_spec.append(("10 классы", 1, c10))
            if c11:
                blocks_spec.append(("11 классы", 1, c11))

    # Order blocks nicely: Shift 1 (5, 9, 10-11) then Shift 2 (6, 7, 8)
    blocks_spec.sort(key=lambda item: (item[1], item[2][0].grade if item[2] else 0))

    par_row = 1
    max_par_cols = 2
    for blk_title, shift, blk_classes in blocks_spec:
        if not blk_classes:
            continue
        total_blk_cols = 2 + len(blk_classes)
        max_par_cols = max(max_par_cols, total_blk_cols)

        hdr = ws_par.cell(row=par_row, column=1, value=f"{shift} СМЕНА — {blk_title.upper()}")
        hdr.fill = _HEADER_FILL
        hdr.font = Font(color="FFFFFF", bold=True, size=11)
        hdr.alignment = Alignment(horizontal="center", vertical="center")
        for c in range(2, total_blk_cols + 1):
            ws_par.cell(row=par_row, column=c).fill = _HEADER_FILL
        _safe_merge(ws_par, par_row, par_row, 1, total_blk_cols)
        ws_par.row_dimensions[par_row].height = 24
        par_row += 1

        # Class names header
        for c_i, label in enumerate(["День", "№"] + [c.name for c in blk_classes], start=1):
            hc = ws_par.cell(row=par_row, column=c_i, value=label)
            hc.fill = _SUBHEADER_FILL
            hc.font = Font(bold=True, size=10, color="111827")
            hc.alignment = Alignment(horizontal="center", vertical="center")
            hc.border = _BORDER
        ws_par.row_dimensions[par_row].height = 22
        par_row += 1

        slot_range = list(range(1, 9)) if shift == 1 else list(range(7, 14))
        for d in range(5):
            day_start = par_row
            for slot_pos, s in enumerate(slot_range):
                local_num = s if shift == 1 else (s - 7)
                c_num = ws_par.cell(row=par_row, column=2, value=f"{local_num}.")
                c_num.font = Font(bold=True, size=9, color="1F2937")
                c_num.alignment = Alignment(horizontal="center", vertical="center")

                for c_off, cls in enumerate(blk_classes):
                    cell = ws_par.cell(row=par_row, column=3 + c_off)
                    les = lessons_map.get((cls.name, d, s))
                    if les:
                        rooms_txt = f"{les.room_1}/{les.room_2}" if (les.is_split and les.room_2 and les.room_2 != les.room_1) else les.room_1
                        subj_txt = _format_subject_pair(les.subject, les.subject_2, les.is_split)
                        cell.value = f"{subj_txt}  {rooms_txt}".strip()
                        cell.font = Font(size=9, bold=_is_vd_subject(les.subject), color="111827")
                        if les.is_substituted:
                            cell.fill = _WARN_FILL
                        elif _is_vd_subject(les.subject):
                            cell.fill = _VD_FILL
                    else:
                        cell.value = ""
                    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

                ws_par.row_dimensions[par_row].height = 20
                is_last = slot_pos == len(slot_range) - 1
                _apply_region_border(
                    ws_par,
                    par_row,
                    par_row,
                    2,
                    total_blk_cols,
                    bottom_side=_MED_DARK if is_last else None,
                )
                par_row += 1

            day_end = par_row - 1
            d_cell = ws_par.cell(row=day_start, column=1, value=DAY_NAMES_RU[d])
            d_cell.font = Font(bold=True, size=9.5, color="1F2937")
            d_cell.fill = _DAY_COL_FILL
            d_cell.alignment = Alignment(horizontal="center", vertical="center", text_rotation=90)
            for rr in range(day_start + 1, day_end + 1):
                ws_par.cell(row=rr, column=1).fill = _DAY_COL_FILL
            _safe_merge(ws_par, day_start, day_end, 1, 1)
            _apply_region_border(ws_par, day_start, day_end, 1, 1, bottom_side=_MED_DARK)

        par_row += 1  # Spacer row between parallel blocks

    ws_par.column_dimensions["A"].width = 4.6
    ws_par.column_dimensions["B"].width = 4.5
    for cc in range(3, max_par_cols + 1):
        ws_par.column_dimensions[get_column_letter(cc)].width = 16.5
    _configure_landscape_print(ws_par)

    # Учителя
    ws_t = wb.create_sheet("Учителя")
    ws_t.append(["Учитель", "День", "Урок", "Время", "Класс", "Предмет", "Кабинет"])
    _style_header_row(ws_t, 1, 7)
    ws_t.freeze_panes = "A2"
    for t in sorted(teachers, key=lambda x: x.name):
        t_lessons = sorted(
            [l for l in lessons if l.teacher_1 == t.name or l.teacher_2 == t.name],
            key=lambda l: (l.day, l.global_slot),
        )
        for l in t_lessons:
            shift = get_shift_for_grade(parse_grade_from_class_name(l.class_name))
            local_num = l.global_slot if shift == 1 else (l.global_slot - 7)
            b = get_day_bells(l.day).get(l.global_slot)
            room = l.room_1 if l.teacher_1 == t.name else (l.room_2 or l.room_1)
            subj = l.subject if l.teacher_1 == t.name else (l.subject_2 or l.subject)
            ws_t.append([t.name, DAY_NAMES_RU[l.day], local_num, b.time_range if b else "", l.class_name, subj, room])
    _auto_fit_columns(ws_t)
    _configure_landscape_print(ws_t, title_rows="1:1")

    # Кабинеты
    ws_r = wb.create_sheet("Кабинеты")
    ws_r.append(["Кабинет", "Этаж", "Тип", "День", "Глоб_слот", "Класс", "Предмет", "Учитель"])
    _style_header_row(ws_r, 1, 8)
    ws_r.freeze_panes = "A2"
    for r in sorted(rooms, key=lambda x: (x.floor, x.number)):
        r_lessons = sorted(
            [l for l in lessons if l.room_1 == r.number or l.room_2 == r.number],
            key=lambda l: (l.day, l.global_slot),
        )
        for l in r_lessons:
            teacher = l.teacher_1 if l.room_1 == r.number else (l.teacher_2 or l.teacher_1)
            subj = l.subject if l.room_1 == r.number else (l.subject_2 or l.subject)
            ws_r.append([r.number, r.floor, r.room_type, DAY_NAMES_RU[l.day], l.global_slot, l.class_name, subj, teacher])
    _auto_fit_columns(ws_r)
    _configure_landscape_print(ws_r, title_rows="1:1")

    # Столовая
    ws_c = wb.create_sheet("Столовая")
    ws_c.append(["Смена", "Перемена", "Стол", "Класс", "Параллель"])
    _style_header_row(ws_c, 1, 5)
    for ca in canteen:
        ws_c.append([ca.shift, ca.break_number, ca.table_number, ca.class_name, ca.grade])
    _auto_fit_columns(ws_c)

    # Звонки
    ws_b = wb.create_sheet("Звонки")
    ws_b.append(["Глоб_слот", "Пн (время)", "Вт–Пт (время)", "1 смена", "2 смена"])
    _style_header_row(ws_b, 1, 5)
    mon_b = get_day_bells(0)
    reg_b = get_day_bells(1)
    for s in range(1, 14):
        bm = mon_b[s]
        br = reg_b[s]
        ws_b.append([
            s,
            bm.time_range,
            br.time_range,
            f"{br.shift1_lesson} ур." if br.shift1_lesson is not None else "",
            f"{br.shift2_lesson} ур." if br.shift2_lesson is not None else "",
        ])
    _auto_fit_columns(ws_b)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _fill_substitutions_sheet(
    ws,
    date_str: str,
    overrides: list[DailyOverride],
    absent_teachers: list[str],
    shortened_cfg: ShortenedDayConfig | None = None,
) -> None:
    ws.cell(row=1, column=1, value=f"Лист замен и изменений на {date_str}").font = Font(bold=True, size=14)
    if absent_teachers:
        ws.cell(row=2, column=1, value=f"Отсутствующие учителя: {', '.join(absent_teachers)}")
    if shortened_cfg:
        ws.cell(
            row=3,
            column=1,
            value=f"Сокращенный день: уроки по {shortened_cfg.lesson_minutes} мин, максимум {shortened_cfg.max_lessons} ур.",
        )

    ws.append([])
    headers = ["Класс", "Смена", "Урок", "Действие", "Предмет", "Учитель (новый)", "Кабинет", "Причина"]
    ws.append(headers)
    header_row = ws.max_row
    _style_header_row(ws, header_row, len(headers))

    action_ru = {
        "replace": "Замена",
        "cancel": "Отмена",
        "move_in": "Перенос (на этот урок)",
        "move_out": "Перенос (с этого урока)",
    }

    for ov in sorted(overrides, key=lambda o: (o.class_name, o.global_slot)):
        shift = get_shift_for_grade(parse_grade_from_class_name(ov.class_name))
        local_slot = ov.global_slot if shift == 1 else (ov.global_slot - 7)
        t_str = ov.new_teacher_1 or ""
        if ov.is_split and ov.new_teacher_2:
            t_str = f"{t_str} / {ov.new_teacher_2}"
        r_str = ov.new_room_1 or ""
        if ov.is_split and ov.new_room_2:
            r_str = f"{r_str} / {ov.new_room_2}"
        ws.append([
            ov.class_name,
            shift,
            local_slot,
            action_ru.get(ov.action, ov.action),
            _format_subject_pair(ov.subject, ov.subject_2, ov.is_split),
            t_str,
            r_str,
            ov.reason,
        ])

    _auto_fit_columns(ws)


def export_substitutions_workbook(
    date_str: str,
    overrides: list[DailyOverride],
    absent_teachers: list[str],
    shortened_cfg: ShortenedDayConfig | None = None,
) -> bytes:
    """Export printable daily substitution sheet (.xlsx)."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Лист замен"
    _fill_substitutions_sheet(ws, date_str, overrides, absent_teachers, shortened_cfg)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_day_schedule_workbook(
    date_str: str,
    lessons: list[ScheduledLesson],
    bells: dict[int, BellSlot],
    classes: list[SchoolClass],
    overrides: list[DailyOverride],
    absent_teachers: list[str],
    shortened_cfg: ShortenedDayConfig | None = None,
) -> bytes:
    """Export complete effective schedule for a single date (.xlsx): 1 смена, 2 смена, Изменения."""
    wb = Workbook()
    ws_s1 = wb.active
    ws_s1.title = "1 смена"

    if lessons:
        wd = lessons[0].day
    else:
        try:
            wd = min(4, max(0, datetime.strptime(date_str.strip(), "%Y-%m-%d").weekday()))
        except ValueError:
            wd = 0
    day_label = DAY_NAMES_RU[wd]
    short_label = (
        f" · СОКРАЩЁННЫЙ ДЕНЬ ({shortened_cfg.lesson_minutes} мин, до {shortened_cfg.max_lessons} ур.)"
        if shortened_cfg
        else ""
    )

    lessons_map: dict[tuple[str, int], ScheduledLesson] = {
        (l.class_name, l.global_slot): l for l in lessons
    }
    subj_font = Font(bold=True, size=9.5, color="111827")
    teach_font = Font(size=8.5, color="4B5563")
    num_font = Font(bold=True, size=9.5, color="1F2937")
    time_font = Font(size=8.5, color="374151")

    def fill_day_shift(ws, shift: int) -> None:
        shift_classes = sorted(
            [c for c in classes if c.shift == shift],
            key=lambda c: (c.grade, c.name),
        )
        grades_lbl = "5, 9, 10, 11 классы" if shift == 1 else "6, 7, 8 классы"
        total_cols = max(3, 2 + len(shift_classes))

        banner = ws.cell(
            row=1,
            column=1,
            value=f"{shift} СМЕНА — РАСПИСАНИЕ НА {date_str} ({day_label.upper()}, {grades_lbl}){short_label}",
        )
        banner.fill = _HEADER_FILL
        banner.font = Font(color="FFFFFF", bold=True, size=12.5)
        banner.alignment = Alignment(horizontal="center", vertical="center")
        for c in range(2, total_cols + 1):
            ws.cell(row=1, column=c).fill = _HEADER_FILL
        _safe_merge(ws, 1, 1, 1, total_cols)
        ws.row_dimensions[1].height = 28

        if not shift_classes:
            ws.cell(row=2, column=1, value="Нет классов в этой смене").font = Font(italic=True, color="6B7280")
            return

        p_lbl = ws.cell(row=2, column=1, value="Параллели")
        p_lbl.fill = _SUBHEADER_FILL
        p_lbl.font = Font(bold=True, size=9, color="374151")
        p_lbl.alignment = Alignment(horizontal="center", vertical="center")
        ws.cell(row=2, column=2).fill = _SUBHEADER_FILL
        _safe_merge(ws, 2, 2, 1, 2)
        _apply_region_border(ws, 2, 2, 1, 2)

        col_idx = 3
        grade_idx = 0
        distinct_grades: list[int] = []
        for cls in shift_classes:
            if not distinct_grades or distinct_grades[-1] != cls.grade:
                distinct_grades.append(cls.grade)
        for g in distinct_grades:
            group_cols = [c for c in shift_classes if c.grade == g]
            start_c = col_idx
            end_c = col_idx + len(group_cols) - 1
            fill = _PARALLEL_FILLS[grade_idx % len(_PARALLEL_FILLS)]
            cell = ws.cell(row=2, column=start_c, value=f"{g} классы")
            cell.fill = fill
            cell.font = Font(bold=True, size=10, color="1F2937")
            cell.alignment = Alignment(horizontal="center", vertical="center")
            for cc in range(start_c, end_c + 1):
                ws.cell(row=2, column=cc).fill = fill
                ws.cell(row=2, column=cc).border = _BORDER
            _safe_merge(ws, 2, 2, start_c, end_c)
            col_idx = end_c + 1
            grade_idx += 1
        ws.row_dimensions[2].height = 22

        for i, h in enumerate(["№", "Время"], start=1):
            hc = ws.cell(row=3, column=i, value=h)
            hc.fill = _SUBHEADER_FILL
            hc.font = Font(bold=True, size=10, color="111827")
            hc.alignment = Alignment(horizontal="center", vertical="center")
            hc.border = _BORDER
        for c_offset, cls in enumerate(shift_classes):
            cc = ws.cell(row=3, column=3 + c_offset, value=cls.name)
            cc.fill = _SUBHEADER_FILL
            cc.font = Font(bold=True, size=11, color="111827")
            cc.alignment = Alignment(horizontal="center", vertical="center")
            cc.border = _BORDER
        ws.row_dimensions[3].height = 24
        ws.freeze_panes = "C4"

        if shortened_cfg is not None:
            if shift == 1:
                slot_range = list(range(1, shortened_cfg.max_lessons + 1))
            else:
                slot_range = list(range(8, 8 + shortened_cfg.max_lessons))
        else:
            slot_range = list(range(1, 9)) if shift == 1 else list(range(7, 14))

        row_cursor = 4
        for slot_pos, s in enumerate(slot_range):
            top_r = row_cursor
            bot_r = row_cursor + 1
            is_last_slot = slot_pos == len(slot_range) - 1
            local_num = s if shift == 1 else (s - 7)
            b = bells.get(s)

            c_num = ws.cell(row=top_r, column=1, value=f"{local_num}.")
            c_num.font = num_font
            c_num.alignment = Alignment(horizontal="center", vertical="center")
            _safe_merge(ws, top_r, bot_r, 1, 1)

            c_time = ws.cell(row=top_r, column=2, value=b.time_range if b else "")
            c_time.font = time_font
            c_time.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            _safe_merge(ws, top_r, bot_r, 2, 2)

            for c_offset, cls in enumerate(shift_classes):
                col_n = 3 + c_offset
                les = lessons_map.get((cls.name, s))
                top_cell = ws.cell(row=top_r, column=col_n)
                bot_cell = ws.cell(row=bot_r, column=col_n)
                if les:
                    top_txt, bot_txt = _format_cell_lesson(les)
                    top_cell.value = top_txt
                    bot_cell.value = bot_txt
                    top_cell.font = subj_font
                    bot_cell.font = teach_font
                    if les.is_substituted:
                        fill = _WARN_FILL
                    elif _is_vd_subject(les.subject):
                        fill = _VD_FILL
                    else:
                        fill = _ALT_FILL if slot_pos % 2 == 1 else None
                else:
                    top_cell.value = ""
                    bot_cell.value = ""
                    fill = _ALT_FILL if slot_pos % 2 == 1 else None

                if fill is not None:
                    top_cell.fill = fill
                    bot_cell.fill = fill
                top_cell.alignment = Alignment(horizontal="center", vertical="bottom", wrap_text=True)
                bot_cell.alignment = Alignment(horizontal="center", vertical="top", wrap_text=True)

            ws.row_dimensions[top_r].height = 17
            ws.row_dimensions[bot_r].height = 15
            _apply_region_border(
                ws,
                top_r,
                bot_r,
                1,
                total_cols,
                bottom_side=_MED_DARK if is_last_slot else None,
            )
            row_cursor += 2

        ws.column_dimensions["A"].width = 4.5
        ws.column_dimensions["B"].width = 13.0
        for c_offset in range(len(shift_classes)):
            ws.column_dimensions[get_column_letter(3 + c_offset)].width = 16.5
        _configure_landscape_print(ws, title_rows="1:3")

    fill_day_shift(ws_s1, 1)
    ws_s2 = wb.create_sheet("2 смена")
    fill_day_shift(ws_s2, 2)
    ws_chg = wb.create_sheet("Изменения")
    _fill_substitutions_sheet(ws_chg, date_str, overrides, absent_teachers, shortened_cfg)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
