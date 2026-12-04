from __future__ import annotations

import argparse
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.domain.constants import (
    DEFAULT_CANTEEN_TABLES,
    ROOM_TYPES,
    get_max_daily_lessons,
    get_required_room_type,
    get_shift_for_grade,
    is_hard_specialized_room_type,
    parse_grade_from_class_name,
)
from src.domain.models import CurriculumItem, Room, SchoolClass, SolverSettings, Teacher
from src.domain.school1_2026_2027 import (
    OFFICIAL_SCHOOL1_HOMEROOM_2026_2027,
    OFFICIAL_SCHOOL1_TEACHER_PROFILES,
)
from src.services.excel_io import parse_excel_upload
from src.solver.validator import validate_school_data

DEFAULT_ARCHIVE_DIR = Path("/Users/tolya9/Documents/ChatGPT/Выч прак/Документы школы № 1")
DEFAULT_OUTPUT_PATH = ROOT_DIR / "data" / "shablon_school1_2026_2027_real.xlsx"
GS_BIN = Path("/usr/local/bin/gs")

_HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
_HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)
_WARN_FILL = PatternFill("solid", fgColor="FEF3C7")

# Rooms not in the generic seed or needing School #1 secondary_types
_SCHOOL1_ROOMS: list[Room] = [
    Room(number="103", floor=1, room_type="technology", secondary_types=["general"], capacity=1, description="Мастерские / технология"),
    Room(number="104", floor=1, room_type="general", secondary_types=["foreign_lang"], capacity=1, description="Кабинет психолога / профориентация"),
    Room(number="111 НШ", floor=1, room_type="foreign_lang", secondary_types=["general"], capacity=1, description="Кабинет 111 (начальная школа)"),
    Room(number="115", floor=1, room_type="foreign_lang", secondary_types=["general"], capacity=1, description="Иностранный язык"),
    Room(number="116", floor=1, room_type="obzr", secondary_types=["biology", "general"], capacity=1, description="ОБЗР / естественные науки"),
    Room(number="117", floor=1, room_type="foreign_lang", secondary_types=["general"], capacity=1, description="Иностранный язык"),
    Room(number="158", floor=1, room_type="technology", secondary_types=["general"], capacity=1, description="Труд / технология (девочки)"),
    Room(number="163", floor=1, room_type="art", secondary_types=["technology", "foreign_lang", "general"], capacity=1, description="ИЗО / труд / черчение"),
    Room(number="164", floor=1, room_type="technology", secondary_types=["foreign_lang", "general"], capacity=1, description="Труд / технология"),
    Room(number="203", floor=2, room_type="general", secondary_types=[], capacity=1, description="Русский язык и литература"),
    Room(number="204", floor=2, room_type="general", secondary_types=[], capacity=1, description="Русский язык и литература"),
    Room(number="205", floor=2, room_type="general", secondary_types=[], capacity=1, description="Русский язык и литература"),
    Room(number="208", floor=2, room_type="foreign_lang", secondary_types=["general"], capacity=1, description="Иностранный язык"),
    Room(number="209", floor=2, room_type="foreign_lang", secondary_types=["general"], capacity=1, description="Иностранный язык"),
    Room(number="210", floor=2, room_type="general", secondary_types=[], capacity=1, description="Русский язык и литература"),
    Room(number="211", floor=2, room_type="general", secondary_types=[], capacity=1, description="Русский язык и литература"),
    Room(number="243", floor=2, room_type="gym", secondary_types=[], capacity=3, description="Спортивный зал (до 3 классов одновременно)"),
    Room(number="303", floor=3, room_type="general", secondary_types=[], capacity=1, description="История и обществознание"),
    Room(number="304", floor=3, room_type="general", secondary_types=[], capacity=1, description="История и обществознание"),
    Room(number="305", floor=3, room_type="general", secondary_types=[], capacity=1, description="История и обществознание"),
    Room(number="307", floor=3, room_type="chemistry", secondary_types=["general"], capacity=1, description="Химия"),
    Room(number="310", floor=3, room_type="biology", secondary_types=["general"], capacity=1, description="Биология"),
    Room(number="311", floor=3, room_type="biology", secondary_types=["general"], capacity=1, description="Биология"),
    Room(number="312", floor=3, room_type="general", secondary_types=[], capacity=1, description="Математика"),
    Room(number="313", floor=3, room_type="general", secondary_types=[], capacity=1, description="География"),
    Room(number="316", floor=3, room_type="biology", secondary_types=["general"], capacity=1, description="Биология"),
    Room(number="317", floor=3, room_type="technology", secondary_types=["general"], capacity=1, description="Труд / технология (мальчики)"),
    Room(number="322", floor=3, room_type="informatics", secondary_types=["foreign_lang", "general"], capacity=1, description="Информатика / 3D"),
    Room(number="323", floor=3, room_type="informatics", secondary_types=["general"], capacity=1, description="Информатика / 3D-моделирование"),
    Room(number="402", floor=4, room_type="general", secondary_types=[], capacity=1, description="Математика"),
    Room(number="403", floor=4, room_type="general", secondary_types=["physics"], capacity=1, description="Математика / физика"),
    Room(number="405", floor=4, room_type="physics", secondary_types=["general"], capacity=1, description="Физика"),
    Room(number="406", floor=4, room_type="foreign_lang", secondary_types=["chemistry", "general"], capacity=1, description="Иностранный язык / химия"),
    Room(number="407", floor=4, room_type="foreign_lang", secondary_types=["general"], capacity=1, description="Иностранный язык"),
    Room(number="408", floor=4, room_type="general", secondary_types=["physics"], capacity=1, description="Математика / физика"),
    Room(number="409", floor=4, room_type="physics", secondary_types=["general"], capacity=1, description="Математика / физика"),
    Room(number="411", floor=4, room_type="general", secondary_types=[], capacity=1, description="Математика"),
    Room(number="414", floor=4, room_type="informatics", secondary_types=["general"], capacity=1, description="Информатика / программирование"),
    Room(number="415", floor=4, room_type="music", secondary_types=["art", "general"], capacity=1, description="Музыка / искусство / МХК"),
    Room(number="420", floor=4, room_type="informatics", secondary_types=["general"], capacity=1, description="Информатика / программирование"),
    Room(number="МУК", floor=1, room_type="technology", secondary_types=["general"], capacity=4, description="Межшкольный учебный комбинат (среда 10 кл.)"),
    Room(number="музей", floor=1, room_type="general", secondary_types=[], capacity=1, description="Школьный музей"),
]

