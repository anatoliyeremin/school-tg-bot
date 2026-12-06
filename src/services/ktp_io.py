from __future__ import annotations

import csv
from datetime import date, timedelta
import io
import logging
import re
import zipfile

logger = logging.getLogger(__name__)

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from pydantic import BaseModel

from src.domain.constants import DAY_SHORT_RU
from src.domain.models import DailyOverride, ScheduledLesson
from src.domain.school1_2026_2027 import (
    SCHOOL1_CALENDAR_2026_2027_PERIODS,
    SCHOOL1_COMPENSATION_DAYS_2026_2027,
)

try:
    from src.domain.models import KtpTopic
except ImportError:
    class KtpTopic(BaseModel):  # fallback until S8-T1 adds KtpTopic to models.py
        id: int | None = None
        class_name: str
        subject: str
        order_idx: int = 1
        topic: str
        hours: int = 1
        homework: str = ""


RF_PUBLIC_HOLIDAYS_2026_2027: frozenset[str] = frozenset({
    "2026-11-04",
    "2027-02-23",
    "2027-03-08",
    "2027-05-01",
    "2027-05-09",
})

_ALL_DAY_SHORT_RU: tuple[str, ...] = (*DAY_SHORT_RU, "Сб", "Вс")

_LEADING_NUM_RE = re.compile(r"^\s*(?:№\s*\d+\s*[.):\-]?|\d+\s*[.)])\s*")
_PURE_NUM_RE = re.compile(r"^\s*(?:№\s*)?\d+[.):]?\s*$")
_HOURS_PREFIX_RE = re.compile(r"^\s*(\d+)(?:\s*(?:ч|час|часа|часов|h|hr|hrs)\.?)?\s*$", re.IGNORECASE)
_GRADE_PREFIX_RE = re.compile(r"^\s*(\d+)")

_HEADER_ALIASES: dict[str, str] = {
    "класс": "class_name",
    "классы": "class_name",
    "class": "class_name",
    "class_name": "class_name",
    "предмет": "subject",
    "дисциплина": "subject",
    "учебный предмет": "subject",
    "subject": "subject",
    "№": "order_idx",
    "n": "order_idx",
    "no": "order_idx",
    "номер": "order_idx",
    "п/п": "order_idx",
    "№ п/п": "order_idx",
    "номер урока": "order_idx",
    "№ урока": "order_idx",
    "order": "order_idx",
    "order_idx": "order_idx",
    "тема": "topic",
    "тема урока": "topic",
    "наименование темы": "topic",
    "содержание": "topic",
    "topic": "topic",
    "lesson_topic": "topic",
    "title": "topic",
    "часы": "hours",
    "час": "hours",
    "часов": "hours",
    "ч": "hours",
    "кол-во часов": "hours",
    "количество часов": "hours",
    "hours": "hours",
    "hrs": "hours",
    "дз": "homework",
    "д/з": "homework",
    "домашнее задание": "homework",
    "дом. задание": "homework",
    "домашняя работа": "homework",
    "homework": "homework",
    "hw": "homework",
}

_HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
_HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)
_TITLE_FILL = PatternFill("solid", fgColor="D9E1F2")
_TITLE_FONT = Font(color="111827", bold=True, size=12)
_META_FONT = Font(color="1F2937", size=10)
_WARN_FILL = PatternFill("solid", fgColor="FEF3C7")
_WARN_FONT = Font(color="92400E", bold=True, size=10)
_ALT_FILL = PatternFill("solid", fgColor="F9FAFB")
_THIN_SIDE = Side(style="thin", color="D1D5DB")
_BORDER = Border(left=_THIN_SIDE, right=_THIN_SIDE, top=_THIN_SIDE, bottom=_THIN_SIDE)


def _strip_leading_numbering(text: str) -> str:
    return _LEADING_NUM_RE.sub("", text).strip()


