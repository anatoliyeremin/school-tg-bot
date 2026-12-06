from __future__ import annotations

import html
from collections import defaultdict
from datetime import date, datetime, timedelta

from src.domain.bells import BellSlot, get_day_bells, global_to_shift_lesson
from src.domain.constants import DAY_NAMES_RU, DAY_SHORT_RU, parse_grade_from_class_name, get_shift_for_grade
from src.domain.school1_2026_2027 import get_compensation_day_info
from src.domain.models import (
    CanteenAssignment,
    DailyOverride,
    ScheduledLesson,
    SchoolClass,
    ShortenedDayConfig,
)


def parse_date_str(date_str: str) -> date:
    return datetime.strptime(date_str.strip(), "%Y-%m-%d").date()


def date_to_weekday(date_str: str) -> int:
    """Return 0..4 (Mon..Fri) or Monday (0) for official compensation dates, else raise ValueError."""
    d = parse_date_str(date_str)
    iso = d.strftime("%Y-%m-%d")
    comp = get_compensation_day_info(iso)
    if comp is not None:
        return int(comp["target_weekday"])
    wd = d.weekday()
    if wd > 4:
        raise ValueError(f"{date_str} — выходной день ({['Пн','Вт','Ср','Чт','Пт','Сб','Вс'][wd]}). Расписание строится на Пн–Пт.")
    return wd


def get_next_school_dates(count: int = 5, start_from: date | None = None) -> list[str]:
    cur = start_from or date.today()
    out: list[str] = []
    while len(out) < count:
        iso = cur.strftime("%Y-%m-%d")
        if cur.weekday() <= 4 or get_compensation_day_info(iso) is not None:
            out.append(iso)
        cur += timedelta(days=1)
    return out