# Confirmed subject teachers by (class_name, canonical_subject) from 0005, 0006, 0008, 0352
_CONFIRMED_SUBJECT_TEACHER: dict[tuple[str, str], str] = {
    # 11 кл. (0005 + 0008)
    ("11А", "Рус.яз."): "Аксенова М.В.",
    ("11А", "Литерат."): "Аксенова М.В.",
    ("11Б", "Рус.яз."): "Аксенова М.В.",
    ("11Б", "Литерат."): "Аксенова М.В.",
    ("11В", "Рус.яз."): "Антисумова И.Е.",
    ("11В", "Литерат."): "Антисумова И.Е.",
    ("11Г", "Рус.яз."): "Антисумова И.Е.",
    ("11Г", "Литерат."): "Антисумова И.Е.",
    ("11А", "Мат(алг)"): "Ульянова Т.Г.",
    ("11А", "Мат(геом)"): "Ульянова Т.Г.",
    ("11А", "Мат(вер)"): "Ульянова Т.Г.",
    ("11Б", "Мат(алг)"): "Ульянова Т.Г.",
    ("11Б", "Мат(геом)"): "Ульянова Т.Г.",
    ("11Б", "Мат(вер)"): "Ульянова Т.Г.",
    ("11В", "Мат(алг)"): "Назаренко Л.С.",
    ("11В", "Мат(геом)"): "Назаренко Л.С.",
    ("11В", "Мат(вер)"): "Назаренко Л.С.",
    # 9 кл. (0006)
    ("9А", "Рус.яз."): "Антисумова И.Е.",
    ("9А", "Литерат."): "Антисумова И.Е.",
    ("9Б", "Рус.яз."): "Амелина Н.К.",
    ("9Б", "Литерат."): "Амелина Н.К.",
    ("9В", "Рус.яз."): "Сивкова С.Л.",
    ("9В", "Литерат."): "Сивкова С.Л.",
    ("9Г", "Рус.яз."): "Аксенова М.В.",
    ("9Г", "Литерат."): "Аксенова М.В.",
    ("9Д", "Рус.яз."): "Аксенова М.В.",
    ("9Д", "Литерат."): "Аксенова М.В.",
    ("9Е", "Рус.яз."): "Архипова З.С.",
    ("9Е", "Литерат."): "Архипова З.С.",
    ("9Ж", "Рус.яз."): "Аксенова М.В.",
    ("9Ж", "Литерат."): "Аксенова М.В.",
    ("9А", "Мат(алг)"): "Куликова И.Э.",
    ("9А", "Мат(геом)"): "Куликова И.Э.",
    ("9А", "Мат(вер)"): "Куликова И.Э.",
    ("9Б", "Мат(алг)"): "Мирзалиева С.А.",
    ("9Б", "Мат(геом)"): "Мирзалиева С.А.",
    ("9Б", "Мат(вер)"): "Мирзалиева С.А.",
    ("9В", "Мат(алг)"): "Дорожкина Н.И.",
    ("9В", "Мат(геом)"): "Дорожкина Н.И.",
    ("9В", "Мат(вер)"): "Дорожкина Н.И.",
    ("9Г", "Мат(алг)"): "Ащеулова Н.А.",
    ("9Г", "Мат(геом)"): "Ащеулова Н.А.",
    ("9Г", "Мат(вер)"): "Ащеулова Н.А.",
    ("9Д", "Мат(алг)"): "Назаренко Л.С.",
    ("9Д", "Мат(геом)"): "Назаренко Л.С.",
    ("9Д", "Мат(вер)"): "Назаренко Л.С.",
    ("9Е", "Мат(алг)"): "Дорожкина Н.И.",
    ("9Е", "Мат(геом)"): "Дорожкина Н.И.",
    ("9Е", "Мат(вер)"): "Дорожкина Н.И.",
    ("9Ж", "Мат(алг)"): "Мирзалиева С.А.",
    ("9Ж", "Мат(геом)"): "Мирзалиева С.А.",
    ("9Ж", "Мат(вер)"): "Мирзалиева С.А.",
}

