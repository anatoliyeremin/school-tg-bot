from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import io
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import registerFontFamily
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from src.domain.bells import BellSlot, get_day_bells, global_to_shift_lesson
from src.domain.constants import DAY_NAMES_RU, SHIFT_1_SLOTS, SHIFT_2_SLOTS
from src.domain.models import DailyOverride, ScheduledLesson, SchoolClass, ShortenedDayConfig
from src.services.schedule_view import _format_subject_pair, date_to_weekday

_FONT_REGULAR = "SchoolSans"
_FONT_BOLD = "SchoolSansBold"

_FONT_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    ("/Library/Fonts/Arial.ttf", "/Library/Fonts/Arial Bold.ttf"),
    ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/TTF/DejaVuSans.ttf", "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"),
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
)

_ACCENT_RED = colors.HexColor("#B91C1C")
_ACCENT_DARK_RED = colors.HexColor("#7F1D1D")
_SOFT_RED_BG = colors.HexColor("#FEE2E2")
_HEADER_SUB_BG = colors.HexColor("#FEF2F2")
_VD_BG = colors.HexColor("#FEF3C7")
_SPLIT_BG = colors.HexColor("#EFF6FF")
_ALT_ROW_BG = colors.HexColor("#F8FAFC")
_GRID_GRAY = colors.HexColor("#CBD5E1")
_TEXT_DARK = colors.HexColor("#111827")
_TEXT_MUTED = colors.HexColor("#4B5563")


def _ensure_cyrillic_fonts() -> tuple[str, str]:
    registered = set(pdfmetrics.getRegisteredFontNames())
    if _FONT_REGULAR in registered and _FONT_BOLD in registered:
        return _FONT_REGULAR, _FONT_BOLD

    for reg_path, bold_path in _FONT_CANDIDATES:
        reg_p = Path(reg_path)
        bold_p = Path(bold_path)
        if reg_p.is_file():
            pdfmetrics.registerFont(TTFont(_FONT_REGULAR, str(reg_p)))
            pdfmetrics.registerFont(TTFont(_FONT_BOLD, str(bold_p if bold_p.is_file() else reg_p)))
            registerFontFamily(_FONT_REGULAR, normal=_FONT_REGULAR, bold=_FONT_BOLD)
            return _FONT_REGULAR, _FONT_BOLD

    return "Helvetica", "Helvetica-Bold"


def _build_styles(font_reg: str, font_bold: str) -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()["Normal"]
    return {
        "title": ParagraphStyle(
            "PdfTitle",
            parent=base,
            fontName=font_bold,
            fontSize=12,
            leading=14,
            textColor=_ACCENT_DARK_RED,
            spaceAfter=3,
        ),
        "subtitle": ParagraphStyle(
            "PdfSubtitle",
            parent=base,
            fontName=font_reg,
            fontSize=8.5,
            leading=11,
            textColor=_TEXT_MUTED,
            spaceAfter=5,
        ),
        "day_title": ParagraphStyle(
            "PdfDayTitle",
            parent=base,
            fontName=font_bold,
            fontSize=9.5,
            leading=12,
            textColor=_ACCENT_RED,
            spaceBefore=4,
            spaceAfter=2,
        ),
        "th": ParagraphStyle(
            "PdfTh",
            parent=base,
            fontName=font_bold,
            fontSize=7.5,
            leading=9,
            textColor=colors.white,
            alignment=1,
        ),
        "slot": ParagraphStyle(
            "PdfSlot",
            parent=base,
            fontName=font_bold,
            fontSize=7,
            leading=8.5,
            textColor=_TEXT_DARK,
            alignment=1,
        ),
        "bell": ParagraphStyle(
            "PdfBell",
            parent=base,
            fontName=font_reg,
            fontSize=6.5,
            leading=8,
            textColor=_TEXT_MUTED,
            alignment=1,
        ),
        "cell": ParagraphStyle(
            "PdfCell",
            parent=base,
            fontName=font_reg,
            fontSize=6.8,
            leading=8.3,
            textColor=_TEXT_DARK,
        ),
        "cell_single": ParagraphStyle(
            "PdfCellSingle",
            parent=base,
            fontName=font_reg,
            fontSize=8,
            leading=10,
            textColor=_TEXT_DARK,
        ),
        "summary": ParagraphStyle(
            "PdfSummary",
            parent=base,
            fontName=font_reg,
            fontSize=8,
            leading=10.5,
            textColor=_TEXT_DARK,
            spaceAfter=4,
        ),
    }