def apply_overrides_and_shortened(
    master_lessons: list[ScheduledLesson],
    overrides: list[DailyOverride],
    shortened_cfg: ShortenedDayConfig | None,
    classes_map: dict[str, SchoolClass] | None = None,
    bells_map: dict[int, BellSlot] | None = None,
) -> tuple[list[ScheduledLesson], dict[int, BellSlot]]:
    """
    Combine master schedule for a weekday with DailyOverride actions and optional ShortenedDayConfig
    without mutating master_schedule.
    """
    if not master_lessons and not overrides:
        day = 0
        if bells_map is not None:
            return [], bells_map
        bells = get_day_bells(
            day,
            lesson_minutes=shortened_cfg.lesson_minutes if shortened_cfg else None,
            break_minutes=shortened_cfg.break_minutes if shortened_cfg else 10,
            max_lessons=shortened_cfg.max_lessons if shortened_cfg else None,
        )
        return [], bells

    day = master_lessons[0].day if master_lessons else overrides[0].day
    grid: dict[tuple[str, int], ScheduledLesson] = {
        (l.class_name, l.global_slot): l.model_copy() for l in master_lessons
    }

    for ov in overrides:
        key = (ov.class_name, ov.global_slot)
        if ov.action in ("cancel", "move_out"):
            if ov.action == "cancel" and ov.cancelled_group in (1, 2):
                existing = grid.get(key)
                if existing and existing.is_split and existing.teacher_2:
                    if ov.cancelled_group == 1:
                        grid[key] = ScheduledLesson(
                            day=existing.day,
                            global_slot=existing.global_slot,
                            class_name=existing.class_name,
                            subject=existing.subject_2 or existing.subject,
                            teacher_1=existing.teacher_2,
                            room_1=existing.room_2 or existing.room_1,
                            is_split=False,
                            subject_2=None,
                            teacher_2=None,
                            room_2=None,
                            curriculum_id=existing.curriculum_id,
                            is_substituted=True,
                            substitution_note=ov.reason or "1 гр. отменена (2 гр. учится)",
                        )
                    else:
                        grid[key] = ScheduledLesson(
                            day=existing.day,
                            global_slot=existing.global_slot,
                            class_name=existing.class_name,
                            subject=existing.subject,
                            teacher_1=existing.teacher_1,
                            room_1=existing.room_1,
                            is_split=False,
                            subject_2=None,
                            teacher_2=None,
                            room_2=None,
                            curriculum_id=existing.curriculum_id,
                            is_substituted=True,
                            substitution_note=ov.reason or "2 гр. отменена (1 гр. учится)",
                        )
                    continue
            grid.pop(key, None)
        elif ov.action in ("replace", "move_in"):
            existing = grid.get(key)
            subj = ov.subject or (existing.subject if existing else "Замена")
            is_split = ov.is_split if ov.subject else (existing.is_split if existing else False)
            subj2 = (ov.subject_2 or (existing.subject_2 if existing else None)) if is_split else None
            grid[key] = ScheduledLesson(
                day=ov.day,
                global_slot=ov.global_slot,
                class_name=ov.class_name,
                subject=subj,
                teacher_1=ov.new_teacher_1 or (existing.teacher_1 if existing else ""),
                room_1=ov.new_room_1 or (existing.room_1 if existing else ""),
                is_split=is_split,
                subject_2=subj2,
                teacher_2=(ov.new_teacher_2 if ov.new_teacher_2 is not None else (existing.teacher_2 if existing else None)) if is_split else None,
                room_2=(ov.new_room_2 if ov.new_room_2 is not None else (existing.room_2 if existing else None)) if is_split else None,
                curriculum_id=existing.curriculum_id if existing else None,
                is_substituted=True,
                substitution_note=ov.reason or ("Перенос" if ov.action == "move_in" else "Замена"),
            )

    lessons = list(grid.values())

    if shortened_cfg is not None:
        bells = (
            bells_map
            if bells_map is not None
            else get_day_bells(
                day,
                lesson_minutes=shortened_cfg.lesson_minutes,
                break_minutes=shortened_cfg.break_minutes,
                max_lessons=shortened_cfg.max_lessons,
            )
        )
        by_class: dict[str, list[ScheduledLesson]] = defaultdict(list)
        for les in lessons:
            by_class[les.class_name].append(les)

        trimmed: list[ScheduledLesson] = []
        for cls_name, cls_lessons in by_class.items():
            cls_lessons.sort(key=lambda l: l.global_slot)
            if classes_map and cls_name in classes_map:
                shift = classes_map[cls_name].shift
            else:
                shift = get_shift_for_grade(parse_grade_from_class_name(cls_name))

            base_slot = 1 if shift == 1 else 8
            for idx, les in enumerate(cls_lessons[: shortened_cfg.max_lessons]):
                copy_les = les.model_copy()
                copy_les.global_slot = base_slot + idx
                trimmed.append(copy_les)
        lessons = trimmed
    else:
        bells = bells_map if bells_map is not None else get_day_bells(day)

    lessons.sort(key=lambda l: (l.global_slot, l.class_name))
    return lessons, bells


_UNSET = object()


async def get_effective_day_schedule(
    repo,
    date_str: str,
    *,
    overrides: list[DailyOverride] | None = None,
    shortened: object = _UNSET,
    classes: list[SchoolClass] | dict[str, SchoolClass] | None = None,
    bells_map: dict[int, BellSlot] | None = None,
) -> tuple[list[ScheduledLesson], dict[int, BellSlot], ShortenedDayConfig | None]:
    wd = date_to_weekday(date_str)
    master = await repo.get_master_schedule(day=wd)
    if overrides is None:
        overrides = await repo.get_daily_overrides(date_str)
    if shortened is _UNSET:
        shortened_cfg: ShortenedDayConfig | None = await repo.get_shortened_day(date_str)
    elif shortened is None or isinstance(shortened, ShortenedDayConfig):
        shortened_cfg = shortened
    else:
        raise TypeError(f"Invalid shortened config type: {type(shortened)!r}")
    if classes is None:
        classes = await repo.get_classes()
    classes_map = classes if isinstance(classes, dict) else {c.name: c for c in classes}
    lessons, bells = apply_overrides_and_shortened(
        master,
        overrides,
        shortened_cfg,
        classes_map,
        bells_map=bells_map,
    )
    return lessons, bells, shortened_cfg