_SPLIT_PAIR_SUBJECTS: dict[str, tuple[str, str, str]] = {
    "биолог/химия": ("Биология / Химия", "Биология", "Химия"),
    "офг/биолог.": ("ОФГ / Биология", "ОФГ", "Биология"),
    "искусс/биолог": ("Искусство / Биология", "Искусств.", "Биология"),
    "физ/информ.": ("Физика / Информ.", "Физика", "Информ."),
    "информ/физ.": ("Физика / Информ.", "Физика", "Информ."),
    "мхк/истор.": ("МХК / История", "МХК", "История"),
    "истор/геогр.": ("История / География", "История", "География"),
    "геогр/право": ("География / Право", "География", "Право"),
    "мхк/право": ("МХК / Право", "МХК", "Право"),
    "истор/офг": ("История / ОФГ", "История", "ОФГ"),
    "инд.пр./инд.пр.": ("Инд.проект", "Инд.проект", "Инд.проект"),
}

_HALF_GROUP_SUBJECTS: dict[str, str] = {
    "физика/-": "Физика (подгр.)",
    "физика/---": "Физика (подгр.)",
    "-/физика": "Физика (подгр.)",
    "---/физика": "Физика (подгр.)",
    "---/история": "История (подгр.)",
    "история/---": "История (подгр.)",
    "право/---": "Право (подгр.)",
    "---/офг": "ОФГ (подгр.)",
}


def _dump_pdf_chars(pdf_path: Path) -> list[list[tuple[float, float, float, float, str]]]:
    if not GS_BIN.exists():
        raise FileNotFoundError(f"Ghostscript not found at {GS_BIN}")
    res = subprocess.run(
        [str(GS_BIN), "-q", "-dNOPAUSE", "-dBATCH", "-sDEVICE=txtwrite", "-dTextFormat=1", "-o", "-", str(pdf_path)],
        capture_output=True,
        text=True,
        check=True,
    )
    root = ET.fromstring("<root>\n" + res.stdout + "\n</root>")
    pages: list[list[tuple[float, float, float, float, str]]] = []
    for p in root.findall("page"):
        chars: list[tuple[float, float, float, float, str]] = []
        for ch in p.findall(".//char"):
            c = ch.attrib.get("c", "")
            if not c or c == " ":
                continue
            bbox = [float(x) for x in ch.attrib["bbox"].split()]
            chars.append((bbox[0], bbox[1], bbox[2], bbox[3], c))
        pages.append(chars)
    return pages


def _chars_to_lines(chs: list[tuple[float, float, float, float, str]]) -> list[str]:
    if not chs:
        return []
    chs = sorted(chs, key=lambda c: (round(c[1] / 3.0), c[0]))
    lines: list[list[tuple[float, float, float, float, str]]] = []
    cur: list[tuple[float, float, float, float, str]] = []
    cy: float | None = None
    for c in chs:
        if cy is None or abs(c[1] - cy) <= 3.0:
            cur.append(c)
            if cy is None:
                cy = c[1]
        else:
            lines.append(cur)
            cur = [c]
            cy = c[1]
    if cur:
        lines.append(cur)
    out: list[str] = []
    for lchs in lines:
        lchs.sort(key=lambda c: c[0])
        parts: list[str] = []
        for i, c in enumerate(lchs):
            if i > 0 and (c[0] - lchs[i - 1][2]) > 3.5:
                parts.append(" ")
            parts.append(c[4])
        out.append("".join(parts))
    return out