def _is_vd_subject(subject: str) -> bool:
    low = (subject or "").lower()
    return "разговоры" in low or "горизонт" in low or "вд" in low


def _format_room_pair(les: ScheduledLesson) -> str:
    r1 = (les.room_1 or "").strip()
    r2 = (les.room_2 or "").strip()
    if les.is_split and r2 and r2 != r1:
        return f"{r1}/{r2}" if r1 else r2
    return r1


def _lesson_paragraph(
    les: ScheduledLesson,
    style: ParagraphStyle,
    *,
    show_teachers: bool = False,
    highlight_change: bool = False,
) -> Paragraph:
    subj_txt = escape(_format_subject_pair(les.subject, les.subject_2, les.is_split))
    room_txt = escape(_format_room_pair(les))
    parts = [f"<b>{subj_txt}</b>"]
    if les.is_split:
        parts.append("<font color='#1D4ED8'>[2 гр.]</font>")
    if room_txt:
        parts.append(f"<br/><font color='#4B5563'>каб. {room_txt}</font>")
    if show_teachers:
        t_pair = f"{les.teacher_1} / {les.teacher_2}" if (les.is_split and les.teacher_2) else les.teacher_1
        if t_pair:
            parts.append(f"<br/><font color='#4B5563'>{escape(t_pair)}</font>")
    if highlight_change or les.is_substituted:
        note = escape(les.substitution_note or "Замена")
        parts.append(f"<br/><font color='#991B1B'><b>[{note}]</b></font>")
    return Paragraph(" ".join(parts), style)


def _chunk_list(items: list[SchoolClass], chunk_size: int = 8) -> list[list[SchoolClass]]:
    return [items[i : i + chunk_size] for i in range(0, len(items), chunk_size)]


def _slots_for_shift(shift: int, lessons: list[ScheduledLesson]) -> list[int]:
    base = list(SHIFT_1_SLOTS if shift == 1 else SHIFT_2_SLOTS)
    if shift == 2:
        has_zero = any(l.global_slot == 7 for l in lessons)
        if not has_zero:
            return [s for s in base if s != 7]
    return base


def _base_table_style() -> list[tuple]:
    return [
        ("BACKGROUND", (0, 0), (-1, 0), _ACCENT_RED),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.45, _GRID_GRAY),
        ("BOX", (0, 0), (-1, -1), 0.9, _ACCENT_DARK_RED),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
    ]


def _render_single_class_pdf(
    story: list,
    cls: SchoolClass,
    lessons: list[ScheduledLesson],
    bells_by_day: dict[int, dict[int, BellSlot]],
    styles: dict[str, ParagraphStyle],
    school_title: str,
) -> None:
    story.append(Paragraph(escape(school_title), styles["title"]))
    story.append(
        Paragraph(
            f"Расписание уроков — класс <b>{escape(cls.name)}</b> ({cls.shift}-я смена)",
            styles["subtitle"],
        )
    )
    cls_lessons = [l for l in lessons if l.class_name == cls.name]
    grid: dict[tuple[int, int], ScheduledLesson] = {(l.day, l.global_slot): l for l in cls_lessons}
    slots = _slots_for_shift(cls.shift, cls_lessons)
    ref_bells = bells_by_day.get(1) or get_day_bells(1)

    header = [Paragraph("Ур.", styles["th"]), Paragraph("Звонок", styles["th"])] + [
        Paragraph(DAY_NAMES_RU[d], styles["th"]) for d in range(5)
    ]
    rows: list[list] = [header]
    style_cmds = _base_table_style()

    for r_idx, g_slot in enumerate(slots, start=1):
        local_num = global_to_shift_lesson(g_slot, cls.shift)
        bs = ref_bells.get(g_slot)
        time_lbl = bs.time_range if bs else f"Слот {g_slot}"
        row: list = [
            Paragraph(str(local_num), styles["slot"]),
            Paragraph(escape(time_lbl), styles["bell"]),
        ]
        if r_idx % 2 == 0:
            style_cmds.append(("BACKGROUND", (0, r_idx), (-1, r_idx), _ALT_ROW_BG))
        for d in range(5):
            les = grid.get((d, g_slot))
            if les is None:
                row.append(Paragraph("—", styles["bell"]))
            else:
                row.append(_lesson_paragraph(les, styles["cell_single"], show_teachers=True))
                if _is_vd_subject(les.subject):
                    style_cmds.append(("BACKGROUND", (d + 2, r_idx), (d + 2, r_idx), _VD_BG))
                elif les.is_split:
                    style_cmds.append(("BACKGROUND", (d + 2, r_idx), (d + 2, r_idx), _SPLIT_BG))
        rows.append(row)

    usable_w = landscape(A4)[0] - 36
    day_col_w = (usable_w - 28 - 68) / 5.0
    tbl = Table(rows, colWidths=[28, 68] + [day_col_w] * 5, repeatRows=1)
    tbl.setStyle(TableStyle(style_cmds))
    story.append(tbl)


