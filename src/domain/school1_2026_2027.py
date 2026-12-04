from __future__ import annotations

from datetime import date

# Official documents of МБОУ «СОШ № 1 им. Ю. Г. Созонова» (г. Ханты-Мансийск) for 2026–2027

SCHOOL1_FULL_NAME = "МБОУ «СОШ № 1 им. Созонова Ю.Г.»"
SCHOOL1_ACADEMIC_YEAR = "2026–2027"

SCHOOL1_CALENDAR_SOURCE_DOC = (
    "Календарный учебный график 2026–2027 (Приказ № 156/2 от 28.08.2026)"
)
SCHOOL1_CANTEEN_SOURCE_DOC = (
    "График питания в школьной столовой (Приказ № 156/12 от 28.08.2026)"
)
SCHOOL1_HOMEROOM_SOURCE_DOC = (
    "Приказ № 158/1 от 01.09.2026 об утверждении наставнических пар (Приложение 2)"
)

SCHOOL1_CALENDAR_2026_2027_PERIODS: tuple[dict[str, str], ...] = (
    {
        "start": "2026-09-01",
        "end": "2026-10-24",
        "kind": "quarter",
        "title": "I учебная четверть (1–11 кл.)",
        "duration": "7 нед. + 4 дня",
        "note": "",
    },
    {
        "start": "2026-10-26",
        "end": "2026-11-03",
        "kind": "holiday",
        "title": "Осенние каникулы (1–11 кл.)",
        "duration": "9 дней",
        "note": "В оригинале PDF опечатка «03.11.2024г.» вместо 2026г.",
    },
    {
        "start": "2026-11-05",
        "end": "2026-12-30",
        "kind": "quarter",
        "title": "II учебная четверть (1–11 кл.)",
        "duration": "8 нед. + 1 день",
        "note": "",
    },
    {
        "start": "2026-12-31",
        "end": "2027-01-10",
        "kind": "holiday",
        "title": "Зимние каникулы (1–11 кл.)",
        "duration": "11 дней",
        "note": "",
    },
    {
        "start": "2027-01-11",
        "end": "2027-03-26",
        "kind": "quarter",
        "title": "III учебная четверть (1–11 кл.)",
        "duration": "10 нед. + 3 дня",
        "note": "",
    },
    {
        "start": "2027-02-08",
        "end": "2027-02-14",
        "kind": "extra_holiday_grade1",
        "title": "Доп. каникулы для 1-х классов",
        "duration": "7 дней",
        "note": "Только 1 классы",
    },
    {
        "start": "2027-03-27",
        "end": "2027-04-04",
        "kind": "holiday",
        "title": "Весенние каникулы (1–11 кл.)",
        "duration": "9 дней",
        "note": "",
    },
    {
        "start": "2027-04-05",
        "end": "2027-05-26",
        "kind": "quarter",
        "title": "IV учебная четверть (1–8, 10 кл.)",
        "duration": "7 нед. + 2 дня",
        "note": "Для 9 и 11 кл. до 01.07.2027 с учётом ГИА",
    },
    {
        "start": "2027-05-04",
        "end": "2027-05-18",
        "kind": "attestation",
        "title": "Промежуточная аттестация (2–8, 10 кл.)",
        "duration": "15 дней",
        "note": "",
    },
    {
        "start": "2027-06-01",
        "end": "2027-07-01",
        "kind": "gia",
        "title": "ГИА выпускников 9 и 11 классов",
        "duration": "по расписанию ГИА",
        "note": "",
    },
)

SCHOOL1_COMPENSATION_DAYS_2026_2027: dict[str, dict[str, object]] = {
    "2026-11-07": {
        "target_weekday": 0,
        "actual_day_ru": "Суббота",
        "replaces": "02.11.2026 (Пн)",
        "label": "Учимся за понедельник 02.11.2026",
    },
    "2027-02-20": {
        "target_weekday": 0,
        "actual_day_ru": "Суббота",
        "replaces": "22.02.2027 (Пн)",
        "label": "Учимся за понедельник 22.02.2027",
    },
    "2027-05-15": {
        "target_weekday": 0,
        "actual_day_ru": "Суббота",
        "replaces": "03.05.2027 (Пн)",
        "label": "Учимся за понедельник 03.05.2027",
    },
    "2027-05-26": {
        "target_weekday": 0,
        "actual_day_ru": "Среда",
        "replaces": "10.05.2027 (Пн)",
        "label": "Учимся за понедельник 10.05.2027",
    },
}

