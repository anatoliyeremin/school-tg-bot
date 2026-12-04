from __future__ import annotations

from html.parser import HTMLParser

from src.domain.bells import get_day_bells
from src.domain.models import CanteenAssignment, DailyOverride, ScheduledLesson, SchoolClass, ShortenedDayConfig
from src.services.schedule_view import (
    format_bells_text,
    format_canteen_text,
    format_class_day,
    format_class_week,
    format_parallel_day,
    format_room_day,
    format_substitutions_text,
    format_teacher_day,
    format_teacher_week,
    split_telegram_text,
)

_ALLOWED_TG_TAGS = {"b", "strong", "i", "em", "u", "ins", "s", "strike", "del", "code", "pre", "blockquote", "a", "tg-spoiler"}


class _TelegramHTMLValidator(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.stack: list[str] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in _ALLOWED_TG_TAGS:
            self.errors.append(f"Disallowed tag <{tag}>")
        if tag == "blockquote":
            for k, _ in attrs:
                if k != "expandable":
                    self.errors.append(f"Unexpected blockquote attr {k}")
        self.stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if not self.stack:
            self.errors.append(f"Unexpected closing </{tag}> with empty stack")
            return
        top = self.stack.pop()
        if top != tag:
            self.errors.append(f"Mismatched closing </{tag}> for <{top}>")

    def validate(self, html_text: str) -> None:
        self.feed(html_text)
        self.close()
        if self.stack:
            self.errors.append(f"Unclosed tags: {self.stack}")
        assert not self.errors, f"Invalid Telegram HTML: {self.errors}\nText:\n{html_text}"


def _assert_valid_tg_html(text: str) -> None:
    _TelegramHTMLValidator().validate(text)


def test_all_formatters_produce_valid_escaped_telegram_html() -> None:
    bells = get_day_bells(1)
    lessons = [
        ScheduledLesson(
            day=1,
            global_slot=1,
            class_name="5А",
            subject="Матем. <проф> & логика",
            teacher_1="Иванова Е.А.",
            room_1="402",
            is_substituted=True,
            substitution_note="Замена <своя>",
        ),
        ScheduledLesson(
            day=1,
            global_slot=2,
            class_name="5А",
            subject="Ин.яз.",
            teacher_1="Орлова Д.А.",
            room_1="115",
            is_split=True,
            subject_2="Ин.яз.",
            teacher_2="Андреева П.С.",
            room_2="117",
        ),
    ]
    canteen = CanteenAssignment(shift=1, break_number=2, class_name="5А", grade=5, table_number=1)
    shortened = ShortenedDayConfig(date_str="2026-12-07", lesson_minutes=30, max_lessons=4)

    outputs = [
        format_class_day("5А", 1, lessons, bells, date_label="2026-12-08", canteen=canteen, shortened=shortened),
        format_class_week("5А", lessons, canteen=canteen),
        format_teacher_day("Иванова Е.А.", 1, lessons, bells, date_label="2026-12-08"),
        format_teacher_week("Иванова Е.А.", lessons),
        format_room_day("402", 1, lessons, bells),
        format_canteen_text([canteen]),
        format_bells_text(0),
        format_bells_text(1, shortened=shortened),
        format_substitutions_text(
            "2026-12-08",
            [
                DailyOverride(
                    date_str="2026-12-08",
                    class_name="5А",
                    day=1,
                    global_slot=1,
                    action="cancel",
                    subject="Матем. <проф>",
                    reason="Болезнь & отпуск",
                ),
                DailyOverride(
                    date_str="2026-12-08",
                    class_name="5А",
                    day=1,
                    global_slot=2,
                    action="replace",
                    subject="Ин.яз.",
                    is_split=True,
                    new_teacher_1="Захарова К.И.",
                    new_room_1="209",
                    new_teacher_2="Андреева П.С.",
                    new_room_2="117",
                    reason="Замена",
                ),
            ],
            ["Иванова Е.А."],
        ),
        format_parallel_day(5, 1, lessons, bells, [SchoolClass(name="5А")], date_label="2026-12-08"),
    ]

    for out in outputs:
        _assert_valid_tg_html(out)
    assert "&lt;проф&gt;" in outputs[0]
    assert "&amp; логика" in outputs[0]
    assert "<blockquote expandable>" in outputs[1]
    assert "<s>" in outputs[8]


def test_split_telegram_text_preserves_blockquotes() -> None:
    lessons = [
        ScheduledLesson(
            day=d,
            global_slot=s,
            class_name="10А",
            subject="Длинное_Название_Предмета_Для_Теста_Разбиения",
            teacher_1="Преподаватель Имя Отчество",
            room_1="402",
        )
        for d in range(5)
        for s in range(1, 9)
    ]
    week_html = format_class_week("10А", lessons)
    chunks = split_telegram_text(week_html, limit=1200)
    assert len(chunks) >= 2
    for chunk in chunks:
        assert len(chunk) <= 1200
        _assert_valid_tg_html(chunk)