def export_schedule_pdf(
    lessons: list[ScheduledLesson],
    classes: list[SchoolClass],
    bells: dict[int, BellSlot] | None = None,
    *,
    shift: int | None = None,
    class_name: str | None = None,
    school_title: str = "МБОУ «СОШ № 1 им. Ю.Г. Созонова»",
) -> bytes:
    """Export weekly school or single-class timetable to landscape A4 PDF bytes."""
    font_reg, font_bold = _ensure_cyrillic_fonts()
    styles = _build_styles(font_reg, font_bold)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        leftMargin=18,
        rightMargin=18,
        topMargin=16,
        bottomMargin=16,
        title=f"Расписание — {school_title}",
    )

    sorted_classes = sorted(classes, key=lambda c: (c.grade, c.name))
    bells_by_day = {d: (bells if bells is not None else get_day_bells(d)) for d in range(5)}
    story: list = []

    if class_name is not None:
        target_cls = next((c for c in sorted_classes if c.name == class_name), None)
        if target_cls is None:
            story.append(Paragraph(escape(school_title), styles["title"]))
            story.append(Paragraph(f"Класс «{escape(class_name)}» не найден.", styles["summary"]))
        else:
            _render_single_class_pdf(story, target_cls, lessons, bells_by_day, styles, school_title)
        doc.build(story)
        return buf.getvalue()

    shifts = [shift] if shift in (1, 2) else [1, 2]
    grid: dict[tuple[int, str, int], ScheduledLesson] = {
        (l.day, l.class_name, l.global_slot): l for l in lessons
    }
    usable_w = landscape(A4)[0] - 36
    first_page = True

    for sh in shifts:
        sh_classes = [c for c in sorted_classes if c.shift == sh]
        if not sh_classes:
            continue
        sh_lessons = [l for l in lessons if any(c.name == l.class_name for c in sh_classes)]
        slots = _slots_for_shift(sh, sh_lessons)
        chunks = _chunk_list(sh_classes, 8)

        for chunk_idx, chunk in enumerate(chunks, start=1):
            if not first_page:
                story.append(PageBreak())
            first_page = False

            cls_range = f"{chunk[0].name}–{chunk[-1].name}" if len(chunk) > 1 else chunk[0].name
            story.append(Paragraph(escape(school_title), styles["title"]))
            story.append(
                Paragraph(
                    f"Основная сетка расписания · <b>{sh}-я смена</b> · классы {escape(cls_range)} "
                    f"(лист {chunk_idx}/{len(chunks)})",
                    styles["subtitle"],
                )
            )

            col_w = (usable_w - 24 - 56) / len(chunk)
            col_widths = [24, 56] + [col_w] * len(chunk)

            for d in range(5):
                day_bells = bells_by_day[d]
                header = [Paragraph("Ур.", styles["th"]), Paragraph("Звонок", styles["th"])] + [
                    Paragraph(escape(c.name), styles["th"]) for c in chunk
                ]
                rows: list[list] = [header]
                style_cmds = _base_table_style()

                for r_idx, g_slot in enumerate(slots, start=1):
                    local_num = global_to_shift_lesson(g_slot, sh)
                    bs = day_bells.get(g_slot)
                    time_lbl = bs.time_range if bs else f"Слот {g_slot}"
                    row: list = [
                        Paragraph(str(local_num), styles["slot"]),
                        Paragraph(escape(time_lbl), styles["bell"]),
                    ]
                    if r_idx % 2 == 0:
                        style_cmds.append(("BACKGROUND", (0, r_idx), (-1, r_idx), _ALT_ROW_BG))

                    for c_idx, cls in enumerate(chunk, start=2):
                        les = grid.get((d, cls.name, g_slot))
                        if les is None:
                            row.append(Paragraph("—", styles["bell"]))
                        else:
                            row.append(_lesson_paragraph(les, styles["cell"]))
                            if _is_vd_subject(les.subject):
                                style_cmds.append(("BACKGROUND", (c_idx, r_idx), (c_idx, r_idx), _VD_BG))
                            elif les.is_split:
                                style_cmds.append(("BACKGROUND", (c_idx, r_idx), (c_idx, r_idx), _SPLIT_BG))
                    rows.append(row)

                tbl = Table(rows, colWidths=col_widths, repeatRows=1)
                tbl.setStyle(TableStyle(style_cmds))
                story.append(KeepTogether([Paragraph(DAY_NAMES_RU[d], styles["day_title"]), tbl, Spacer(1, 5)]))

    if not story:
        story.append(Paragraph(escape(school_title), styles["title"]))
        story.append(Paragraph("Нет данных расписания для формирования PDF.", styles["summary"]))

    doc.build(story)
    return buf.getvalue()


