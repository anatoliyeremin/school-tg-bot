from __future__ import annotations

import csv
from datetime import datetime
import io
import json
import re

from src.domain.bells import shift_lesson_to_global
from src.domain.models import PlannedAbsence, Teacher

_DAY_ALIASES: dict[str, int] = {
    "пн": 0,
    "пон": 0,
    "понедельник": 0,
    "вт": 1,
    "вто": 1,
    "вторник": 1,
    "ср": 2,
    "сре": 2,
    "среда": 2,
    "чт": 3,
    "чет": 3,
    "четверг": 3,
    "пт": 4,
    "пят": 4,
    "пятница": 4,
}

_DAY_PATTERN = re.compile(
    r"\b(понедельник|вторник|среда|четверг|пятница|пн|пон|вт|вто|ср|сре|чт|чет|пт|пят)\b",
    re.IGNORECASE,
)
_SHIFT_PATTERN = re.compile(
    r"(?:(\d)\s*(?:-?[яй])?\s*смен[а-я]*|смен[а-я]*\s*(\d))",
    re.IGNORECASE,
)
_RANGE_PATTERN = re.compile(r"(\d+)\s*[-–—]\s*(\d+)")
_DATE_TOKEN = r"(?:\d{2}\.\d{2}\.\d{4}|\d{4}-\d{2}-\d{2})"
_DATE_RANGE_RE = re.compile(
    rf"^\s*(?:с\s+)?({_DATE_TOKEN})\s*(?:[-–—]|\.\.|по)\s*({_DATE_TOKEN})(.*)$",
    re.IGNORECASE,
)
_DATE_SINGLE_RE = re.compile(rf"^\s*({_DATE_TOKEN})(.*)$", re.IGNORECASE)


def build_google_form_apps_script(teacher_names: list[str]) -> str:
    """Return ready-to-run Google Apps Script creating a teacher preferences form."""
    clean_names = sorted({n.strip() for n in teacher_names if n and n.strip()})
    if not clean_names:
        clean_names = ["Иванова И.И."]
    names_json = json.dumps(clean_names, ensure_ascii=False)
    return (
        "function createTeacherPreferencesForm() {\n"
        "  var form = FormApp.create('Пожелания учителей по расписанию (МБОУ «СОШ № 1»)');\n"
        "  form.setDescription(\n"
        "    'Укажите методический день, строгие выходные, недоступные уроки и плановые отпуска/командировки. '\n"
        "    + 'После сбора ответов скачайте таблицу как CSV и загрузите в бот / Mini App.'\n"
        "  );\n\n"
        f"  var teachers = {names_json};\n"
        "  var nameItem = form.addListItem();\n"
        "  nameItem.setTitle('ФИО учителя');\n"
        "  nameItem.setChoiceValues(teachers);\n"
        "  nameItem.setRequired(true);\n\n"
        "  var strictDays = form.addCheckboxItem();\n"
        "  strictDays.setTitle('Строгие выходные дни');\n"
        "  strictDays.setHelpText('Дни, в которые категорически нельзя ставить уроки.');\n"
        "  strictDays.setChoiceValues(['Пн', 'Вт', 'Ср', 'Чт', 'Пт']);\n\n"
        "  var prefDay = form.addMultipleChoiceItem();\n"
        "  prefDay.setTitle('Желаемый выходной / методдень');\n"
        "  prefDay.setChoiceValues(['Нет', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт']);\n\n"
        "  var unavailSlots = form.addTextItem();\n"
        "  unavailSlots.setTitle('Недоступные уроки');\n"
        "  unavailSlots.setHelpText('Пример: Пн 1 ур.; Вт 1-2 ур.; Ср 2 смена 0 ур.');\n\n"
        "  var plannedAbsences = form.addParagraphTextItem();\n"
        "  plannedAbsences.setTitle('Плановый отпуск / командировки');\n"
        "  plannedAbsences.setHelpText('Пример: 15.12.2026-25.12.2026 Отпуск; 2027-01-12..2027-01-14 Курсы');\n\n"
        "  var maxHours = form.addTextItem();\n"
        "  maxHours.setTitle('Макс. уроков в день');\n"
        "  maxHours.setHelpText('Целое число от 1 до 13 (например, 6). Оставьте пустым, если без изменений.');\n\n"
        "  Logger.log('Форма создана (редактирование): ' + form.getEditUrl());\n"
        "  Logger.log('Ссылка для учителей: ' + form.getPublishedUrl());\n"
        "}\n"
    )


def _decode_csv_text(raw_bytes: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _detect_delimiter(text: str) -> str:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    first = lines[0] if lines else ""
    fallback = ";" if first.count(";") >= first.count(",") else ","
    sample = "\n".join(lines[:5])
    if sample:
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=";,")
            if dialect.delimiter in (";", ","):
                return dialect.delimiter
        except csv.Error:
            return fallback
    return fallback


def _norm_header(header: str) -> str:
    return re.sub(r"\s+", " ", header.strip().lower())