def extract_schedule_cells(archive_dir: Path) -> tuple[dict[str, list[tuple[int, int, str]]], list[dict[str, str]]]:
    """Extract per-class (day, slot, raw_text) entries from official 0003 & 0004 PDFs."""
    pdf_0003 = archive_dir / "Расписание" / "0003_EDS_raspisanie_2026_2027.docx_1_4.pdf"
    pdf_0004 = archive_dir / "Расписание" / "0004_EDS_raspisanie_2026_2027.docx_4_7.pdf"
    p0003 = _dump_pdf_chars(pdf_0003)
    p0004 = _dump_pdf_chars(pdf_0004)

    table_specs = [
        ("5", ["5А", "5Б", "5В", "5Г", "5Д", "5Е", "5Ж", "5З"], [125, 221, 317, 412, 508, 604, 700, 796, 950], [(p0003[0], 175, 1000)]),
        ("9", ["9А", "9Б", "9В", "9Г", "9Д", "9Е", "9Ж"], [125, 224, 322, 421, 517, 615, 714, 950], [(p0003[1], 190, 1000)]),
        ("10-11", ["10А", "10Б", "10В", "10Г", "11А", "11Б", "11В", "11Г"], [125, 224, 344, 445, 540, 639, 738, 838, 990], [(p0003[2], 232, 1000), (p0003[3], 0, 110)]),
        ("6", ["6А", "6Б", "6В", "6Г", "6Д", "6Е", "6Ж", "6З"], [125, 221, 317, 412, 508, 604, 700, 796, 950], [(p0004[0], 285, 1000), (p0004[1], 0, 110)]),
        ("7", ["7А", "7Б", "7В", "7Г", "7Д", "7Е", "7Ж"], [125, 231, 327, 423, 519, 614, 710, 950], [(p0004[1], 292, 1000), (p0004[2], 0, 110)]),
        ("8", ["8А", "8Б", "8В", "8Г", "8Д", "8Е", "8Ж"], [125, 221, 317, 412, 508, 604, 700, 950], [(p0004[2], 270, 1000), (p0004[3], 0, 110)]),
    ]

    by_class: dict[str, list[tuple[int, int, str]]] = defaultdict(list)
    special_notes: list[dict[str, str]] = []

    for _, names, edges, secs in table_specs:
        rows: list[tuple[int, dict[str, list[str]]]] = []
        for spans, y_lo_sec, y_hi_sec in secs:
            sub = [c for c in spans if y_lo_sec < c[1] < y_hi_sec]
            slot_chs = sorted([c for c in sub if 90 <= c[0] <= 118], key=lambda c: c[1])
            smarks: list[tuple[float, int]] = []
            cur: list[tuple[float, float, float, float, str]] = []
            cy: float | None = None
            for c in slot_chs:
                if cy is None or abs(c[1] - cy) <= 4.0:
                    cur.append(c)
                    if cy is None:
                        cy = c[1]
                else:
                    txt = "".join(x[4] for x in sorted(cur, key=lambda x: x[0]))
                    if re.match(r"^[0-8]\.?$", txt):
                        smarks.append((cy, int(txt[0])))
                    cur = [c]
                    cy = c[1]
            if cur:
                txt = "".join(x[4] for x in sorted(cur, key=lambda x: x[0]))
                if re.match(r"^[0-8]\.?$", txt):
                    smarks.append((cy, int(txt[0])))

            for idx, (sy, s_num) in enumerate(smarks):
                ylo = (smarks[idx - 1][0] + sy) / 2 if idx > 0 else y_lo_sec
                yhi = (sy + smarks[idx + 1][0]) / 2 if idx + 1 < len(smarks) else y_hi_sec
                rc: dict[str, list[str]] = {}
                for ci, cname in enumerate(names):
                    xl, xr = edges[ci], edges[ci + 1]
                    ls = _chars_to_lines([c for c in sub if xl <= c[0] < xr and ylo <= c[1] < yhi])
                    if ls:
                        rc[cname] = ls
                rows.append((s_num, rc))

        day, prev_s = 0, -1
        for s_num, rc in rows:
            if s_num <= prev_s:
                day += 1
            prev_s = s_num
            for cname, ls in rc.items():
                # Split known vertically stacked cells into distinct lessons
                if cname == "7В" and ls == ["Информ.414/420", "Труд(техн)317/158"]:
                    by_class[cname].append((day, s_num, "Информ.414/420"))
                    by_class[cname].append((day, 0, "Труд(техн)317/158"))
                    continue
                if cname == "7В" and ls == ["Труд(техн)317/158", "Ин.яз. 115/208"]:
                    by_class[cname].append((day, 0, "Труд(техн)317/158"))
                    by_class[cname].append((day, s_num, "Ин.яз. 115/208"))
                    continue
                if cname == "6Ж" and ls == ["Труд(техн)317/158", "Труд(техн)317/158"]:
                    by_class[cname].append((day, s_num, "Труд(техн)317/158"))
                    by_class[cname].append((day, s_num, "Труд(техн)317/158"))
                    continue
                if cname == "8Г" and ls == ["Музыка 408", "Ин.яз. 104/164"]:
                    by_class[cname].append((day, s_num, "Музыка 408"))
                    by_class[cname].append((day, s_num, "Ин.яз. 104/164"))
                    continue
                if cname == "9Ж" and ls == ["музей", "Мат(геом) 411"]:
                    by_class[cname].append((day, s_num, "Мат(геом) 411"))
                    continue
                if cname == "11Б" and ls == ["409", "Рус.яз. 205"]:
                    by_class[cname].append((day, s_num, "Рус.яз. 205"))
                    continue
                joined = " ".join(ls)
                if joined == "История 303 ВДРоссия-моигоризонты":
                    by_class[cname].append((day, s_num, "История 303"))
                    by_class[cname].append((day, 8, "ВДРоссия-моигоризонты музей"))
                    continue
                if joined == "Право/--- 305 ВДРоссия-моигоризонты":
                    by_class[cname].append((day, s_num, "Право/--- 305"))
                    by_class[cname].append((day, 8, "ВДРоссия-моигоризонты 409"))
                    continue
                if re.match(r"^(?:08\.45|11\.30|14\.30|15\.45)", joined):
                    special_notes.append({"class": cname, "kind": "timing_or_ext", "text": joined})
                    continue
                if joined in {"(индивидуальныйпроект)", "(индивидуальный проект)"}:
                    continue
                by_class[cname].append((day, s_num, joined))

    return by_class, special_notes