OFFICIAL_SCHOOL1_CANTEEN_2026_2027: dict[str, object] = {
    "source_doc": SCHOOL1_CANTEEN_SOURCE_DOC,
    "benefit_lunch": "Обед для детей льготной категории: 12:00–14:00",
    "shifts": {
        "1": [
            {
                "break_number": 2,
                "time": "09:25–09:40",
                "classes": ["5А", "5В", "5Г", "5Ж", "5З", "9А", "9Б", "9В", "9Г", "10Г"],
            },
            {
                "break_number": 3,
                "time": "10:20–10:35",
                "classes": ["5Б", "5Д", "5Е", "9Д", "9Е", "9Ж", "10А"],
            },
            {
                "break_number": 4,
                "time": "11:15–11:25",
                "classes": ["10Б", "10В", "11А", "11Б", "11В", "11Г"],
            },
        ],
        "2": [
            {
                "break_number": 1,
                "time": "14:40–14:55",
                "classes": ["6А", "6В", "6Д", "6Е", "6Ж", "6З", "7А", "7Б", "7В", "7Г", "8А"],
            },
            {
                "break_number": 2,
                "time": "15:35–15:50",
                "classes": ["6Б", "6Г", "7Д", "7Е", "7Ж", "8Б", "8В", "8Г", "8Д", "8Е", "8Ж"],
            },
            {
                "break_number": 3,
                "time": "16:30–16:40",
                "classes": [],
            },
        ],
    },
}

OFFICIAL_SCHOOL1_HOMEROOM_2026_2027: dict[str, str] = {
    "5А": "Мясникова И.И.",
    "5Б": "Айвазова З.Г.",
    "5В": "Кокорина А.Р.",
    "5Г": "Галай В.С.",
    "5Д": "Уфимцева Н.С.",
    "5Е": "Никитина И.Ю.",
    "5Ж": "Амелина Н.К.",
    "5З": "Николаева А.Б.",
    "6А": "Витковский К.Ю.",
    "6Б": "Меркушева Н.Е.",
    "6В": "Галай О.И.",
    "6Г": "Кузнецова А.Н.",
    "6Д": "Даутова А.А.",
    "6Е": "Качангулова А.Р.",
    "6Ж": "Левдина А.И.",
    "6З": "Бетту Е.В.",
    "7А": "Юмаева В.В.",
    "7Б": "Кучинская Н.В.",
    "7В": "Фетисова О.И.",
    "7Г": "Казаку И.В.",
    "7Д": "Новичкова Е.В.",
    "7Е": "Аксенова М.В.",
    "7Ж": "Мирзалиева С.А.",
    "8А": "Черняков Д.В.",
    "8Б": "Минько Е.Я.",
    "8В": "Бабаев Н.Ш.",
    "8Г": "Выровщикова П.Ю.",
    "8Д": "Вирютина А.В.",
    "8Е": "Орлова И.В.",
    "8Ж": "Ульянова А.В.",
    "9А": "Мороз С.Е.",
    "9Б": "Мухтаруллина А.В.",
    "9В": "Дорожкина Н.И.",
    "9Г": "Коршунова В.В.",
    "9Д": "Букина А.В.",
    "9Е": "Миронова Г.Ф.",
    "9Ж": "Шпак А.Ю.",
    "10А": "Сивкова С.Л.",
    "10Б": "Лавриненко С.В.",
    "10В": "Ащеулова Н.А.",
    "10Г": "Ащеулова К.В.",
    "11А": "Мелалкснис И.В.",
    "11Б": "Ульянова Т.Г.",
    "11В": "Чуркина О.В.",
    "11Г": "Антисумова И.Е.",
}