def _parse_hours(raw: object, *, default: int = 1) -> tuple[int, bool]:
    """Parse positive integer hours; returns (hours, parsed_ok)."""
    if raw is None:
        return default, True
    if isinstance(raw, bool):
        return default, False
    if isinstance(raw, (int, float)):
        val = int(raw)
        if val >= 1 and abs(raw - val) < 1e-6:
            return val, True
        return default, False

    s = str(raw).strip()
    if not s:
        return default, True
    match = _HOURS_PREFIX_RE.match(s)
    if match:
        val = int(match.group(1))
        return (val, True) if val >= 1 else (default, False)
    try:
        fval = float(s.replace(",", "."))
        ival = int(fval)
        if ival >= 1 and abs(fval - ival) < 1e-6:
            return ival, True
    except ValueError:
        logger.debug("Non-numeric hours value %r; falling back to default=%s", s, default)
    return default, False


def _parse_positive_int(raw: object) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = int(raw)
        return val if val >= 1 and abs(raw - val) < 1e-6 else None
    s = str(raw).strip().lstrip("№#").rstrip(".)")
    if s.isdigit():
        val = int(s)
        return val if val >= 1 else None
    return None


def _split_ktp_line(line: str) -> list[str]:
    for sep in ("\t", "|", ";"):
        if sep in line:
            return [part.strip() for part in line.split(sep)]
    return [line.strip()]


def parse_ktp_text(text: str, class_name: str, subject: str) -> list[KtpTopic]:
    """Parse multi-line plain-text KTP into sequential KtpTopic items."""
    clean_class = class_name.strip()
    clean_subject = subject.strip()
    topics: list[KtpTopic] = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        parts = _split_ktp_line(line)
        if len(parts) == 1:
            raw_topic = parts[0]
            hours = 1
            homework = ""
        elif len(parts) == 2:
            raw_topic = parts[0]
            parsed_hours, ok = _parse_hours(parts[1], default=1)
            if ok and parts[1].strip():
                hours = parsed_hours
                homework = ""
            else:
                hours = 1
                homework = parts[1]
        elif len(parts) >= 4 and _PURE_NUM_RE.match(parts[0]) and parts[1]:
            raw_topic = parts[1]
            hours, _ = _parse_hours(parts[2], default=1)
            homework = parts[3]
        else:
            raw_topic = parts[0]
            hours, _ = _parse_hours(parts[1], default=1)
            homework = parts[2]

        clean_topic = _strip_leading_numbering(raw_topic)
        if not clean_topic:
            continue

        topics.append(
            KtpTopic(
                class_name=clean_class,
                subject=clean_subject,
                order_idx=len(topics) + 1,
                topic=clean_topic,
                hours=hours,
                homework=homework.strip(),
            )
        )

    return topics


def _decode_text_bytes(raw_bytes: bytes) -> tuple[str, list[str]]:
    warnings: list[str] = []
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return raw_bytes.decode(enc), warnings
        except UnicodeDecodeError:
            continue
    warnings.append("Кодировка файла распознана с заменой повреждённых символов (ожидался UTF-8 или CP1251).")
    return raw_bytes.decode("utf-8", errors="replace"), warnings


def _detect_csv_delimiter(text: str, *, is_tsv: bool = False) -> str:
    non_empty = [line for line in text.splitlines() if line.strip()]
    sample = "\n".join(non_empty[:10])
    if is_tsv and "\t" in sample:
        return "\t"
    if sample:
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=";\t,")
            return dialect.delimiter
        except csv.Error as exc:
            logger.debug("csv.Sniffer failed (%s); falling back to separator counts", exc)
    counts = {sep: sample.count(sep) for sep in ("\t", ";", ",")}
    best_sep = max(counts, key=lambda k: counts[k])
    if counts[best_sep] > 0:
        return best_sep
    return "\t" if is_tsv else ";"


def _normalize_header_token(val: object) -> str:
    return re.sub(r"\s+", " ", str(val or "").strip().lower().replace("ё", "е"))


def _detect_header_map(rows: list[list[object]]) -> tuple[int | None, dict[str, int]]:
    for idx, row in enumerate(rows[:10]):
        col_map: dict[str, int] = {}
        for col_idx, cell in enumerate(row):
            token = _normalize_header_token(cell)
            canonical = _HEADER_ALIASES.get(token)
            if canonical and canonical not in col_map:
                col_map[canonical] = col_idx
        if "topic" in col_map or len(col_map) >= 2:
            return idx, col_map
    return None, {}