def _esc(val: object) -> str:
    return html.escape(str(val or ""), quote=False)


def _format_subject_pair(subject: str | None, subject_2: str | None, is_split: bool = False) -> str:
    """Format subject pair 'subj / subj2' when subject_2 is non-empty and differs from subject."""
    del is_split
    s1 = (subject or "").strip()
    s2 = (subject_2 or "").strip()
    if s2 and s2 != s1:
        return f"{s1} / {s2}" if s1 else s2
    return s1


def _subject_icon(subject: str) -> str:
    low = subject.lower()
    if "разговоры" in low or "горизонт" in low or "вд" in low:
        return "⭐"
    if any(k in low for k in ("матем", "мат(", "алгебр", "геометр", "вероят")):
        return "📐"
    if "рус" in low or "литерат" in low:
        return "📖"
    if "ин.яз" in low or "англ" in low or "иностр" in low:
        return "🇬🇧"
    if "истор" in low or "обществ" in low or "право" in low:
        return "🏛"
    if "физик" in low:
        return "⚡"
    if "хим" in low and "биохим" not in low:
        return "🧪"
    if "биолог" in low or "эколог" in low or "генет" in low:
        return "🧬"
    if "географ" in low:
        return "🌍"
    if "информ" in low or "программ" in low:
        return "💻"
    if "труд" in low or "техн" in low:
        return "🛠"
    if "ф/к" in low or "физкульт" in low or "физическ" in low:
        return "🏃"
    if "музык" in low or "искусств" in low or "мхк" in low:
        return "🎵"
    if "изо" in low:
        return "🎨"
    if "обзр" in low or "обж" in low or "офг" in low:
        return "🛡"
    return "📘"


def _split_oversized_block(block: str, limit: int) -> list[str]:
    open_tag = ""
    close_tag = ""
    inner = block
    for prefix in ("<blockquote expandable>", "<blockquote>"):
        if block.startswith(prefix) and block.endswith("</blockquote>"):
            open_tag = prefix
            close_tag = "</blockquote>"
            inner = block[len(prefix) : -len("</blockquote>")]
            break

    effective_limit = max(100, limit - len(open_tag) - len(close_tag))
    out: list[str] = []
    sub_lines: list[str] = []
    sub_len = 0
    for line in inner.splitlines(keepends=True):
        if sub_len + len(line) > effective_limit and sub_lines:
            out.append(f"{open_tag}{''.join(sub_lines).rstrip(chr(10))}{close_tag}")
            sub_lines = [line]
            sub_len = len(line)
        else:
            sub_lines.append(line)
            sub_len += len(line)
    if sub_lines:
        out.append(f"{open_tag}{''.join(sub_lines).rstrip(chr(10))}{close_tag}")
    return out


def split_telegram_text(text: str, limit: int = 3900) -> list[str]:
    """Split HTML message along card boundaries (\\n\\n) so tags never break across chunks."""
    if len(text) <= limit:
        return [text]

    blocks = text.split("\n\n")
    chunks: list[str] = []
    current: list[str] = []
    cur_len = 0

    for block in blocks:
        sep_len = 2 if current else 0
        if len(block) > limit:
            if current:
                chunks.append("\n\n".join(current))
                current = []
                cur_len = 0
            chunks.extend(_split_oversized_block(block, limit))
            continue

        if cur_len + sep_len + len(block) > limit and current:
            chunks.append("\n\n".join(current))
            current = [block]
            cur_len = len(block)
        else:
            current.append(block)
            cur_len += sep_len + len(block)

    if current:
        chunks.append("\n\n".join(current))
    return chunks