def _parse_cell(raw: str) -> dict[str, object]:
    """Parse raw cell like 'Физ/информ.405/414' or 'Ин.яз.322/111 НШ' into normalized fields."""
    s = raw.strip()
    s = re.sub(r"\s+", " ", s)

    # Extract trailing room expression: digits/digits, '111 НШ', 'МУК', 'музей', or trailing '/305'
    r1: str | None = None
    r2: str | None = None
    subj_part = s

    if s.endswith("111 НШ"):
        subj_part = s[: -len("111 НШ")].strip()
        if "/" in subj_part and re.search(r"(\d{3})/$", subj_part):
            m = re.search(r"(\d{3})/$", subj_part)
            assert m is not None
            r1 = m.group(1)
            r2 = "111 НШ"
            subj_part = subj_part[: m.start()].strip()
    elif s.endswith("музей"):
        r1 = "музей"
        subj_part = s[: -len("музей")].strip()
    elif s.endswith("МУК"):
        r1 = "МУК"
        subj_part = s[: -len("МУК")].strip()
    else:
        m = re.search(r"(\d{3})\s*/\s*(\d{3})?$", s)
        if m:
            r1 = m.group(1)
            r2 = m.group(2)
            subj_part = s[: m.start()].strip()
        else:
            m1 = re.search(r"(\d{3})$", s)
            if m1:
                r1 = m1.group(1)
                subj_part = s[: m1.start()].strip()

    low = subj_part.lower()
    is_split = False
    subj_2: str | None = None

    if low in _SPLIT_PAIR_SUBJECTS:
        subj_norm, _, subj_2 = _SPLIT_PAIR_SUBJECTS[low]
        is_split = True
    elif low in _HALF_GROUP_SUBJECTS:
        subj_norm = _HALF_GROUP_SUBJECTS[low]
        is_split = False
        subj_2 = None
    else:
        canon = {
            "вдразговорыоважном": "ВД Разговоры о важном",
            "вд разговоры о важном": "ВД Разговоры о важном",
            "вдроссия-моигоризонты": "ВД Россия-мои горизонты",
            "вд россия-мои горизонты": "ВД Россия-мои горизонты",
            "матем(алг)": "Мат(алг)",
            "матем(геом)": "Мат(геом)",
            "матем(вер)": "Мат(вер)",
            "биологи": "Биология",
            "искусство": "Искусств.",
            "мирпрофессий": "Мир профессий",
            "технологиямук": "Технология МУК",
            "технология мук": "Технология МУК",
        }
        subj_norm = canon.get(low, subj_part)
        if r2 is not None or subj_norm in {"Труд(техн)", "Ин.яз.", "Информ.", "Программ."}:
            if r2 is not None or subj_norm == "Труд(техн)":
                is_split = True
                subj_2 = subj_norm

    return {
        "subject": subj_norm,
        "is_split": is_split,
        "subject_2": subj_2,
        "room_1": r1,
        "room_2": r2,
    }


def _compatible_room(room_num: str | None, subject: str, room_map: dict[str, Room]) -> str | None:
    if not room_num or room_num not in room_map:
        return None
    req_type = get_required_room_type(subject)
    if is_hard_specialized_room_type(req_type) and not room_map[room_num].supports_type(req_type):
        return None
    return room_num