def _infer_positional_map(rows: list[list[object]]) -> dict[str, int]:
    max_cols = max((len(r) for r in rows), default=0)
    if max_cols <= 1:
        return {"topic": 0}
    if max_cols == 2:
        first_is_num = any(_parse_positive_int(r[0]) is not None for r in rows[:5] if len(r) >= 2)
        return {"order_idx": 0, "topic": 1} if first_is_num else {"topic": 0, "hours": 1}
    if max_cols == 3:
        first_is_num = any(_parse_positive_int(r[0]) is not None for r in rows[:5] if len(r) >= 3)
        if first_is_num:
            return {"order_idx": 0, "topic": 1, "hours": 2}
        return {"topic": 0, "hours": 1, "homework": 2}
    if max_cols == 4:
        return {"order_idx": 0, "topic": 1, "hours": 2, "homework": 3}
    if max_cols == 5:
        return {"class_name": 0, "subject": 1, "topic": 2, "hours": 3, "homework": 4}
    return {
        "class_name": 0,
        "subject": 1,
        "order_idx": 2,
        "topic": 3,
        "hours": 4,
        "homework": 5,
    }


def _parse_tabular_rows(
    rows: list[list[object]],
    *,
    default_class: str,
    default_subject: str,
) -> tuple[list[KtpTopic], list[str]]:
    warnings: list[str] = []
    non_empty_rows = [r for r in rows if any(str(c or "").strip() for c in r)]
    if not non_empty_rows:
        return [], ["Файл не содержит заполненных строк КТП."]

    hdr_idx, col_map = _detect_header_map(non_empty_rows)
    if hdr_idx is not None:
        data_rows = non_empty_rows[hdr_idx + 1 :]
    else:
        col_map = _infer_positional_map(non_empty_rows)
        data_rows = non_empty_rows
        warnings.append("Заголовки таблицы не распознаны; применено позиционное сопоставление колонок.")

    if "topic" not in col_map:
        return [], warnings + ["В таблице не найдена колонка с темой урока («Тема»)."]

    topics: list[KtpTopic] = []
    seen_missing_class_warn = False
    seen_missing_subject_warn = False
    bad_hours_rows: list[int] = []

    for row_num, row in enumerate(data_rows, start=1):
        def _cell(key: str) -> object:
            c_idx = col_map.get(key)
            if c_idx is None or c_idx >= len(row):
                return None
            return row[c_idx]

        raw_topic = str(_cell("topic") or "").strip()
        if not raw_topic:
            continue

        row_class = str(_cell("class_name") or "").strip() or default_class.strip()
        row_subject = str(_cell("subject") or "").strip() or default_subject.strip()
        if not row_class and not seen_missing_class_warn:
            warnings.append("Не указан класс (ни в колонке «Класс», ни по умолчанию).")
            seen_missing_class_warn = True
        if not row_subject and not seen_missing_subject_warn:
            warnings.append("Не указан предмет (ни в колонке «Предмет», ни по умолчанию).")
            seen_missing_subject_warn = True

        parsed_order = _parse_positive_int(_cell("order_idx")) if "order_idx" in col_map else None
        order_idx = parsed_order if parsed_order is not None else (len(topics) + 1)

        hours_val, hours_ok = _parse_hours(_cell("hours"), default=1)
        if not hours_ok:
            bad_hours_rows.append(row_num)

        homework = str(_cell("homework") or "").strip()
        topics.append(
            KtpTopic(
                class_name=row_class,
                subject=row_subject,
                order_idx=order_idx,
                topic=raw_topic,
                hours=hours_val,
                homework=homework,
            )
        )

    if bad_hours_rows:
        sample = ", ".join(str(n) for n in bad_hours_rows[:5])
        warnings.append(f"В строках ({sample}) некорректное значение часов; подставлено 1 ч.")
    if not topics:
        warnings.append("Не удалось извлечь ни одной темы КТП из таблицы.")

    return topics, warnings


