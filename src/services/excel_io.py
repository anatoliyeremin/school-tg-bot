from __future__ import annotations

import csv
import io
import zipfile
from dataclasses import dataclass, field

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from src.data.school_seed import build_seed_data
from src.domain.bells import get_day_bells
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
_WARN_FILL = PatternFill("solid", fgColor="FFF2CC")
_THIN_SIDE = Side(style="thin", color="BFBFBF")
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


def generate_template_workbook(prefilled: bool = False) -> bytes:
    """Create a styled .xlsx input template (empty with instructions or prefilled with the 45-class seed)."""
    wb = Workbook()
    ws_info = wb.active
    ws_info.title = "Инструкция"
    instructions = [
        ("Шаблон исходных данных для школьного расписания", ""),
        ("Лист «Классы»", "Укажите названия классов (например 5А, 6Б, 10В). Смена (5,9,10,11 -> 1; 6,7,8 -> 2) и макс. уроков/день определяются автоматически."),
        ("Лист «Кабинеты»", "Номер кабинета, этаж, основной тип (general, gym, chemistry, physics, informatics, technology, foreign_lang, music, art, biology, obzr), доп. типы через запятую, вместимость (классов одновременно)."),
        ("Лист «Учителя»", "ФИО, предметы через запятую, закрепленный кабинет, макс. часов/день, желаемый выходной (Пн–Пт), желаемые легкие дни (Пн,Чт), недоступные дни, предпочтительная смена (1 или 2)."),
        ("Лист «Учебный_план»", "Класс, предмет, часов в неделю, Учитель 1, Деление (Да/Нет), Учитель 2, Обязательная пара (Да/Нет), Макс. в день (по умолч. 2), Фикс. день (Пн–Пт), Фикс. слот (1..13)."),
        ("Лист «Настройки»", "sanpin_enabled (Да/Нет), canteen_tables (число столов в столовой, по умолч. 8), solver_time_limit (сек)."),
    ]
    for r_idx, (title, desc) in enumerate(instructions, start=1):
        c1 = ws_info.cell(row=r_idx, column=1, value=title)
        c2 = ws_info.cell(row=r_idx, column=2, value=desc)
        c1.font = Font(bold=True, size=12 if r_idx == 1 else 10)
        c2.alignment = Alignment(wrap_text=True)
    ws_info.column_dimensions["A"].width = 28
    ws_info.column_dimensions["B"].width = 95

    classes, rooms, teachers, curriculum = build_seed_data() if prefilled else ([], [], [], [])

    # 1. Классы
    ws_cls = wb.create_sheet("Классы")
    cls_headers = ["Класс", "Количество_учеников", "Смена_(авто)", "Макс_уроков_(авто)"]
    ws_cls.append(cls_headers)
    _style_header_row(ws_cls, 1, len(cls_headers))
    ws_cls.freeze_panes = "A2"
    if prefilled:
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
    if prefilled:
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
    ]
    ws_t.append(t_headers)
    _style_header_row(ws_t, 1, len(t_headers))
    ws_t.freeze_panes = "A2"
    day_names_csv = "Пн,Вт,Ср,Чт,Пт"
    dv_day = DataValidation(type="list", formula1=f'"{day_names_csv}"', allow_blank=True)
    ws_t.add_data_validation(dv_day)
    dv_day.add("E2:E200")
    if prefilled:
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
            ])
    else:
        ws_t.append(["Иванова Е.А.", "Рус.яз., Литерат.", "203", 7, "Пт", "", "", 1])
    _auto_fit_columns(ws_t)

    # 4. Учебный_план
    ws_cur = wb.create_sheet("Учебный_план")
    cur_headers = [
        "Класс", "Предмет", "Часов_в_неделю", "Учитель_1", "Деление",
        "Учитель_2", "Пара", "Макс_в_день", "Фикс_день", "Фикс_слот",
    ]
    ws_cur.append(cur_headers)
    _style_header_row(ws_cur, 1, len(cur_headers))
    ws_cur.freeze_panes = "A2"
    dv_bool = DataValidation(type="list", formula1='"Да,Нет"', allow_blank=True)
    ws_cur.add_data_validation(dv_bool)
    dv_bool.add("E2:E2000")
    dv_bool.add("G2:G2000")
    if prefilled:
        day_short = {0: "Пн", 1: "Вт", 2: "Ср", 3: "Чт", 4: "Пт"}
        for item in curriculum:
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
            ])
    else:
        ws_cur.append(["5А", "Рус.яз.", 5, "Иванова Е.А.", "Нет", "", "Нет", 2, "", ""])
    _auto_fit_columns(ws_cur)

    # 5. Настройки
    ws_cfg = wb.create_sheet("Настройки")
    ws_cfg.append(["Параметр", "Значение"])
    _style_header_row(ws_cfg, 1, 2)
    ws_cfg.append(["sanpin_enabled", "Нет"])
    ws_cfg.append(["canteen_tables", 8])
    ws_cfg.append(["solver_time_limit", 25])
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
                res.teachers.append(
                    Teacher(
                        name=name,
                        subjects=subjects,
                        home_room=home_room,
                        max_hours_per_day=max_hrs,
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
                subj = str(row[1]).strip()
                hrs = int(row[2])
                t1 = str(row[3]).strip()
                is_split = _parse_bool(row[4]) if len(row) > 4 else False
                t2 = str(row[5]).strip() if len(row) > 5 and str(row[5] or "").strip() else None
                is_paired = _parse_bool(row[6]) if len(row) > 6 else False
                max_day = int(row[7]) if len(row) > 7 and str(row[7] or "").strip() else 2
                f_day = _parse_day_value(row[8]) if len(row) > 8 else None
                f_slot = int(row[9]) if len(row) > 9 and str(row[9] or "").strip() else None
                res.curriculum.append(
                    CurriculumItem(
                        class_name=cls_name,
                        subject=subj,
                        hours_per_week=hrs,
                        teacher_1=t1,
                        is_split=is_split,
                        teacher_2=t2,
                        subject_2=subj if is_split else None,
                        is_paired=is_paired,
                        max_per_day=max_day,
                        fixed_day=f_day,
                        fixed_slot=f_slot,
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


def export_schedule_workbook(
    lessons: list[ScheduledLesson],
    classes: list[SchoolClass],
    teachers: list[Teacher],
    rooms: list[Room],
    canteen: list[CanteenAssignment],
    title: str = "Расписание уроков",
) -> bytes:
    """Export complete school schedule matching the school's real 1-я/2-я смена matrix format."""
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
        ws.cell(row=1, column=1, value=f"{shift} СМЕНА — {title}").font = Font(bold=True, size=14)
        headers = ["День недели", "Урок (время)"] + [c.name for c in shift_classes]
        ws.append([])
        ws.append(headers)
        _style_header_row(ws, 3, len(headers))
        ws.freeze_panes = "C4"

        slot_range = range(1, 9) if shift == 1 else range(7, 14)
        row_cursor = 4
        for d in range(5):
            bells = get_day_bells(d)
            for s in slot_range:
                local_num = s if shift == 1 else (s - 7)
                b = bells.get(s)
                time_lbl = f"{local_num}. ({b.time_range})" if b else f"{local_num}."
                ws.cell(row=row_cursor, column=1, value=DAY_NAMES_RU[d]).border = _BORDER
                ws.cell(row=row_cursor, column=2, value=time_lbl).border = _BORDER
                for c_idx, cls in enumerate(shift_classes, start=3):
                    les = lessons_map.get((cls.name, d, s))
                    if les:
                        if les.is_split and les.teacher_2:
                            val = f"{les.subject} {les.room_1}/{les.room_2}"
                        else:
                            val = f"{les.subject} {les.room_1}"
                    else:
                        val = ""
                    cell = ws.cell(row=row_cursor, column=c_idx, value=val)
                    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                    cell.border = _BORDER
                    if les and les.is_substituted:
                        cell.fill = _WARN_FILL
                row_cursor += 1
        _auto_fit_columns(ws, min_width=10, max_width=24)

    fill_shift_sheet(first_sheet, 1)
    ws_s2 = wb.create_sheet("2 смена")
    fill_shift_sheet(ws_s2, 2)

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
            ov.subject or "",
            t_str,
            r_str,
            ov.reason,
        ])

    _auto_fit_columns(ws)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