def _time_chip(global_slot: int, day: int, bells_map: dict[int, BellSlot]) -> str:
    b = bells_map.get(global_slot)
    return b.time_range if b else f"слот {global_slot}"


def _format_lesson_lines(
    les: ScheduledLesson,
    shift: int,
    day: int,
    bells_map: dict[int, BellSlot],
) -> list[str]:
    local_num = global_to_shift_lesson(les.global_slot, shift)
    t_range = _esc(_time_chip(les.global_slot, day, bells_map))
    icon = _subject_icon(les.subject)
    subj = _esc(les.subject)
    badge = (
        f"  ⚠️ <i>{_esc(les.substitution_note)}</i>"
        if les.is_substituted and les.substitution_note
        else ("  ⚠️" if les.is_substituted else "")
    )
    if les.is_split and les.teacher_2:
        subj_pair = _esc(_format_subject_pair(les.subject, les.subject_2, les.is_split))
        subj2 = _esc(les.subject_2 or les.subject)
        g1_prefix = f"{subj} · " if les.subject_2 and les.subject_2.strip() != les.subject.strip() else ""
        return [
            f"<b>{local_num}.</b> <code>{t_range}</code>  {icon} <b>{subj_pair}</b>{badge}",
            f"    ├ 1 гр.: {g1_prefix}<i>{_esc(les.teacher_1)}</i> · каб. <code>{_esc(les.room_1)}</code>",
            f"    └ 2 гр.: {subj2} · <i>{_esc(les.teacher_2)}</i> · каб. <code>{_esc(les.room_2)}</code>",
        ]
    return [
        f"<b>{local_num}.</b> <code>{t_range}</code>  {icon} <b>{subj}</b> · <i>{_esc(les.teacher_1)}</i> · каб. <code>{_esc(les.room_1)}</code>{badge}"
    ]


def format_class_day(
    class_name: str,
    day: int,
    lessons: list[ScheduledLesson],
    bells_map: dict[int, BellSlot],
    *,
    date_label: str | None = None,
    canteen: CanteenAssignment | None = None,
    shortened: ShortenedDayConfig | None = None,
) -> str:
    shift = get_shift_for_grade(parse_grade_from_class_name(class_name))
    day_title = f"{DAY_NAMES_RU[day]}" + (f" · <code>{_esc(date_label)}</code>" if date_label else "")
    blocks: list[str] = [f"📚 <b>Расписание <code>{_esc(class_name)}</code></b>  <i>({shift} смена)</i>\n📅 {day_title}"]

    meta: list[str] = []
    if shortened:
        meta.append(f"⏱ Сокращенный день: уроки по <b>{shortened.lesson_minutes} мин</b>, до <b>{shortened.max_lessons} ур.</b>")
    if canteen:
        meta.append(f"🍽 Столовая: после <b>{canteen.break_number}-го урока</b> (стол №{canteen.table_number})")
    if meta:
        blocks.append("<blockquote>" + "\n".join(meta) + "</blockquote>")

    cls_lessons = sorted([l for l in lessons if l.class_name == class_name], key=lambda l: l.global_slot)
    if not cls_lessons:
        blocks.append("<blockquote>Уроков нет.</blockquote>")
    else:
        rows: list[str] = []
        for les in cls_lessons:
            rows.extend(_format_lesson_lines(les, shift, day, bells_map))
        blocks.append("<blockquote>" + "\n".join(rows) + "</blockquote>")
    return "\n\n".join(blocks)