def parse_ktp_upload(
    filename: str,
    raw_bytes: bytes,
    *,
    default_class: str = "",
    default_subject: str = "",
) -> tuple[list[KtpTopic], list[str]]:
    """Parse uploaded KTP file (.xlsx, .csv, .tsv, or .txt) into (topics, warnings)."""
    ext = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""
    if not raw_bytes:
        return [], ["Загруженный файл пуст."]

    if ext == ".txt":
        text, warnings = _decode_text_bytes(raw_bytes)
        topics = parse_ktp_text(text, default_class, default_subject)
        if not topics:
            warnings.append("В текстовом файле не найдено ни одной темы КТП.")
        return topics, warnings

    if ext in {".csv", ".tsv"}:
        text, warnings = _decode_text_bytes(raw_bytes)
        delimiter = _detect_csv_delimiter(text, is_tsv=(ext == ".tsv"))
        rows = [list(r) for r in csv.reader(io.StringIO(text), delimiter=delimiter)]
        topics, tab_warnings = _parse_tabular_rows(
            rows,
            default_class=default_class,
            default_subject=default_subject,
        )
        return topics, warnings + tab_warnings

    if ext == ".xlsx":
        try:
            wb = load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
        except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
            return [], [f"Не удалось прочитать файл Excel (.xlsx): {exc}"]

        try:
            ws = wb.active
            if ws is None:
                return [], ["Книга Excel не содержит активного листа."]
            rows = [list(row) for row in ws.iter_rows(values_only=True)]
        finally:
            wb.close()

        return _parse_tabular_rows(
            rows,
            default_class=default_class,
            default_subject=default_subject,
        )

    return [], [f"Неподдерживаемый формат файла '{ext or filename}'. Поддерживаются .xlsx, .csv, .tsv, .txt."]


def _extract_grade_or_none(class_name: str) -> int | None:
    match = _GRADE_PREFIX_RE.match(class_name.strip())
    return int(match.group(1)) if match else None


def _is_calendar_holiday(date_str: str, grade: int | None) -> bool:
    if date_str in RF_PUBLIC_HOLIDAYS_2026_2027:
        return True
    for period in SCHOOL1_CALENDAR_2026_2027_PERIODS:
        if period["start"] <= date_str <= period["end"]:
            kind = period["kind"]
            if kind == "holiday":
                return True
            if kind == "extra_holiday_grade1" and grade == 1:
                return True
    return False


def _resolve_effective_weekday(cur_date: date, grade: int | None) -> int | None:
    date_str = cur_date.isoformat()
    if _is_calendar_holiday(date_str, grade):
        return None
    comp = SCHOOL1_COMPENSATION_DAYS_2026_2027.get(date_str)
    if comp is not None:
        return int(comp["target_weekday"])
    raw_wd = cur_date.weekday()
    if raw_wd >= 5:
        return None
    return raw_wd


def _match_lesson_for_subject(
    lesson: ScheduledLesson,
    clean_class: str,
    clean_subject: str,
) -> tuple[bool, bool, str, str] | None:
    """Return (matches_g1, matches_g2, teacher, room) if lesson belongs to (class, subject)."""
    if lesson.class_name.strip() != clean_class:
        return None
    m1 = lesson.subject.strip() == clean_subject
    m2 = bool(lesson.subject_2 and lesson.subject_2.strip() == clean_subject)
    if not (m1 or m2):
        return None

    if m1 and m2:
        t1 = lesson.teacher_1.strip()
        t2 = (lesson.teacher_2 or "").strip()
        teacher = f"{t1} / {t2}" if t2 and t2 != t1 else t1
        r1 = lesson.room_1.strip()
        r2 = (lesson.room_2 or "").strip()
        room = f"{r1} / {r2}" if r2 and r2 != r1 else r1
    elif m2:
        teacher = (lesson.teacher_2 or lesson.teacher_1).strip()
        room = (lesson.room_2 or lesson.room_1).strip()
    else:
        teacher = lesson.teacher_1.strip()
        room = lesson.room_1.strip()
    return m1, m2, teacher, room