def _day_label_ru(date_str: str) -> str:
    try:
        wd = date_to_weekday(date_str)
        return DAY_NAMES_RU[wd]
    except ValueError:
        try:
            wd_raw = datetime.strptime(date_str.strip(), "%Y-%m-%d").weekday()
            names = ("Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье")
            return names[wd_raw]
        except ValueError:
            return ""


def _format_override_summary(ov: DailyOverride) -> str:
    if ov.action == "cancel":
        grp = f" (гр. {ov.cancelled_group})" if ov.cancelled_group in (1, 2) else ""
        reason = f" — {ov.reason}" if ov.reason else ""
        return f"{ov.class_name} сл.{ov.global_slot}: отмена{grp}{reason}"
    if ov.action == "move_out":
        return f"{ov.class_name} сл.{ov.global_slot}: перенос с позиции"
    if ov.action == "move_in":
        orig = f" (с сл.{ov.original_slot})" if ov.original_slot else ""
        return f"{ov.class_name} сл.{ov.global_slot}: перенос {ov.subject or ''}{orig}".strip()
    t_lbl = ov.new_teacher_1 or ""
    if ov.is_split and ov.new_teacher_2:
        t_lbl = f"{t_lbl}/{ov.new_teacher_2}"
    subj = _format_subject_pair(ov.subject, ov.subject_2, ov.is_split)
    return f"{ov.class_name} сл.{ov.global_slot}: замена {subj} ({t_lbl})".strip()