OFFICIAL_SCHOOL1_TEACHER_PROFILES: tuple[dict[str, object], ...] = (
    # Русский язык и литература
    {
        "name": "Аксенова М.В.",
        "subjects": ["Рус.яз.", "Литерат."],
        "home_room": "205",
        "known_classes": ["7Е", "9Г", "9Д", "9Ж", "11А", "11Б"],
        "source": "0005, 0006, 0008, 0352",
    },
    {
        "name": "Антисумова И.Е.",
        "subjects": ["Рус.яз.", "Литерат."],
        "home_room": "204",
        "known_classes": ["9А", "11В", "11Г"],
        "source": "0005, 0006, 0352",
    },
    {
        "name": "Амелина Н.К.",
        "subjects": ["Рус.яз.", "Литерат."],
        "home_room": "210",
        "known_classes": ["5Ж", "9Б"],
        "source": "0006, 0352",
    },
    {
        "name": "Сивкова С.Л.",
        "subjects": ["Рус.яз.", "Литерат."],
        "home_room": "211",
        "known_classes": ["9В", "10А"],
        "source": "0006, 0008, 0352",
    },
    {
        "name": "Архипова З.С.",
        "subjects": ["Рус.яз.", "Литерат."],
        "home_room": "203",
        "known_classes": ["9Е"],
        "source": "0006",
    },
    {
        "name": "Кучинская Н.В.",
        "subjects": ["Рус.яз.", "Литерат."],
        "home_room": "117",
        "known_classes": ["7Б"],
        "source": "0008, 0352",
    },
    # Математика
    {
        "name": "Назаренко Л.С.",
        "subjects": ["Матем.", "Мат(алг)", "Мат(геом)", "Мат(вер)"],
        "home_room": "403",
        "known_classes": ["9Д", "11В"],
        "source": "0005, 0006",
    },
    {
        "name": "Ульянова Т.Г.",
        "subjects": ["Матем.", "Мат(алг)", "Мат(геом)", "Мат(вер)"],
        "home_room": "409",
        "known_classes": ["8Б", "11А", "11Б"],
        "source": "0005, 0008, 0352",
    },
    {
        "name": "Мирзалиева С.А.",
        "subjects": ["Матем.", "Мат(алг)", "Мат(геом)", "Мат(вер)"],
        "home_room": "312",
        "known_classes": ["7А", "7Ж", "9Б", "9Ж"],
        "source": "0006, 0008, 0352",
    },
    {
        "name": "Куликова И.Э.",
        "subjects": ["Матем.", "Мат(алг)", "Мат(геом)", "Мат(вер)"],
        "home_room": "408",
        "known_classes": ["9А"],
        "source": "0006",
    },
    {
        "name": "Дорожкина Н.И.",
        "subjects": ["Матем.", "Мат(алг)", "Мат(геом)", "Мат(вер)"],
        "home_room": "411",
        "known_classes": ["9В", "9Е"],
        "source": "0006, 0352",
    },
    {
        "name": "Ащеулова Н.А.",
        "subjects": ["Матем.", "Мат(алг)", "Мат(геом)", "Мат(вер)", "Информ."],
        "home_room": "402",
        "known_classes": ["9Г", "10В"],
        "source": "0006, 0008, 0352",
    },
    {
        "name": "Кузнецова А.Н.",
        "subjects": ["Матем.", "Мат(алг)", "Мат(геом)", "Мат(вер)"],
        "home_room": "402",
        "known_classes": ["6Г"],
        "source": "0008, 0352",
    },
    # Информатика и программирование
    {
        "name": "Казаку И.В.",
        "subjects": ["Информ.", "Программ."],
        "home_room": "420",
        "known_classes": ["7Г"],
        "source": "0008, 0352",
    },
    {
        "name": "Вирютина А.В.",
        "subjects": ["Информ.", "Программ."],
        "home_room": "414",
        "known_classes": ["8Д"],
        "source": "0008, 0352",
    },
    # История и обществознание
    {
        "name": "Шпак А.Ю.",
        "subjects": ["История", "Обществ.", "Право"],
        "home_room": "303",
        "known_classes": ["9А", "9Б", "9Ж", "10А", "10В", "10Г"],
        "source": "0008, 0352",
    },
    {
        "name": "Меркушева Н.Е.",
        "subjects": ["История", "Обществ.", "Право"],
        "home_room": "305",
        "known_classes": ["6Б", "10Б", "11"],
        "source": "0008, 0352",
    },
    {
        "name": "Юмаева В.В.",
        "subjects": ["История", "Обществ."],
        "home_room": "305",
        "known_classes": ["7А", "7Б", "10"],
        "source": "0008, 0352",
    },
    {
        "name": "Выровщикова П.Ю.",
        "subjects": ["История", "Обществ."],
        "home_room": "303",
        "known_classes": ["7", "8Г", "9"],
        "source": "0008, 0352",
    },
    {
        "name": "Орлова И.В.",
        "subjects": ["История", "Обществ."],
        "home_room": "307",
        "known_classes": ["8Е"],
        "source": "0008, 0352",
    },
    # Биология / Химия / География / Естествознание
    {
        "name": "Минько Е.Я.",
        "subjects": ["Биология"],
        "home_room": "311",
        "known_classes": ["8Б"],
        "source": "0008, 0352",
    },
    {
        "name": "Беляева Е.Н.",
        "subjects": ["Биология"],
        "home_room": "311",
        "known_classes": ["8", "9"],
        "source": "0008",
    },
    {
        "name": "Новокщенова И.Е.",
        "subjects": ["Биология"],
        "home_room": "310",
        "known_classes": ["8"],
        "source": "0008",
    },
    {
        "name": "Бетту Е.В.",
        "subjects": ["География"],
        "home_room": "313",
        "known_classes": ["6З"],
        "source": "0008, 0352",
    },
    # Иностранный язык
    {
        "name": "Фетисова О.И.",
        "subjects": ["Ин.яз."],
        "home_room": "115",
        "known_classes": ["7В"],
        "source": "0008, 0352",
    },
    {
        "name": "Ащеулова К.В.",
        "subjects": ["Ин.яз."],
        "home_room": "208",
        "known_classes": ["10Г"],
        "source": "0008, 0352",
    },
    {
        "name": "Ульянова А.В.",
        "subjects": ["Ин.яз."],
        "home_room": "208",
        "known_classes": ["8Ж"],
        "source": "0008, 0352",
    },
    {
        "name": "Бабаев Н.Ш.",
        "subjects": ["Ин.яз."],
        "home_room": "117",
        "known_classes": ["8В"],
        "source": "0008, 0352",
    },
    # ИЗО / Труд / МХК / Искусство
    {
        "name": "Комракова Л.Ю.",
        "subjects": ["ИЗО", "Труд(техн)"],
        "home_room": "163",
        "known_classes": ["5", "6", "7Г", "8Г"],
        "source": "0008",
    },
    {
        "name": "Коршунова В.В.",
        "subjects": ["Труд(техн)"],
        "home_room": "317",
        "known_classes": ["5", "6", "8", "9Г"],
        "source": "0008, 0352",
    },
    {
        "name": "Лавриненко С.В.",
        "subjects": ["Музыка", "Искусств.", "МХК"],
        "home_room": "415",
        "known_classes": ["7–11", "10Б"],
        "source": "0008, 0352",
    },
    # Физкультура и ОБЗР
    {
        "name": "Галай В.С.",
        "subjects": ["Ф/К"],
        "home_room": "243",
        "known_classes": ["5Г"],
        "source": "0007, 0008, 0352",
    },
    {
        "name": "Галай О.И.",
        "subjects": ["Ф/К"],
        "home_room": "243",
        "known_classes": ["6В"],
        "source": "0007, 0008, 0352",
    },
    {
        "name": "Теребилкин Г.М.",
        "subjects": ["Ф/К"],
        "home_room": "243",
        "known_classes": ["5–9"],
        "source": "0007, 0008",
    },
    {
        "name": "Николаева А.Б.",
        "subjects": ["Ф/К"],
        "home_room": "243",
        "known_classes": ["5З"],
        "source": "0007, 0352",
    },
    {
        "name": "Никонова Е.Е.",
        "subjects": ["Ф/К"],
        "home_room": "243",
        "known_classes": ["5–11"],
        "source": "0008",
    },
    {
        "name": "Коробейников А.В.",
        "subjects": ["Ф/К"],
        "home_room": "243",
        "known_classes": ["9–11"],
        "source": "0008",
    },
    {
        "name": "Черняков Д.В.",
        "subjects": ["ОБЗР", "ОФГ"],
        "home_room": "116",
        "known_classes": ["8А"],
        "source": "0008, 0352",
    },
    # Психолог и доп. профили (профориентация / 3D)
    {
        "name": "Новичкова Е.В.",
        "subjects": ["ОФГ", "Мир профессий"],
        "home_room": "104",
        "known_classes": ["7Д", "9", "11"],
        "source": "0005, 0006, 0008, 0352",
    },
    {
        "name": "Витковский К.Ю.",
        "subjects": ["ОБЗР", "ОФГ"],
        "home_room": "116",
        "known_classes": ["6А"],
        "source": "0008, 0352",
    },
    {
        "name": "Даутова А.А.",
        "subjects": ["Рус.яз.", "Литерат."],
        "home_room": "203",
        "known_classes": ["6Д"],
        "source": "0008, 0352",
    },
    {
        "name": "Качангулова А.Р.",
        "subjects": ["Рус.яз.", "Литерат."],
        "home_room": "211",
        "known_classes": ["6Е"],
        "source": "0008, 0352",
    },
    {
        "name": "Левдина А.И.",
        "subjects": ["ОФГ", "Мир профессий"],
        "home_room": "104",
        "known_classes": ["6Ж"],
        "source": "0008, 0352",
    },
    {
        "name": "Москалева Е.Г.",
        "subjects": ["Информ."],
        "home_room": "323",
        "known_classes": ["5"],
        "source": "0008",
    },
    {
        "name": "Романов Ю.И.",
        "subjects": ["Информ."],
        "home_room": "322",
        "known_classes": ["6–7"],
        "source": "0008",
    },
)