def _is_lesson_cancelled(
    overrides: list[DailyOverride],
    matches_g1: bool,
    matches_g2: bool,
    lesson: ScheduledLesson,
) -> tuple[bool, str | None, str | None]:
    """Check cancel overrides and adjust teacher/room when only one split group is cancelled."""
    active_g1 = matches_g1
    active_g2 = matches_g2

    for ov in overrides:
        if ov.action != "cancel":
            continue
        if ov.cancelled_group is None:
            return True, None, None
        if ov.cancelled_group == 1:
            if not lesson.is_split:
                return True, None, None
            active_g1 = False
        elif ov.cancelled_group == 2:
            if not lesson.is_split:
                return True, None, None
            active_g2 = False

    if not (active_g1 or active_g2):
        return True, None, None
    if matches_g1 and matches_g2 and (active_g1 != active_g2):
        if active_g2:
            return False, (lesson.teacher_2 or lesson.teacher_1).strip(), (lesson.room_2 or lesson.room_1).strip()
        return False, lesson.teacher_1.strip(), lesson.room_1.strip()
    return False, None, None


def distribute_ktp_topics(
    class_name: str,
    subject: str,
    topics: list[KtpTopic],
    master_lessons: list[ScheduledLesson],
    *,
    start_date: str = "2026-09-01",
    end_date: str = "2027-05-26",
    daily_overrides: list[DailyOverride] | None = None,
) -> dict:
    """Distribute KtpTopic items across real calendar lesson slots for (class_name, subject)."""
    clean_class = class_name.strip()
    clean_subject = subject.strip()
    d_start = date.fromisoformat(start_date.strip())
    d_end = date.fromisoformat(end_date.strip())
    grade = _extract_grade_or_none(clean_class)

    lessons_by_day: dict[int, list[tuple[ScheduledLesson, bool, bool, str, str]]] = {
        d: [] for d in range(5)
    }
    for lesson in master_lessons:
        matched = _match_lesson_for_subject(lesson, clean_class, clean_subject)
        if matched is not None and 0 <= lesson.day <= 4:
            m1, m2, teacher, room = matched
            lessons_by_day[lesson.day].append((lesson, m1, m2, teacher, room))
    for day_list in lessons_by_day.values():
        day_list.sort(key=lambda item: item[0].global_slot)

    overrides_by_key: dict[tuple[str, int], list[DailyOverride]] = {}
    for ov in daily_overrides or ():
        if ov.class_name.strip() == clean_class:
            key = (ov.date_str.strip(), ov.global_slot)
            overrides_by_key.setdefault(key, []).append(ov)

    available_slots: list[dict[str, object]] = []
    cur = d_start
    while cur <= d_end:
        eff_wd = _resolve_effective_weekday(cur, grade)
        if eff_wd is not None:
            date_str = cur.isoformat()
            for lesson, m1, m2, teacher, room in lessons_by_day.get(eff_wd, ()):
                slot_overrides = overrides_by_key.get((date_str, lesson.global_slot), [])
                cancelled, adj_teacher, adj_room = _is_lesson_cancelled(
                    slot_overrides, m1, m2, lesson
                )
                if cancelled:
                    continue
                available_slots.append(
                    {
                        "date": date_str,
                        "weekday": eff_wd,
                        "global_slot": lesson.global_slot,
                        "teacher": adj_teacher if adj_teacher is not None else teacher,
                        "room": adj_room if adj_room is not None else room,
                    }
                )
        cur += timedelta(days=1)

    ordered_topics = sorted(topics, key=lambda t: t.order_idx)
    total_topic_hours = sum(max(1, t.hours) for t in ordered_topics)
    total_available_slots = len(available_slots)

    scheduled: list[dict] = []
    unplaced: list[dict] = []
    slot_cursor = 0

    for t in ordered_topics:
        hrs = max(1, t.hours)
        placed_for_topic = 0
        for part_idx in range(1, hrs + 1):
            if slot_cursor >= total_available_slots:
                break
            slot_info = available_slots[slot_cursor]
            slot_cursor += 1
            placed_for_topic += 1
            scheduled.append(
                {
                    "lesson_num": len(scheduled) + 1,
                    "date": slot_info["date"],
                    "weekday": slot_info["weekday"],
                    "global_slot": slot_info["global_slot"],
                    "order_idx": t.order_idx,
                    "topic": t.topic,
                    "hour_part": f"{part_idx}/{hrs}" if hrs > 1 else "",
                    "homework": t.homework,
                    "teacher": slot_info["teacher"],
                    "room": slot_info["room"],
                }
            )
        remaining = hrs - placed_for_topic
        if remaining > 0:
            unplaced.append(
                {
                    "order_idx": t.order_idx,
                    "topic": t.topic,
                    "hours": remaining,
                    "homework": t.homework,
                }
            )

    return {
        "class_name": clean_class,
        "subject": clean_subject,
        "start_date": d_start.isoformat(),
        "end_date": d_end.isoformat(),
        "total_topic_hours": total_topic_hours,
        "total_available_slots": total_available_slots,
        "overflow_hours": max(0, total_topic_hours - total_available_slots),
        "spare_slots": max(0, total_available_slots - total_topic_hours),
        "scheduled": scheduled,
        "unplaced": unplaced,
    }