def format_class_week(
    class_name: str,
    lessons: list[ScheduledLesson],
    canteen: CanteenAssignment | None = None,
    bells_by_day: dict[int, dict[int, BellSlot]] | None = None,
) -> str:
    shift = get_shift_for_grade(parse_grade_from_class_name(class_name))
    blocks: list[str] = [f"🗓 <b>Недельное расписание <code>{_esc(class_name)}</code></b>  <i>({shift} смена)</i>"]
    if canteen:
        blocks.append(
            f"<blockquote>🍽 Столовая: после <b>{canteen.break_number}-го урока</b> (стол №{canteen.table_number})</blockquote>"
        )
    for d in range(5):
        bells = (bells_by_day.get(d) if bells_by_day else None) or get_day_bells(d)
        day_lessons = sorted([l for l in lessons if l.class_name == class_name and l.day == d], key=lambda l: l.global_slot)
        day_rows = [f"<b>{DAY_NAMES_RU[d]}</b> <i>({len(day_lessons)} ур.)</i>"]
        if not day_lessons:
            day_rows.append("— выходной / нет уроков")
        else:
            for les in day_lessons:
                day_rows.extend(_format_lesson_lines(les, shift, d, bells))
        blocks.append("<blockquote expandable>" + "\n".join(day_rows) + "</blockquote>")
    return "\n\n".join(blocks)


def format_teacher_day(
    teacher_name: str,
    day: int,
    lessons: list[ScheduledLesson],
    bells_map: dict[int, BellSlot],
    *,
    date_label: str | None = None,
) -> str:
    day_title = f"{DAY_NAMES_RU[day]}" + (f" · <code>{_esc(date_label)}</code>" if date_label else "")
    blocks: list[str] = [f"👩‍🏫 <b>Расписание: {_esc(teacher_name)}</b>\n📅 {day_title}"]
    t_lessons = sorted(
        [l for l in lessons if l.teacher_1 == teacher_name or l.teacher_2 == teacher_name],
        key=lambda l: l.global_slot,
    )
    if not t_lessons:
        blocks.append("<blockquote>Уроков нет (методический / свободный день).</blockquote>")
        return "\n\n".join(blocks)

    rows: list[str] = []
    for les in t_lessons:
        shift = get_shift_for_grade(parse_grade_from_class_name(les.class_name))
        local_num = global_to_shift_lesson(les.global_slot, shift)
        t_range = _esc(_time_chip(les.global_slot, day, bells_map))
        room = _esc(les.room_1 if les.teacher_1 == teacher_name else (les.room_2 or les.room_1))
        subj = les.subject if les.teacher_1 == teacher_name else (les.subject_2 or les.subject)
        icon = _subject_icon(subj)
        grp = " <i>(1 гр.)</i>" if les.is_split and les.teacher_1 == teacher_name else (" <i>(2 гр.)</i>" if les.is_split else "")
        badge = "  ⚠️" if les.is_substituted else ""
        rows.append(
            f"<b>{local_num}.</b> <code>{t_range}</code> <code>{shift} см.</code>  "
            f"<code>{_esc(les.class_name)}</code> · {icon} <b>{_esc(subj)}</b>{grp} · каб. <code>{room}</code>{badge}"
        )
    blocks.append("<blockquote>" + "\n".join(rows) + "</blockquote>")
    return "\n\n".join(blocks)


def format_teacher_week(
    teacher_name: str,
    lessons: list[ScheduledLesson],
    bells_by_day: dict[int, dict[int, BellSlot]] | None = None,
) -> str:
    blocks: list[str] = [f"🗓 <b>Недельная нагрузка: {_esc(teacher_name)}</b>"]
    total = 0
    for d in range(5):
        bells = (bells_by_day.get(d) if bells_by_day else None) or get_day_bells(d)
        day_lessons = sorted(
            [l for l in lessons if l.day == d and (l.teacher_1 == teacher_name or l.teacher_2 == teacher_name)],
            key=lambda l: l.global_slot,
        )
        total += len(day_lessons)
        rows = [f"<b>{DAY_NAMES_RU[d]}</b> <i>({len(day_lessons)} ур.)</i>"]
        if not day_lessons:
            rows.append("— методический / свободный день")
        for les in day_lessons:
            shift = get_shift_for_grade(parse_grade_from_class_name(les.class_name))
            local_num = global_to_shift_lesson(les.global_slot, shift)
            t_range = _esc(_time_chip(les.global_slot, d, bells))
            room = _esc(les.room_1 if les.teacher_1 == teacher_name else (les.room_2 or les.room_1))
            subj = les.subject if les.teacher_1 == teacher_name else (les.subject_2 or les.subject)
            rows.append(
                f"<b>{local_num}.</b> <code>{t_range}</code> <code>{shift} см.</code>  "
                f"<code>{_esc(les.class_name)}</code> · {_subject_icon(subj)} {_esc(subj)} · каб. <code>{room}</code>"
            )
        blocks.append("<blockquote expandable>" + "\n".join(rows) + "</blockquote>")
    blocks.append(f"📊 Всего часов в неделю: <b>{total}</b>")
    return "\n\n".join(blocks)


