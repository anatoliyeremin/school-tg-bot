from __future__ import annotations

import re

# Immutable shift axiom: (5, 9, 10, 11) -> 1st shift, (6, 7, 8) -> 2nd shift
SHIFT_1_GRADES: frozenset[int] = frozenset({5, 9, 10, 11})
SHIFT_2_GRADES: frozenset[int] = frozenset({6, 7, 8})
ALL_GRADES: tuple[int, ...] = (5, 6, 7, 8, 9, 10, 11)

# Global bell grid has 13 slots per day:
# 1..8 are 1st shift (08:00..14:40), 7..13 are 2nd shift (13:00..18:55; slot 8 = 14:00 is preferred start)
MAX_GLOBAL_SLOTS: int = 13
SHIFT_1_SLOTS: tuple[int, ...] = (1, 2, 3, 4, 5, 6, 7, 8)
SHIFT_2_SLOTS: tuple[int, ...] = (7, 8, 9, 10, 11, 12, 13)
SHIFT_2_PREFERRED_START_SLOT: int = 8

# Daily lesson caps per grade
MAX_DAILY_LESSONS: dict[int, int] = {
    5: 6,
    6: 6,
    7: 7,
    8: 7,
    9: 7,
    10: 8,
    11: 8,
}

DAY_NAMES_RU: tuple[str, ...] = (
    "Понедельник",
    "Вторник",
    "Среда",
    "Четверг",
    "Пятница",
)

DAY_SHORT_RU: tuple[str, ...] = ("Пн", "Вт", "Ср", "Чт", "Пт")

DEFAULT_CANTEEN_TABLES: int = 8

ROOM_TYPES: tuple[str, ...] = (
    "general",
    "gym",
    "chemistry",
    "physics",
    "informatics",
    "technology",
    "foreign_lang",
    "music",
    "art",
    "biology",
    "obzr",
)

ROOM_TYPE_LABELS_RU: dict[str, str] = {
    "general": "Обычный",
    "gym": "Спортзал",
    "chemistry": "Химия",
    "physics": "Физика",
    "informatics": "Информатика",
    "technology": "Труд (технология)",
    "foreign_lang": "Иностранный язык",
    "music": "Музыка / искусство",
    "art": "ИЗО",
    "biology": "Биология",
    "obzr": "ОБЗР",
}

# Subjects requiring specialized rooms (hard constraint)
SPECIALIZED_SUBJECT_ROOM_TYPE: dict[str, str] = {
    "Ф/К": "gym",
    "Физкультура": "gym",
    "Физическая культура": "gym",
    "Химия": "chemistry",
    "Физика": "physics",
    "Информ.": "informatics",
    "Информатика": "informatics",
    "Программ.": "informatics",
    "Программирование": "informatics",
    "Труд(техн)": "technology",
    "Труд": "technology",
    "Технология": "technology",
}

# Soft/optional SanPiN hard subjects (recommended at shift-relative lessons 2..4)
SANPIN_HARD_SUBJECTS: frozenset[str] = frozenset({
    "Матем.",
    "Математика",
    "Мат(алг)",
    "Мат(геом)",
    "Мат(вер)",
    "Алгебра",
    "Геометрия",
    "Физика",
    "Химия",
    "Информ.",
    "Информатика",
    "Программ.",
})


def parse_grade_from_class_name(class_name: str) -> int:
    """Extract numeric grade (5..11) from class name like '5А', '10 Б', '11Г'."""
    match = re.match(r"^\s*(\d+)", class_name.strip())
    if not match:
        raise ValueError(f"Не удалось определить параллель класса: '{class_name}'")
    grade = int(match.group(1))
    if grade not in MAX_DAILY_LESSONS:
        raise ValueError(f"Недопустимая параллель {grade} для класса '{class_name}' (ожидается 5–11)")
    return grade


def get_shift_for_grade(grade: int) -> int:
    """Return immutable shift number (1 or 2) for the given grade."""
    if grade in SHIFT_1_GRADES:
        return 1
    if grade in SHIFT_2_GRADES:
        return 2
    raise ValueError(f"Неизвестная параллель {grade}: допустимы только 5–11 классы")


def get_max_daily_lessons(grade: int) -> int:
    """Return maximum allowed lessons per day for a grade."""
    if grade not in MAX_DAILY_LESSONS:
        raise ValueError(f"Неизвестная параллель {grade}: допустимы только 5–11 классы")
    return MAX_DAILY_LESSONS[grade]


def get_allowed_slots_for_shift(shift: int) -> tuple[int, ...]:
    if shift == 1:
        return SHIFT_1_SLOTS
    if shift == 2:
        return SHIFT_2_SLOTS
    raise ValueError(f"Неверный номер смены: {shift}")


def get_required_room_type(subject: str) -> str:
    """Return specialized room type if required by subject, otherwise 'general'."""
    cleaned = subject.strip()
    if cleaned in SPECIALIZED_SUBJECT_ROOM_TYPE:
        return SPECIALIZED_SUBJECT_ROOM_TYPE[cleaned]
    lower = cleaned.lower()
    if "ф/к" in lower or "физкульт" in lower or "физическ" in lower:
        return "gym"
    if "хим" in lower and "биохим" not in lower:
        return "chemistry"
    if "физик" in lower:
        return "physics"
    if "информ" in lower or "программ" in lower:
        return "informatics"
    if "труд" in lower or "техн" in lower:
        return "technology"
    if "ин.яз" in lower or "англ" in lower or "иностр" in lower:
        return "foreign_lang"
    if "музык" in lower or "искусств" in lower or "мхк" in lower:
        return "music"
    if "изо" in lower:
        return "art"
    if "биолог" in lower or "эколог" in lower or "генет" in lower:
        return "biology"
    if "обзр" in lower or "обж" in lower:
        return "obzr"
    return "general"


def is_hard_specialized_room_type(room_type: str) -> bool:
    """Only PE, Chemistry, Physics, Informatics, Technology strictly require specialized rooms."""
    return room_type in {"gym", "chemistry", "physics", "informatics", "technology"}


def is_hard_subject(subject: str) -> bool:
    cleaned = subject.strip()
    if cleaned in SANPIN_HARD_SUBJECTS:
        return True
    lower = cleaned.lower()
    return any(tok in lower for tok in ("матем", "мат(", "алгебр", "геометр", "физик", "хими", "информ", "программ"))