def _norm_name(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip().lower())


def _match_columns(headers: list[str]) -> dict[str, str]:
    col_map: dict[str, str] = {}
    for h in headers:
        low = _norm_header(h)
        if not low:
            continue
        if "name" not in col_map and any(k in low for k in ("фио", "учител", "фамил", "teacher", "name")):
            col_map["name"] = h
        elif "max_hours" not in col_map and any(k in low for k in ("макс", "max_hours")):
            col_map["max_hours"] = h
        elif "unavail_days" not in col_map and any(
            k in low for k in ("строг", "недоступные дн", "выходные дн", "unavailable_days")
        ):
            col_map["unavail_days"] = h
        elif "pref_day_off" not in col_map and any(
            k in low for k in ("желаем", "метод", "preferred_day_off")
        ):
            col_map["pref_day_off"] = h
        elif "unavail_slots" not in col_map and any(
            k in low for k in ("недоступные урок", "недоступные слот", "unavailable_slots", "слот", "урок")
        ):
            col_map["unavail_slots"] = h
        elif "planned" not in col_map and any(
            k in low for k in ("отпуск", "командиров", "отсутств", "planned")
        ):
            col_map["planned"] = h
    return col_map


def _parse_day_list(raw: str) -> tuple[list[int], list[str]]:
    days: list[int] = []
    warnings: list[str] = []
    if _norm_header(raw) in ("нет", "-", "—", "none"):
        return [], []
    for token in re.split(r"[,;/\n]+", raw):
        cleaned = _norm_header(token)
        if not cleaned or cleaned in ("нет", "-", "—"):
            continue
        if cleaned in _DAY_ALIASES:
            days.append(_DAY_ALIASES[cleaned])
        else:
            warnings.append(f"не распознан день '{token.strip()}'")
    return sorted(set(days)), warnings


def _split_slot_segments(raw: str) -> list[str]:
    # Split on ';' or newlines, or on ',' when followed by a weekday name.
    primary = [seg.strip() for seg in re.split(r"[;\n]+", raw) if seg.strip()]
    out: list[str] = []
    comma_day_split = re.compile(
        r",\s*(?=(?:понедельник|вторник|среда|четверг|пятница|пн|пон|вт|вто|ср|сре|чт|чет|пт|пят)\b)",
        re.IGNORECASE,
    )
    for seg in primary:
        out.extend(p.strip() for p in comma_day_split.split(seg) if p.strip())
    return out


def _parse_unavailable_slots(raw: str, default_shift: int) -> tuple[list[str], list[str]]:
    slots: list[str] = []
    warnings: list[str] = []
    if _norm_header(raw) in ("нет", "-", "—", "none"):
        return [], []

    for seg in _split_slot_segments(raw):
        day_match = _DAY_PATTERN.search(seg)
        if not day_match:
            warnings.append(f"не указан день недели в '{seg}'")
            continue
        day_idx = _DAY_ALIASES[day_match.group(1).lower()]

        seg_shift = default_shift if default_shift in (1, 2) else 1
        shift_match = _SHIFT_PATTERN.search(seg)
        if shift_match:
            parsed_shift = int(shift_match.group(1) or shift_match.group(2))
            if parsed_shift in (1, 2):
                seg_shift = parsed_shift
            else:
                warnings.append(f"неверная смена {parsed_shift} в '{seg}'")
                continue

        rest = _DAY_PATTERN.sub(" ", seg)
        rest = _SHIFT_PATTERN.sub(" ", rest)
        lesson_nums: list[int] = []

        def _collect_range(m: re.Match[str]) -> str:
            a, b = int(m.group(1)), int(m.group(2))
            if a <= b:
                lesson_nums.extend(range(a, b + 1))
            else:
                lesson_nums.extend(range(b, a + 1))
            return " "

        rest_no_ranges = _RANGE_PATTERN.sub(_collect_range, rest)
        for num_str in re.findall(r"\d+", rest_no_ranges):
            lesson_nums.append(int(num_str))

        if not lesson_nums:
            warnings.append(f"не указаны номера уроков в '{seg}'")
            continue

        for local_num in lesson_nums:
            try:
                g_slot = shift_lesson_to_global(local_num, seg_shift)
            except ValueError as exc:
                warnings.append(f"'{seg}': {exc}")
                continue
            slots.append(f"{day_idx}:{g_slot}")

    return slots, warnings


def _to_iso_date(token: str) -> str:
    token = token.strip()
    if "." in token:
        return datetime.strptime(token, "%d.%m.%Y").strftime("%Y-%m-%d")
    return datetime.strptime(token, "%Y-%m-%d").strftime("%Y-%m-%d")