def format_room_day(room_number: str, day: int, lessons: list[ScheduledLesson], bells_map: dict[int, BellSlot]) -> str:
    blocks: list[str] = [f"🚪 <b>Занятость кабинета <code>{_esc(room_number)}</code></b>\n📅 {DAY_NAMES_RU[day]}"]
    r_lessons = sorted(
        [l for l in lessons if l.room_1 == room_number or l.room_2 == room_number],
        key=lambda l: l.global_slot,
    )
    if not r_lessons:
        blocks.append("<blockquote>Кабинет свободен весь день.</blockquote>")
        return "\n\n".join(blocks)

    rows: list[str] = []
    for les in r_lessons:
        shift = get_shift_for_grade(parse_grade_from_class_name(les.class_name))
        local_num = global_to_shift_lesson(les.global_slot, shift)
        t_range = _esc(_time_chip(les.global_slot, day, bells_map))
        teacher = les.teacher_1 if les.room_1 == room_number else (les.teacher_2 or les.teacher_1)
        subj = les.subject if les.room_1 == room_number else (les.subject_2 or les.subject)
        rows.append(
            f"<b>{local_num}.</b> <code>{t_range}</code> <code>{shift} см.</code>  "
            f"<code>{_esc(les.class_name)}</code> · {_subject_icon(subj)} <b>{_esc(subj)}</b> (<i>{_esc(teacher)}</i>)"
        )
    blocks.append("<blockquote>" + "\n".join(rows) + "</blockquote>")
    return "\n\n".join(blocks)


def format_canteen_text(assignments: list[CanteenAssignment]) -> str:
    if not assignments:
        return "<blockquote>🍽 График столовой еще не сформирован. Сначала сгенерируйте расписание.</blockquote>"
    blocks = ["🍽 <b>График питания в столовой</b>\n<i>От младших к старшим (1 см.: 2–4 пер., 2 см.: 1–3 пер.)</i>"]
    for shift in (1, 2):
        rows = [f"<b>{shift}-я смена</b>"]
        breaks = (2, 3, 4) if shift == 1 else (1, 2, 3)
        for brk in breaks:
            items = [a for a in assignments if a.shift == shift and a.break_number == brk]
            if items:
                cls_list = ", ".join(f"<code>{_esc(a.class_name)}</code> (ст.{a.table_number})" for a in items)
                rows.append(f"• <b>{brk}-я перемена:</b> {cls_list}")
        blocks.append("<blockquote>" + "\n".join(rows) + "</blockquote>")
    return "\n\n".join(blocks)