def build_school1_dataset(archive_dir: Path = DEFAULT_ARCHIVE_DIR) -> tuple[
    list[SchoolClass],
    list[Room],
    list[Teacher],
    list[CurriculumItem],
    SolverSettings,
    list[dict[str, object]],
    list[dict[str, str]],
]:
    raw_by_class, special_notes = extract_schedule_cells(archive_dir)
    rooms = list(_SCHOOL1_ROOMS)
    room_map = {r.number: r for r in rooms}

    ordered_classes = sorted(
        OFFICIAL_SCHOOL1_HOMEROOM_2026_2027.keys(),
        key=lambda cn: (parse_grade_from_class_name(cn), cn),
    )
    classes: list[SchoolClass] = []
    for cn in ordered_classes:
        g = parse_grade_from_class_name(cn)
        classes.append(
            SchoolClass(
                name=cn,
                grade=g,
                shift=get_shift_for_grade(g),
                student_count=25,
                max_lessons_per_day=get_max_daily_lessons(g),
            )
        )

    # Seed official teachers (all 45 homerooms + confirmed specialists)
    teacher_dict: dict[str, Teacher] = {}
    for cn, t_name in OFFICIAL_SCHOOL1_HOMEROOM_2026_2027.items():
        sh = get_shift_for_grade(parse_grade_from_class_name(cn))
        teacher_dict[t_name] = Teacher(
            name=t_name,
            subjects=["ВД Разговоры о важном"],
            max_hours_per_day=7,
            max_hours_per_week=36,
            homeroom_class=cn,
            preferred_shift=sh,
        )

    for prof in OFFICIAL_SCHOOL1_TEACHER_PROFILES:
        t_name = str(prof["name"])
        subjs = list(prof["subjects"])  # type: ignore[arg-type]
        hr = str(prof["home_room"])
        if t_name in teacher_dict:
            existing = teacher_dict[t_name]
            merged_subjs = list(dict.fromkeys([*existing.subjects, *subjs]))
            existing.subjects = merged_subjs
            if not existing.home_room and hr in room_map:
                existing.home_room = hr
        else:
            teacher_dict[t_name] = Teacher(
                name=t_name,
                subjects=subjs,
                home_room=hr if hr in room_map else None,
                max_hours_per_day=7,
                max_hours_per_week=36,
            )

    # Track placeholder teacher pools per (subject_key, shift) with <= 24h cap per slot
    placeholder_hours: dict[str, int] = defaultdict(int)
    placeholder_seq: dict[tuple[str, int], int] = defaultdict(int)
    confirmed_hours: dict[str, int] = defaultdict(int)
    audit_rows: list[dict[str, object]] = []
    curriculum: list[CurriculumItem] = []

    def alloc_placeholder(subj: str, shift: int, hrs: int, exclude: str | None = None) -> str:
        # Clean group key so Математика/Русский stay compact
        base_subj = subj.split(" / ")[0].replace(" (подгр.)", "").strip()
        key = (base_subj, shift)
        idx = max(1, placeholder_seq[key])
        while True:
            cand = f"[Уточнить ФИО: {base_subj}, {shift} см. #{idx}]"
            if cand != exclude and placeholder_hours[cand] + hrs <= 24:
                placeholder_hours[cand] += hrs
                if cand not in teacher_dict:
                    teacher_dict[cand] = Teacher(
                        name=cand,
                        subjects=[subj],
                        max_hours_per_day=7,
                        max_hours_per_week=28,
                        preferred_shift=shift,
                    )
                elif subj not in teacher_dict[cand].subjects:
                    teacher_dict[cand].subjects.append(subj)
                placeholder_seq[key] = idx
                return cand
            idx += 1

    def pick_teacher(cn: str, subj: str, shift: int, hrs: int, *, fixed_slot_busy: bool = False, exclude: str | None = None) -> tuple[str, bool]:
        if subj == "ВД Разговоры о важном":
            return OFFICIAL_SCHOOL1_HOMEROOM_2026_2027[cn], True
        conf = _CONFIRMED_SUBJECT_TEACHER.get((cn, subj))
        if conf and conf != exclude and confirmed_hours[conf] + hrs <= 32:
            confirmed_hours[conf] += hrs
            if subj not in teacher_dict[conf].subjects:
                teacher_dict[conf].subjects.append(subj)
            return conf, True
        return alloc_placeholder(subj, shift, hrs, exclude=exclude), False

    # Track pinned room load per shift so hard required_room locks never exceed shift capacity
    pinned_room_hours: dict[tuple[int, str], int] = defaultdict(int)

    for cls in classes:
        cn = cls.name
        entries = raw_by_class.get(cn, [])
        parsed_entries = [(d, s, _parse_cell(txt), txt) for d, s, txt in entries]

        # Group by (subject, is_split, subject_2)
        grouped: dict[tuple[str, bool, str | None], list[tuple[int, int, dict[str, object], str]]] = defaultdict(list)
        for item in parsed_entries:
            p = item[2]
            grouped[(str(p["subject"]), bool(p["is_split"]), p["subject_2"])].append(item)

        # Normalize Технология МУК in 10А / 10Г (Wednesday blocks -> 2 hours paired)
        for key in list(grouped.keys()):
            if key[0] == "Технология МУК":
                grouped[key] = grouped[key][:2] if len(grouped[key]) >= 2 else grouped[key]

        total_parsed = sum(len(v) for v in grouped.values())
        max_weekly = 5 * cls.max_lessons_per_day

        # If class exceeds weekly cap solely due to ВД (e.g. Grade 6: 30 academic + 1 ВД = 31),
        # keep academic lessons in Учебный_план and log ВД on Сверка_и_пробелы.
        omitted_vd = False
        if total_parsed > max_weekly:
            vd_key = ("ВД Разговоры о важном", False, None)
            if vd_key in grouped and total_parsed - len(grouped[vd_key]) <= max_weekly:
                grouped.pop(vd_key)
                omitted_vd = True
                audit_rows.append(
                    {
                        "class_name": cn,
                        "status": "ВД вынесен за лимит 30 ч/нед (6 кл.)",
                        "subject": "ВД Разговоры о важном",
                        "hours": 1,
                        "detail": f"Кл. рук.: {OFFICIAL_SCHOOL1_HOMEROOM_2026_2027[cn]} (Пн, 1 урок). Учтено в 30 ч/нед учебных предметов.",
                    }
                )

        for (subj, is_split, subj2), rows in grouped.items():
            hrs = len(rows)
            # Expand hours_per_week for 10А/10Г Технология МУК (merged single row -> 2h)
            if subj == "Технология МУК" and hrs == 1:
                hrs = 2
            day_counts = Counter(r[0] for r in rows)
            max_day = max(2, max(day_counts.values()))

            # Most frequent room_1 and room_2 observed in PDF
            r1_counts = Counter(r[2]["room_1"] for r in rows if r[2]["room_1"])
            r2_counts = Counter(r[2]["room_2"] for r in rows if r[2]["room_2"])
            raw_r1 = str(r1_counts.most_common(1)[0][0]) if r1_counts else None
            raw_r2 = str(r2_counts.most_common(1)[0][0]) if r2_counts else None

            req_r1: str | None = None
            req_r2: str | None = None
            pin_cap = 26 if cls.shift == 2 else 30
            if subj == "Технология МУК" and raw_r1 == "МУК":
                req_r1 = "МУК"
            elif subj == "ВД Разговоры о важном":
                cand1 = _compatible_room(raw_r1, subj, room_map)
                if cand1 and pinned_room_hours[(cls.shift, cand1)] + hrs <= pin_cap:
                    req_r1 = cand1
            elif len(r1_counts) == 1 and raw_r1 in {"405", "307", "414", "420"}:
                cand1 = _compatible_room(raw_r1, subj, room_map)
                if cand1 and pinned_room_hours[(cls.shift, cand1)] + hrs <= pin_cap:
                    req_r1 = cand1
                    if is_split and len(r2_counts) == 1 and raw_r2 in {"405", "307", "414", "420"}:
                        cand2 = _compatible_room(raw_r2, subj2 or subj, room_map)
                        if cand2 and cand2 != cand1 and pinned_room_hours[(cls.shift, cand2)] + hrs <= pin_cap:
                            req_r2 = cand2
            if req_r1:
                pinned_room_hours[(cls.shift, req_r1)] += hrs
            if req_r2:
                pinned_room_hours[(cls.shift, req_r2)] += hrs

            fixed_day: int | None = None
            fixed_slot: int | None = None
            is_paired = False
            if subj == "ВД Разговоры о важном" and hrs == 1:
                d0, s0 = rows[0][0], rows[0][1]
                fixed_day = d0
                fixed_slot = s0 if cls.shift == 1 else (s0 + 7)
                max_day = 1
            elif subj == "Технология МУК" and hrs == 2:
                is_paired = True

            t1, t1_conf = pick_teacher(cn, subj, cls.shift, hrs)
            t2: str | None = None
            t2_conf = True
            if is_split:
                t2, t2_conf = pick_teacher(cn, subj2 or subj, cls.shift, hrs, exclude=t1)

            curriculum.append(
                CurriculumItem(
                    class_name=cn,
                    subject=subj,
                    hours_per_week=hrs,
                    teacher_1=t1,
                    is_split=is_split,
                    teacher_2=t2,
                    subject_2=subj2 if is_split else None,
                    is_paired=is_paired,
                    max_per_day=max_day,
                    fixed_day=fixed_day,
                    fixed_slot=fixed_slot,
                    required_room_1=req_r1,
                    required_room_2=req_r2,
                )
            )

            if not t1_conf or not t2_conf or " / " in subj or "(подгр.)" in subj:
                audit_rows.append(
                    {
                        "class_name": cn,
                        "status": "Требует уточнения тарификации" if (not t1_conf or not t2_conf) else "Профильное деление / подгруппа",
                        "subject": subj,
                        "hours": hrs,
                        "detail": f"Уч.1={t1} (каб PDF={raw_r1 or '—'})"
                        + (f"; Уч.2={t2} (каб PDF={raw_r2 or '—'})" if is_split else ""),
                    }
                )

    teachers = sorted(teacher_dict.values(), key=lambda t: t.name)
    settings = SolverSettings(sanpin_enabled=True, canteen_tables=DEFAULT_CANTEEN_TABLES, solver_time_limit=45)
    return classes, rooms, teachers, curriculum, settings, audit_rows, special_notes