def get_compensation_day_info(date_str: str) -> dict[str, object] | None:
    """Return official School #1 compensation-day mapping for YYYY-MM-DD, if any."""
    return SCHOOL1_COMPENSATION_DAYS_2026_2027.get(date_str.strip())


def get_calendar_status(date_str: str) -> dict[str, object]:
    """Describe the active quarter, holiday, or compensation day for YYYY-MM-DD."""
    clean = date_str.strip()
    comp = get_compensation_day_info(clean)
    matches: list[dict[str, str]] = []
    for period in SCHOOL1_CALENDAR_2026_2027_PERIODS:
        if period["start"] <= clean <= period["end"]:
            matches.append(period)

    summary = "Учебный день"
    kind = "regular"
    if comp:
        summary = str(comp["label"])
        kind = "compensation"
    elif matches:
        # Prefer holidays/attestation/gia over broad quarter when both overlap
        priority = {"holiday": 0, "gia": 1, "attestation": 2, "extra_holiday_grade1": 3, "quarter": 4}
        primary = sorted(matches, key=lambda p: priority.get(p["kind"], 9))[0]
        summary = primary["title"]
        kind = primary["kind"]
    else:
        try:
            d = date.fromisoformat(clean)
            if d.year < 2026 or (d.year == 2026 and d < date(2026, 9, 1)):
                summary = "До начала 2026–2027 уч. года"
            elif d > date(2027, 7, 1):
                summary = "Летние каникулы"
                kind = "holiday"
        except ValueError:
            pass

    return {
        "date": clean,
        "kind": kind,
        "summary": summary,
        "compensation": comp,
        "matching_periods": matches,
    }


def get_school1_calendar_payload(date_str: str | None = None) -> dict[str, object]:
    """Build JSON-serializable 2026–2027 academic calendar payload for API and Mini App."""
    comp_list = [
        {
            "date": d_str,
            "target_weekday": info["target_weekday"],
            "actual_day_ru": info["actual_day_ru"],
            "replaces": info["replaces"],
            "label": info["label"],
        }
        for d_str, info in sorted(SCHOOL1_COMPENSATION_DAYS_2026_2027.items())
    ]
    return {
        "school_name": SCHOOL1_FULL_NAME,
        "academic_year": SCHOOL1_ACADEMIC_YEAR,
        "source_doc": SCHOOL1_CALENDAR_SOURCE_DOC,
        "selected_status": get_calendar_status(date_str) if date_str else None,
        "periods": list(SCHOOL1_CALENDAR_2026_2027_PERIODS),
        "compensation_days": comp_list,
    }