def format_bells_text(
    day: int = 1,
    shortened: ShortenedDayConfig | None = None,
    bells_map: dict[int, BellSlot] | None = None,
) -> str:
    if shortened:
        bells = (
            bells_map
            if bells_map is not None
            else get_day_bells(day, shortened.lesson_minutes, shortened.break_minutes, shortened.max_lessons)
        )
        s1_lines = [
            f"{s.shift1_lesson} ур. │ {s.time_range}"
            for s in sorted(bells.values(), key=lambda b: b.global_slot)
            if s.shift1_lesson is not None
        ]
        s2_lines = [
            f"{s.shift2_lesson} ур. │ {s.time_range}"
            for s in sorted(bells.values(), key=lambda b: b.global_slot)
            if s.shift2_lesson is not None
        ]
        return "\n\n".join([
            f"🔔 <b>Сокращенные звонки</b> (<code>{_esc(shortened.date_str)}</code>)\n"
            f"<i>Уроки по {shortened.lesson_minutes} мин · не более {shortened.max_lessons} уроков</i>",
            "<blockquote><b>1 смена</b>\n<pre>" + "\n".join(s1_lines) + "</pre></blockquote>",
            "<blockquote><b>2 смена</b>\n<pre>" + "\n".join(s2_lines) + "</pre></blockquote>",
        ])

    bells = bells_map if bells_map is not None else get_day_bells(day)
    title = "Понедельник (с ВД)" if day == 0 else "Вторник–Пятница"
    s1_lines: list[str] = []
    for s in sorted(bells.values(), key=lambda b: b.global_slot):
        if s.shift1_lesson is not None:
            mark = " 🍽" if s.shift1_lesson in (2, 3, 4) else ""
            note = f"  ({s.note})" if s.note else ""
            s1_lines.append(f"{s.shift1_lesson} ур. │ {s.time_range}{mark}{note}")

    s2_lines: list[str] = []
    for s in sorted(bells.values(), key=lambda b: b.global_slot):
        if s.shift2_lesson is not None:
            lbl = "0 ур." if s.shift2_lesson == 0 else f"{s.shift2_lesson} ур."
            mark = " 🍽" if s.shift2_lesson in (1, 2, 3) else ""
            note = f"  ({s.note})" if s.note else ""
            s2_lines.append(f"{lbl} │ {s.time_range}{mark}{note}")

    return "\n\n".join([
        f"🔔 <b>Расписание звонков ({title})</b>\n<i>🍽 — перемены питания столовой</i>",
        "<blockquote><b>1 смена (5, 9, 10, 11 кл.)</b>\n<pre>" + _esc("\n".join(s1_lines)) + "</pre></blockquote>",
        "<blockquote><b>2 смена (6, 7, 8 кл.)</b>\n<pre>" + _esc("\n".join(s2_lines)) + "</pre></blockquote>",
    ])


def format_substitutions_text(date_str: str, overrides: list[DailyOverride], absent_teachers: list[str]) -> str:
    blocks = [f"📋 <b>Лист замен и изменений на <code>{_esc(date_str)}</code></b>"]
    if absent_teachers:
        abs_chips = ", ".join(f"<i>{_esc(t)}</i>" for t in absent_teachers)
        blocks.append(f"<blockquote>🤒 <b>Отсутствуют:</b> {abs_chips}</blockquote>")
    if not overrides:
        blocks.append("<blockquote>Изменений на этот день пока нет.</blockquote>")
        return "\n\n".join(blocks)

    by_class: dict[str, list[DailyOverride]] = defaultdict(list)
    for ov in overrides:
        by_class[ov.class_name].append(ov)

    for cls_name in sorted(by_class):
        shift = get_shift_for_grade(parse_grade_from_class_name(cls_name))
        rows = [f"<b>Класс <code>{_esc(cls_name)}</code></b> <i>({shift} смена)</i>"]
        for ov in sorted(by_class[cls_name], key=lambda o: o.global_slot):
            local_slot = ov.global_slot if shift == 1 else (ov.global_slot - 7)
            subj = _esc(_format_subject_pair(ov.subject, ov.subject_2, ov.is_split) or "Урок")
            reason = _esc(ov.reason)
            if ov.action == "cancel":
                grp_lbl = f" ({ov.cancelled_group} гр.)" if ov.cancelled_group in (1, 2) else ""
                rows.append(f"❌ <b>{local_slot} ур.{grp_lbl}</b> — <s>{subj}</s> <i>(отменён: {reason})</i>")
            elif ov.action == "move_out":
                rows.append(f"↕️ <b>{local_slot} ур.</b> — <s>{subj}</s> <i>(перенесён: {reason})</i>")
            elif ov.action == "move_in":
                rows.append(
                    f"⬆️ <b>{local_slot} ур.</b> — <b>{subj}</b> · <i>{_esc(ov.new_teacher_1)}</i> · "
                    f"каб. <code>{_esc(ov.new_room_1)}</code> <i>({reason})</i>"
                )
            elif ov.action == "replace":
                if ov.is_split and ov.new_teacher_2:
                    rows.append(
                        f"🔄 <b>{local_slot} ур.</b> — <b>{subj}</b>: "
                        f"<i>{_esc(ov.new_teacher_1)}</i> (<code>{_esc(ov.new_room_1)}</code>) / "
                        f"<i>{_esc(ov.new_teacher_2)}</i> (<code>{_esc(ov.new_room_2)}</code>) <i>({reason})</i>"
                    )
                else:
                    rows.append(
                        f"🔄 <b>{local_slot} ур.</b> — <b>{subj}</b> · <i>{_esc(ov.new_teacher_1)}</i> · "
                        f"каб. <code>{_esc(ov.new_room_1)}</code> <i>({reason})</i>"
                    )
        blocks.append("<blockquote>" + "\n".join(rows) + "</blockquote>")
    return "\n\n".join(blocks)