def export_day_schedule_pdf(
    date_str: str,
    lessons: list[ScheduledLesson],
    overrides: list[DailyOverride],
    classes: list[SchoolClass],
    bells: dict[int, BellSlot],
    absent_teachers: list[str] | set[str],
    shortened: ShortenedDayConfig | None,
    *,
    school_title: str = "МБОУ «СОШ № 1 им. Ю.Г. Созонова»",
) -> bytes:
    """Export effective daily schedule with overrides, absent teachers, and shortened bells to PDF bytes."""
    font_reg, font_bold = _ensure_cyrillic_fonts()
    styles = _build_styles(font_reg, font_bold)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        leftMargin=18,
        rightMargin=18,
        topMargin=16,
        bottomMargin=16,
        title=f"Оперативное расписание на {date_str}",
    )

    story: list = []
    wd_name = _day_label_ru(date_str)
    wd_part = f" ({wd_name})" if wd_name else ""
    story.append(Paragraph(escape(school_title), styles["title"]))
    story.append(
        Paragraph(
            f"Оперативное расписание на <b>{escape(date_str)}{escape(wd_part)}</b>",
            styles["subtitle"],
        )
    )

    summary_lines: list[str] = []
    if shortened is not None:
        summary_lines.append(
            f"<b>Сокращённый день:</b> урок {shortened.lesson_minutes} мин, "
            f"перемена {shortened.break_minutes} мин, до {shortened.max_lessons} ур."
        )
    absent_sorted = sorted({t for t in absent_teachers if t})
    if absent_sorted:
        summary_lines.append(f"<b>Отсутствуют учителя ({len(absent_sorted)}):</b> {escape(', '.join(absent_sorted))}")
    if overrides:
        items_txt = "; ".join(escape(_format_override_summary(ov)) for ov in overrides[:16])
        more = f" … (+ ещё {len(overrides) - 16})" if len(overrides) > 16 else ""
        summary_lines.append(f"<b>Изменения дня ({len(overrides)}):</b> {items_txt}{more}")
    else:
        summary_lines.append("<b>Изменения дня:</b> без замен и отмен.")

    summary_box = Table(
        [[Paragraph("<br/>".join(summary_lines), styles["summary"])]],
        colWidths=[landscape(A4)[0] - 36],
    )
    summary_box.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), _HEADER_SUB_BG),
                ("BOX", (0, 0), (-1, -1), 0.7, _ACCENT_RED),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(summary_box)
    story.append(Spacer(1, 6))

    override_slots = {(ov.class_name, ov.global_slot) for ov in overrides if ov.action in ("replace", "move_in")}
    grid: dict[tuple[str, int], ScheduledLesson] = {(l.class_name, l.global_slot): l for l in lessons}
    sorted_classes = sorted(classes, key=lambda c: (c.grade, c.name))
    usable_w = landscape(A4)[0] - 36
    has_tables = False

    for sh in (1, 2):
        sh_classes = [c for c in sorted_classes if c.shift == sh]
        if not sh_classes:
            continue
        sh_lessons = [l for l in lessons if any(c.name == l.class_name for c in sh_classes)]
        if shortened is not None:
            slots = [s for s in (SHIFT_1_SLOTS if sh == 1 else SHIFT_2_SLOTS) if s in bells]
            if not slots:
                slots = _slots_for_shift(sh, sh_lessons)
        else:
            slots = _slots_for_shift(sh, sh_lessons)

        chunks = _chunk_list(sh_classes, 8)
        for chunk_idx, chunk in enumerate(chunks, start=1):
            if has_tables:
                story.append(PageBreak())
            has_tables = True

            cls_range = f"{chunk[0].name}–{chunk[-1].name}" if len(chunk) > 1 else chunk[0].name
            story.append(
                Paragraph(
                    f"{sh}-я смена · классы {escape(cls_range)} (лист {chunk_idx}/{len(chunks)})",
                    styles["day_title"],
                )
            )
            col_w = (usable_w - 24 - 58) / len(chunk)
            col_widths = [24, 58] + [col_w] * len(chunk)

            header = [Paragraph("Ур.", styles["th"]), Paragraph("Звонок", styles["th"])] + [
                Paragraph(escape(c.name), styles["th"]) for c in chunk
            ]
            rows: list[list] = [header]
            style_cmds = _base_table_style()

            for r_idx, g_slot in enumerate(slots, start=1):
                local_num = global_to_shift_lesson(g_slot, sh)
                bs = bells.get(g_slot)
                time_lbl = bs.time_range if bs else f"Слот {g_slot}"
                row: list = [
                    Paragraph(str(local_num), styles["slot"]),
                    Paragraph(escape(time_lbl), styles["bell"]),
                ]
                if r_idx % 2 == 0:
                    style_cmds.append(("BACKGROUND", (0, r_idx), (-1, r_idx), _ALT_ROW_BG))

                for c_idx, cls in enumerate(chunk, start=2):
                    les = grid.get((cls.name, g_slot))
                    if les is None:
                        row.append(Paragraph("—", styles["bell"]))
                    else:
                        changed = les.is_substituted or (cls.name, g_slot) in override_slots
                        row.append(
                            _lesson_paragraph(
                                les,
                                styles["cell"],
                                show_teachers=True,
                                highlight_change=changed,
                            )
                        )
                        if changed:
                            style_cmds.append(("BACKGROUND", (c_idx, r_idx), (c_idx, r_idx), _SOFT_RED_BG))
                        elif _is_vd_subject(les.subject):
                            style_cmds.append(("BACKGROUND", (c_idx, r_idx), (c_idx, r_idx), _VD_BG))
                        elif les.is_split:
                            style_cmds.append(("BACKGROUND", (c_idx, r_idx), (c_idx, r_idx), _SPLIT_BG))
                rows.append(row)

            tbl = Table(rows, colWidths=col_widths, repeatRows=1)
            tbl.setStyle(TableStyle(style_cmds))
            story.append(tbl)

    if not has_tables:
        story.append(Paragraph("Нет уроков для отображения.", styles["summary"]))

    doc.build(story)
    return buf.getvalue()