def _style_header_row(ws, row_idx: int, col_count: int) -> None:
    for col in range(1, col_count + 1):
        cell = ws.cell(row=row_idx, column=col)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = _BORDER
    ws.row_dimensions[row_idx].height = 24


def _auto_fit_columns(ws, min_width: int = 10, max_width: int = 48, *, start_row: int = 1) -> None:
    for col in ws.columns:
        col_letter = get_column_letter(col[0].column)
        longest = 0
        for cell in col:
            if cell.row < start_row:
                continue
            val = str(cell.value or "")
            for line in val.splitlines():
                if len(line) > longest:
                    longest = len(line)
        ws.column_dimensions[col_letter].width = max(min_width, min(max_width, longest + 4))


def generate_ktp_template_workbook() -> bytes:
    """Generate a styled .xlsx KTP import template with 3 sample rows."""
    wb = Workbook()
    ws = wb.active
    ws.title = "КТП_шаблон"

    headers = ["Класс", "Предмет", "№", "Тема урока", "Часы", "Домашнее задание"]
    ws.append(headers)
    _style_header_row(ws, 1, len(headers))

    samples = [
        ["5А", "Математика", 1, "Натуральные числа и шкалы", 2, "§1, № 12–16"],
        ["5А", "Математика", 2, "Отрезок. Длина отрезка. Треугольник", 2, "§2, № 31–35"],
        ["5А", "Математика", 3, "Плоскость. Прямая. Луч", 1, "§3, № 75, 78"],
    ]
    for r_idx, row in enumerate(samples, start=2):
        ws.append(row)
        for c_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=r_idx, column=c_idx)
            cell.border = _BORDER
            cell.alignment = Alignment(
                horizontal="center" if c_idx in {1, 3, 5} else "left",
                vertical="center",
                wrap_text=True,
            )
            if r_idx % 2 == 1:
                cell.fill = _ALT_FILL
        ws.row_dimensions[r_idx].height = 22

    ws.freeze_panes = "A2"
    _auto_fit_columns(ws)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_ktp_workbook(distribution: dict) -> bytes:
    """Export distributed KTP calendar plan to a styled .xlsx workbook."""
    wb = Workbook()
    ws = wb.active
    ws.title = "КТП"

    class_name = str(distribution.get("class_name", ""))
    subject = str(distribution.get("subject", ""))
    start_date = str(distribution.get("start_date", ""))
    end_date = str(distribution.get("end_date", ""))
    total_hours = int(distribution.get("total_topic_hours", 0))
    available_slots = int(distribution.get("total_available_slots", 0))
    overflow_hours = int(distribution.get("overflow_hours", 0))
    spare_slots = int(distribution.get("spare_slots", 0))
    scheduled = list(distribution.get("scheduled") or [])
    unplaced = list(distribution.get("unplaced") or [])

    col_count = 9
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=col_count)
    ws.cell(row=1, column=1, value="Календарно-тематическое планирование")
    for c in range(1, col_count + 1):
        cell = ws.cell(row=1, column=c)
        cell.fill = _TITLE_FILL
        cell.font = _TITLE_FONT
        cell.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 26

    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=col_count)
    ws.cell(
        row=2,
        column=1,
        value=f"Класс: {class_name} | Предмет: {subject} | Период: {start_date} — {end_date}",
    ).font = _META_FONT

    ws.merge_cells(start_row=3, start_column=1, end_row=3, end_column=col_count)
    ws.cell(
        row=3,
        column=1,
        value=f"Часов по КТП: {total_hours} | Доступно уроков: {available_slots} | Свободный резерв: {spare_slots}",
    ).font = _META_FONT

    next_row = 4
    if overflow_hours > 0:
        ws.merge_cells(start_row=next_row, start_column=1, end_row=next_row, end_column=col_count)
        warn_cell = ws.cell(
            row=next_row,
            column=1,
            value=(
                f"Внимание: не хватает {overflow_hours} ч. учебных слотов в выбранном периоде "
                "(подробности на листе «Нераспределённые»)."
            ),
        )
        for c in range(1, col_count + 1):
            cell = ws.cell(row=next_row, column=c)
            cell.fill = _WARN_FILL
            cell.font = _WARN_FONT
            cell.border = _BORDER
        warn_cell.alignment = Alignment(horizontal="left", vertical="center")
        ws.row_dimensions[next_row].height = 22
        next_row += 1

    header_row = next_row + 1
    headers = ["№", "Дата", "День", "Слот", "Тема урока", "Часть", "ДЗ", "Учитель", "Кабинет"]
    for c_idx, title in enumerate(headers, start=1):
        ws.cell(row=header_row, column=c_idx, value=title)
    _style_header_row(ws, header_row, col_count)

    for idx, item in enumerate(scheduled):
        r_idx = header_row + 1 + idx
        wd = int(item.get("weekday", 0))
        day_label = _ALL_DAY_SHORT_RU[wd] if 0 <= wd < len(_ALL_DAY_SHORT_RU) else str(wd)
        row_values = [
            item.get("lesson_num", idx + 1),
            item.get("date", ""),
            day_label,
            item.get("global_slot", ""),
            item.get("topic", ""),
            item.get("hour_part", ""),
            item.get("homework", ""),
            item.get("teacher", ""),
            item.get("room", ""),
        ]
        for c_idx, val in enumerate(row_values, start=1):
            cell = ws.cell(row=r_idx, column=c_idx, value=val)
            cell.border = _BORDER
            cell.alignment = Alignment(
                horizontal="center" if c_idx in {1, 2, 3, 4, 6, 9} else "left",
                vertical="center",
                wrap_text=True,
            )
            if idx % 2 == 1:
                cell.fill = _ALT_FILL
        ws.row_dimensions[r_idx].height = 22

    ws.freeze_panes = f"A{header_row + 1}"
    _auto_fit_columns(ws, start_row=header_row)

    if unplaced:
        ws_unplaced = wb.create_sheet(title="Нераспределённые")
        u_headers = ["№", "Тема урока", "Неразмещённые часы", "Домашнее задание"]
        ws_unplaced.append(u_headers)
        _style_header_row(ws_unplaced, 1, len(u_headers))
        for idx, item in enumerate(unplaced):
            r_idx = idx + 2
            u_vals = [
                item.get("order_idx", idx + 1),
                item.get("topic", ""),
                item.get("hours", 1),
                item.get("homework", ""),
            ]
            for c_idx, val in enumerate(u_vals, start=1):
                cell = ws_unplaced.cell(row=r_idx, column=c_idx, value=val)
                cell.border = _BORDER
                cell.alignment = Alignment(
                    horizontal="center" if c_idx in {1, 3} else "left",
                    vertical="center",
                    wrap_text=True,
                )
                if idx % 2 == 1:
                    cell.fill = _ALT_FILL
            ws_unplaced.row_dimensions[r_idx].height = 22
        ws_unplaced.freeze_panes = "A2"
        _auto_fit_columns(ws_unplaced)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