def format_parallel_day(
    grade: int,
    day: int,
    lessons: list[ScheduledLesson],
    bells_map: dict[int, BellSlot],
    classes: list[SchoolClass],
    *,
    date_label: str | None = None,
) -> str:
    """Format whole-parallel timetable for one day (with collapsible blockquotes per class)."""
    shift = get_shift_for_grade(grade)
    day_title = f"{DAY_NAMES_RU[day]}" + (f" · <code>{_esc(date_label)}</code>" if date_label else "")
    grade_classes = sorted([c for c in classes if c.grade == grade], key=lambda c: c.name)
    blocks: list[str] = [f"🏫 <b>Параллель {grade} классов</b>  <i>({shift} смена)</i>\n📅 {day_title}"]
    if not grade_classes:
        blocks.append("<blockquote>В этой параллели нет классов.</blockquote>")
        return "\n\n".join(blocks)

    for cls in grade_classes:
        c_lessons = sorted(
            [l for l in lessons if l.class_name == cls.name and l.day == day],
            key=lambda l: l.global_slot,
        )
        rows = [f"<b>Класс <code>{_esc(cls.name)}</code></b> <i>({len(c_lessons)} ур.)</i>"]
        if not c_lessons:
            rows.append("— уроков нет")
        for les in c_lessons:
            local_num = global_to_shift_lesson(les.global_slot, shift)
            b = bells_map.get(les.global_slot)
            t_str = _esc(b.time_range) if b else ""
            room = (
                f"{les.room_1}/{les.room_2}"
                if (les.is_split and les.room_2 and les.room_2 != les.room_1)
                else les.room_1
            )
            teacher = (
                f"{les.teacher_1.split()[0]} / {les.teacher_2.split()[0]}"
                if (les.is_split and les.teacher_2)
                else les.teacher_1
            )
            badge = (
                f"  ⚠️ <i>{_esc(les.substitution_note)}</i>"
                if les.is_substituted and les.substitution_note
                else ("  ⚠️" if les.is_substituted else "")
            )
            subj = _esc(_format_subject_pair(les.subject, les.subject_2, les.is_split))
            rows.append(
                f"<b>{local_num}.</b> <code>{t_str}</code>  <b>{subj}</b> · "
                f"<i>{_esc(teacher)}</i> · каб. <code>{_esc(room)}</code>{badge}"
            )
        blocks.append("<blockquote expandable>" + "\n".join(rows) + "</blockquote>")
    return "\n\n".join(blocks)