def _parse_planned_absences(raw: str, teacher_name: str) -> tuple[list[PlannedAbsence], list[str]]:
    items: list[PlannedAbsence] = []
    warnings: list[str] = []
    if _norm_header(raw) in ("нет", "-", "—", "none"):
        return [], []

    for seg in re.split(r"[;\n]+", raw):
        seg = seg.strip()
        if not seg:
            continue
        m_range = _DATE_RANGE_RE.match(seg)
        m_single = None if m_range else _DATE_SINGLE_RE.match(seg)
        if m_range:
            raw_d1, raw_d2, tail = m_range.group(1), m_range.group(2), m_range.group(3)
        elif m_single:
            raw_d1, raw_d2, tail = m_single.group(1), m_single.group(1), m_single.group(2)
        else:
            warnings.append(f"не распознан период отсутствия '{seg}'")
            continue

        try:
            d1 = _to_iso_date(raw_d1)
            d2 = _to_iso_date(raw_d2)
            reason = tail.strip(" \t-:;,.") or "Отпуск"
            items.append(
                PlannedAbsence(
                    teacher_name=teacher_name,
                    date_from=d1,
                    date_to=d2,
                    reason=reason,
                )
            )
        except ValueError as exc:
            warnings.append(f"'{seg}': {exc}")

    return items, warnings


def parse_teacher_rules_csv(raw_bytes: bytes, existing_teachers: list[Teacher]) -> dict:
    """Parse Google Forms CSV with teacher preferences, slot rules, and planned absences."""
    text = _decode_csv_text(raw_bytes)
    if not text.strip():
        return {"teachers": [], "planned_absences": [], "updated_names": [], "warnings": ["CSV файл пуст."]}

    delimiter = _detect_delimiter(text)
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    headers = list(reader.fieldnames or [])
    col_map = _match_columns(headers)
    if "name" not in col_map:
        return {
            "teachers": [],
            "planned_absences": [],
            "updated_names": [],
            "warnings": ["В CSV не найдена колонка с ФИО учителя."],
        }

    teacher_lookup: dict[str, Teacher] = {_norm_name(t.name): t for t in existing_teachers}
    updated_by_name: dict[str, Teacher] = {}
    planned_absences: list[PlannedAbsence] = []
    warnings: list[str] = []

    for row_idx, row in enumerate(reader, start=2):
        raw_name = (row.get(col_map["name"]) or "").strip()
        if not raw_name:
            continue
        base_teacher = teacher_lookup.get(_norm_name(raw_name))
        if base_teacher is None:
            warnings.append(f"Строка {row_idx}: учитель '{raw_name}' не найден в справочнике.")
            continue

        t = (updated_by_name.get(base_teacher.name) or base_teacher).model_copy(deep=True)

        if "unavail_days" in col_map:
            raw_days = (row.get(col_map["unavail_days"]) or "").strip()
            if raw_days:
                parsed_days, day_warns = _parse_day_list(raw_days)
                t.unavailable_days = parsed_days
                for w in day_warns:
                    warnings.append(f"Строка {row_idx} ({t.name}): {w}")

        if "pref_day_off" in col_map:
            raw_pref = (row.get(col_map["pref_day_off"]) or "").strip()
            if raw_pref:
                if _norm_header(raw_pref) in ("нет", "-", "—", "none"):
                    t.preferred_day_off = None
                else:
                    pref_days, pref_warns = _parse_day_list(raw_pref)
                    if pref_days:
                        t.preferred_day_off = pref_days[0]
                    for w in pref_warns:
                        warnings.append(f"Строка {row_idx} ({t.name}): {w}")

        if "max_hours" in col_map:
            raw_max = (row.get(col_map["max_hours"]) or "").strip()
            if raw_max:
                try:
                    val = int(raw_max)
                    if 1 <= val <= 13:
                        t.max_hours_per_day = val
                    else:
                        warnings.append(f"Строка {row_idx} ({t.name}): макс. уроков '{raw_max}' вне 1..13.")
                except ValueError:
                    warnings.append(f"Строка {row_idx} ({t.name}): неверное число макс. уроков '{raw_max}'.")

        if "unavail_slots" in col_map:
            raw_slots = (row.get(col_map["unavail_slots"]) or "").strip()
            if raw_slots:
                default_shift = t.preferred_shift or 1
                parsed_slots, slot_warns = _parse_unavailable_slots(raw_slots, default_shift)
                t.unavailable_slots = parsed_slots
                for w in slot_warns:
                    warnings.append(f"Строка {row_idx} ({t.name}): {w}")

        if "planned" in col_map:
            raw_planned = (row.get(col_map["planned"]) or "").strip()
            if raw_planned:
                abs_list, abs_warns = _parse_planned_absences(raw_planned, t.name)
                planned_absences.extend(abs_list)
                for w in abs_warns:
                    warnings.append(f"Строка {row_idx} ({t.name}): {w}")

        t = Teacher.model_validate(t.model_dump())
        updated_by_name[t.name] = t

    return {
        "teachers": list(updated_by_name.values()),
        "planned_absences": planned_absences,
        "updated_names": list(updated_by_name.keys()),
        "warnings": warnings,
    }