def write_school1_workbook(output_path: Path = DEFAULT_OUTPUT_PATH, archive_dir: Path = DEFAULT_ARCHIVE_DIR) -> tuple[Path, list[str], list[str], dict[str, int]]:
    classes, rooms, teachers, curriculum, settings, audit_rows, special_notes = build_school1_dataset(archive_dir)

    wb = Workbook()
    ws_info = wb.active
    ws_info.title = "Инструкция"
    info_rows = [
        ("Пакет исходных данных МБОУ «СОШ № 1 им. Ю.Г. Созонова» (г. Ханты-Мансийск), 2026–2027 уч. год", ""),
        ("Источники", "0003 (1 смена), 0004 (2 смена), 0005/0006/0008 (предметники), 0352 (45 кл. рук., Приказ № 158/1), 0010 (график, Приказ № 156/2), 0187 (столовая, Приказ № 156/12)"),
        ("Лист «Классы»", "Реальные 45 классов (5А–11Г). Смена и макс. уроков/день соответствуют доменным правилам и 0003/0004."),
        ("Лист «Кабинеты»", "Все реальные кабинеты из расписаний 0003 и 0004 (включая 104, 304, 310, 316, 322, 111 НШ, МУК, музей)."),
        ("Лист «Учителя»", "45 реальных кл. руководителей + подтверждённые предметники + слоты [Уточнить ФИО: ...] там, где тарификация по классам отсутствует в открытых PDF."),
        ("Лист «Сверка_и_пробелы»", "Список строк, где нужно подставить точные ФИО учителей из школьной тарификации 2026–2027, плюс заметки по профильным делениям и 6-м классам."),
    ]
    for r_idx, (title, desc) in enumerate(info_rows, start=1):
        c1 = ws_info.cell(row=r_idx, column=1, value=title)
        c2 = ws_info.cell(row=r_idx, column=2, value=desc)
        c1.font = Font(bold=True, size=11 if r_idx == 1 else 10)
        c2.alignment = Alignment(wrap_text=True)
    ws_info.column_dimensions["A"].width = 30
    ws_info.column_dimensions["B"].width = 100

    def style_header(ws, count: int) -> None:
        for col in range(1, count + 1):
            cell = ws.cell(row=1, column=col)
            cell.fill = _HEADER_FILL
            cell.font = _HEADER_FONT
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.row_dimensions[1].height = 24
        ws.freeze_panes = "A2"

    def auto_fit(ws) -> None:
        for col in ws.columns:
            col_letter = get_column_letter(col[0].column)
            longest = max((len(line) for cell in col for line in str(cell.value or "").splitlines()), default=8)
            ws.column_dimensions[col_letter].width = max(12, min(46, longest + 4))

    ws_cls = wb.create_sheet("Классы")
    ws_cls.append(["Класс", "Количество_учеников", "Смена_(авто)", "Макс_уроков_(авто)"])
    style_header(ws_cls, 4)
    for c in classes:
        ws_cls.append([c.name, c.student_count, c.shift, c.max_lessons_per_day])
    auto_fit(ws_cls)

    ws_rooms = wb.create_sheet("Кабинеты")
    ws_rooms.append(["Номер", "Этаж", "Тип_кабинета", "Доп_типы", "Вместимость", "Описание"])
    style_header(ws_rooms, 6)
    dv_rtype = DataValidation(type="list", formula1=f'"{",".join(ROOM_TYPES)}"', allow_blank=False)
    ws_rooms.add_data_validation(dv_rtype)
    dv_rtype.add("C2:C200")
    for r in rooms:
        ws_rooms.append([r.number, r.floor, r.room_type, ", ".join(r.secondary_types), r.capacity, r.description])
    auto_fit(ws_rooms)

    day_short = {0: "Пн", 1: "Вт", 2: "Ср", 3: "Чт", 4: "Пт"}
    ws_t = wb.create_sheet("Учителя")
    ws_t.append([
        "ФИО", "Предметы", "Закрепленный_кабинет", "Макс_часов_в_день",
        "Желаемый_выходной", "Легкие_дни", "Недоступные_дни", "Предпочт_смена",
        "Макс_часов_в_неделю", "Классное_руководство",
    ])
    style_header(ws_t, 10)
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
    auto_fit(ws_t)

    ws_cur = wb.create_sheet("Учебный_план")
    ws_cur.append([
        "Класс", "Предмет", "Часов_в_неделю", "Учитель_1", "Деление",
        "Учитель_2", "Пара", "Макс_в_день", "Фикс_день", "Фикс_слот",
        "Обяз_кабинет_1", "Обяз_кабинет_2",
    ])
    style_header(ws_cur, 12)
    for it in curriculum:
        ws_cur.append([
            it.class_name,
            it.subject,
            it.hours_per_week,
            it.teacher_1,
            "Да" if it.is_split else "Нет",
            it.teacher_2 or "",
            "Да" if it.is_paired else "Нет",
            it.max_per_day,
            day_short[it.fixed_day] if it.fixed_day is not None else "",
            it.fixed_slot if it.fixed_slot is not None else "",
            it.required_room_1 or "",
            it.required_room_2 or "",
        ])
    auto_fit(ws_cur)

    ws_cfg = wb.create_sheet("Настройки")
    ws_cfg.append(["Параметр", "Значение", "Описание"])
    style_header(ws_cfg, 3)
    ws_cfg.append(["sanpin_enabled", "Да" if settings.sanpin_enabled else "Нет", "Оценка расстановки сложных предметов по СанПиН"])
    ws_cfg.append(["canteen_tables", settings.canteen_tables, "Число столов в столовой для одной перемены"])
    ws_cfg.append(["solver_time_limit", settings.solver_time_limit, "Лимит времени генерации расписания (сек)"])
    auto_fit(ws_cfg)

    ws_audit = wb.create_sheet("Сверка_и_пробелы")
    ws_audit.append(["Класс", "Статус", "Предмет_или_метка", "Часов", "Детали_и_что_уточнить"])
    style_header(ws_audit, 5)
    cls_totals = Counter()
    for it in curriculum:
        cls_totals[it.class_name] += it.hours_per_week
    for c in classes:
        ws_audit.append([c.name, "Итого в Учебный_план", "Сумма часов", cls_totals[c.name], f"Лимит по смене: {5 * c.max_lessons_per_day} ч/нед"])
    for n in special_notes:
        ws_audit.append([n["class"], "Внеучебная/временная отметка PDF", n["text"], 0, "Не включена в Учебный_план"])
    for row in audit_rows:
        ws_audit.append([row["class_name"], row["status"], row["subject"], row["hours"], row["detail"]])
        for col in range(1, 6):
            ws_audit.cell(row=ws_audit.max_row, column=col).fill = _WARN_FILL
    auto_fit(ws_audit)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output_path)

    raw_bytes = output_path.read_bytes()
    parsed = parse_excel_upload(raw_bytes)
    val = validate_school_data(parsed.classes, parsed.rooms, parsed.teachers, parsed.curriculum)
    errors = [*parsed.errors, *val.errors]
    warnings = [*parsed.warnings, *val.warnings]
    counts = {
        "classes": len(parsed.classes),
        "rooms": len(parsed.rooms),
        "teachers": len(parsed.teachers),
        "curriculum": len(parsed.curriculum),
        "total_hours": sum(i.hours_per_week for i in parsed.curriculum),
    }
    return output_path, errors, warnings, counts


def main() -> None:
    parser = argparse.ArgumentParser(description="Build verified School #1 2026–2027 Excel workbook")
    parser.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE_DIR)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT_PATH)
    args = parser.parse_args()

    out, errors, warnings, counts = write_school1_workbook(args.out, args.archive)
    print(f"Written: {out}")
    print(f"Counts: {counts}")
    print(f"Errors ({len(errors)}): {errors}")
    print(f"Warnings ({len(warnings)}): {warnings[:10]}")
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
