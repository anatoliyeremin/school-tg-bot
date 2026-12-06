from __future__ import annotations

from src.domain.models import CurriculumItem, Room, SchoolClass, Teacher

# Exact classrooms taken from the 1st-4th floor signs + gym 243 (capacity=3 zones)
SEED_ROOMS: list[Room] = [
    # 1 этаж
    Room(number="103", floor=1, room_type="technology", capacity=1, description="Кабинет труда (технологии)"),
    Room(number="115", floor=1, room_type="foreign_lang", capacity=1, description="Кабинет иностранного языка"),
    Room(number="116", floor=1, room_type="general", secondary_types=["obzr"], capacity=1, description="Кабинет ОБЗР / общий"),
    Room(number="117", floor=1, room_type="foreign_lang", capacity=1, description="Кабинет иностранного языка"),
    Room(number="158", floor=1, room_type="technology", capacity=1, description="Кабинет труда (технологии)"),
    Room(number="163", floor=1, room_type="art", secondary_types=["general", "technology"], capacity=1, description="Кабинет ИЗО"),
    Room(number="164", floor=1, room_type="technology", capacity=1, description="Кабинет труда (технологии)"),
    # 2 этаж
    Room(number="203", floor=2, room_type="general", capacity=1, description="Кабинет русского языка и литературы"),
    Room(number="204", floor=2, room_type="general", capacity=1, description="Кабинет русского языка и литературы"),
    Room(number="205", floor=2, room_type="general", capacity=1, description="Кабинет русского языка и литературы"),
    Room(number="208", floor=2, room_type="foreign_lang", capacity=1, description="Кабинет иностранного языка"),
    Room(number="209", floor=2, room_type="foreign_lang", capacity=1, description="Кабинет иностранного языка"),
    Room(number="210", floor=2, room_type="general", capacity=1, description="Кабинет русского языка и литературы"),
    Room(number="211", floor=2, room_type="general", capacity=1, description="Кабинет русского языка и литературы"),
    Room(number="243", floor=2, room_type="gym", capacity=3, description="Спортивный зал (до 3 классов)"),
    # 3 этаж
    Room(number="303", floor=3, room_type="general", capacity=1, description="Кабинет истории"),
    Room(number="305", floor=3, room_type="general", capacity=1, description="Кабинет истории"),
    Room(number="307", floor=3, room_type="chemistry", capacity=1, description="Кабинет химии"),
    Room(number="311", floor=3, room_type="biology", secondary_types=["general"], capacity=1, description="Кабинет биологии"),
    Room(number="312", floor=3, room_type="general", capacity=1, description="Кабинет математики"),
    Room(number="313", floor=3, room_type="general", capacity=1, description="Кабинет географии"),
    Room(number="317", floor=3, room_type="technology", capacity=1, description="Кабинет труда (технологии)"),
    # 4 этаж
    Room(number="402", floor=4, room_type="general", capacity=1, description="Кабинет географии / математики"),
    Room(number="403", floor=4, room_type="general", capacity=1, description="Кабинет математики"),
    Room(number="405", floor=4, room_type="physics", capacity=1, description="Кабинет физики"),
    Room(number="406", floor=4, room_type="foreign_lang", secondary_types=["general"], capacity=1, description="Кабинет иностранного языка"),
    Room(number="407", floor=4, room_type="foreign_lang", capacity=1, description="Кабинет иностранного языка"),
    Room(number="408", floor=4, room_type="general", capacity=1, description="Кабинет математики"),
    Room(number="409", floor=4, room_type="physics", secondary_types=["general"], capacity=1, description="Кабинет математики / физики"),
    Room(number="411", floor=4, room_type="general", capacity=1, description="Кабинет математики"),
    Room(number="414", floor=4, room_type="informatics", capacity=1, description="Кабинет информатики"),
    Room(number="415", floor=4, room_type="music", secondary_types=["general", "art"], capacity=1, description="Кабинет музыки / искусства"),
    Room(number="420", floor=4, room_type="informatics", capacity=1, description="Кабинет информатики"),
]

_CLASS_NAMES: tuple[str, ...] = (
    "5А", "5Б", "5В", "5Г", "5Д", "5Е", "5Ж", "5З",
    "6А", "6Б", "6В", "6Г", "6Д", "6Е", "6Ж", "6З",
    "7А", "7Б", "7В", "7Г", "7Д", "7Е", "7Ж",
    "8А", "8Б", "8В", "8Г", "8Д", "8Е", "8Ж",
    "9А", "9Б", "9В", "9Г", "9Д", "9Е", "9Ж",
    "10А", "10Б", "10В", "10Г",
    "11А", "11Б", "11В", "11Г",
)


def build_seed_data() -> tuple[list[SchoolClass], list[Room], list[Teacher], list[CurriculumItem]]:
    """Build complete, feasible 45-class school dataset matching the PDFs and floor signs."""
    classes = [SchoolClass(name=name) for name in _CLASS_NAMES]
    rooms = [r.model_copy(deep=True) for r in SEED_ROOMS]

    teachers = [
        # Русский язык и литература — 1 смена (6 учителей, ~25 ч/нед)
        Teacher(name="Иванова Е.А.", subjects=["Рус.яз.", "Литерат."], home_room="203", preferred_shift=1),
        Teacher(name="Петрова О.В.", subjects=["Рус.яз.", "Литерат."], home_room="204", preferred_shift=1, preferred_day_off=4),
        Teacher(name="Сидорова М.Н.", subjects=["Рус.яз.", "Литерат."], home_room="205", preferred_shift=1),
        Teacher(name="Соколова Л.П.", subjects=["Рус.яз.", "Литерат."], home_room="210", preferred_shift=1),
        Teacher(name="Афанасьева К.Д.", subjects=["Рус.яз.", "Литерат."], home_room="211", preferred_shift=1),
        Teacher(name="Власова Р.Т.", subjects=["Рус.яз.", "Литерат."], home_room="203", preferred_shift=1),
        # Русский язык и литература — 2 смена (6 учителей, ~23 ч/нед)
        Teacher(name="Кузнецова Т.С.", subjects=["Рус.яз.", "Литерат."], home_room="210", preferred_shift=2),
        Teacher(name="Волкова Н.И.", subjects=["Рус.яз.", "Литерат."], home_room="211", preferred_shift=2, preferred_light_days=[2]),
        Teacher(name="Морозова А.Д.", subjects=["Рус.яз.", "Литерат."], home_room="203", preferred_shift=2),
        Teacher(name="Елисеева О.П.", subjects=["Рус.яз.", "Литерат."], home_room="204", preferred_shift=2),
        Teacher(name="Данилова С.В.", subjects=["Рус.яз.", "Литерат."], home_room="205", preferred_shift=2),
        Teacher(name="Казакова М.И.", subjects=["Рус.яз.", "Литерат."], home_room="210", preferred_shift=2),
        # Математика — 1 смена (6 учителей, ~23 ч/нед)
        Teacher(name="Смирнова Г.В.", subjects=["Матем.", "Мат(алг)", "Мат(геом)", "Мат(вер)"], home_room="402", preferred_shift=1),
        Teacher(name="Козлова И.Ю.", subjects=["Матем.", "Мат(алг)", "Мат(геом)", "Мат(вер)"], home_room="403", preferred_shift=1),
        Teacher(name="Новикова С.А.", subjects=["Матем.", "Мат(алг)", "Мат(геом)", "Мат(вер)"], home_room="408", preferred_shift=1, preferred_light_days=[4]),
        Teacher(name="Егорова Н.В.", subjects=["Матем.", "Мат(алг)", "Мат(геом)", "Мат(вер)"], home_room="411", preferred_shift=1),
        Teacher(name="Ильина В.П.", subjects=["Матем.", "Мат(алг)", "Мат(геом)", "Мат(вер)"], home_room="312", preferred_shift=1),
        Teacher(name="Калинина Т.М.", subjects=["Матем.", "Мат(алг)", "Мат(геом)", "Мат(вер)"], home_room="409", preferred_shift=1),
        # Математика — 2 смена (5 учителей, ~23 ч/нед)
        Teacher(name="Федорова Е.М.", subjects=["Матем.", "Мат(алг)", "Мат(геом)", "Мат(вер)"], home_room="411", preferred_shift=2),
        Teacher(name="Попова В.Р.", subjects=["Матем.", "Мат(алг)", "Мат(геом)", "Мат(вер)"], home_room="312", preferred_shift=2),
        Teacher(name="Лебедева К.О.", subjects=["Матем.", "Мат(алг)", "Мат(геом)", "Мат(вер)"], home_room="409", preferred_shift=2),
        Teacher(name="Михайлова Е.С.", subjects=["Матем.", "Мат(алг)", "Мат(геом)", "Мат(вер)"], home_room="402", preferred_shift=2),
        Teacher(name="Артемьева Д.Г.", subjects=["Матем.", "Мат(алг)", "Мат(геом)", "Мат(вер)"], home_room="403", preferred_shift=2),
        # Иностранный язык — 1 смена (6 учителей = 3 пары)
        Teacher(name="Орлова Д.А.", subjects=["Ин.яз."], home_room="115", preferred_shift=1),
        Teacher(name="Андреева П.С.", subjects=["Ин.яз."], home_room="117", preferred_shift=1),
        Teacher(name="Макарова Ю.В.", subjects=["Ин.яз."], home_room="208", preferred_shift=1),
        Teacher(name="Захарова К.И.", subjects=["Ин.яз."], home_room="209", preferred_shift=1),
        Teacher(name="Лазарева А.Н.", subjects=["Ин.яз."], home_room="406", preferred_shift=1),
        Teacher(name="Филиппова Е.В.", subjects=["Ин.яз."], home_room="407", preferred_shift=1),
        # Иностранный язык — 2 смена (6 учителей = 3 пары)
        Teacher(name="Зайцева М.А.", subjects=["Ин.яз."], home_room="406", preferred_shift=2),
        Teacher(name="Соловьева Е.С.", subjects=["Ин.яз."], home_room="407", preferred_shift=2),
        Teacher(name="Романова А.П.", subjects=["Ин.яз."], home_room="115", preferred_shift=2),
        Teacher(name="Белова О.Г.", subjects=["Ин.яз."], home_room="208", preferred_shift=2),
        Teacher(name="Савельева Л.Р.", subjects=["Ин.яз."], home_room="117", preferred_shift=2),
        Teacher(name="Терентьева В.И.", subjects=["Ин.яз."], home_room="209", preferred_shift=2),
        # История / Обществознание / ВД — 1 смена (4) & 2 смена (3)
        Teacher(name="Николаев А.В.", subjects=["История", "Обществ.", "ВД Разговоры о важном"], home_room="303", preferred_shift=1),
        Teacher(name="Васильева Р.Н.", subjects=["История", "Обществ.", "ВД Разговоры о важном"], home_room="305", preferred_shift=1),
        Teacher(name="Марков И.С.", subjects=["История", "Обществ.", "ВД Разговоры о важном"], home_room="303", preferred_shift=1),
        Teacher(name="Антонова Н.К.", subjects=["История", "Обществ.", "ВД Разговоры о важном"], home_room="305", preferred_shift=1),
        Teacher(name="Павлова Т.Д.", subjects=["История", "Обществ.", "ОФГ", "ВД Разговоры о важном"], home_room="303", preferred_shift=2),
        Teacher(name="Семенова И.К.", subjects=["История", "Обществ.", "ОФГ", "ВД Разговоры о важном"], home_room="305", preferred_shift=2),
        Teacher(name="Ковалева О.В.", subjects=["История", "ВД Разговоры о важном"], home_room="116", preferred_shift=2),
        # Физика — 1 смена (2) & 2 смена (2)
        Teacher(name="Громов П.Л.", subjects=["Физика"], home_room="405", preferred_shift=1),
        Teacher(name="Сафонов И.О.", subjects=["Физика"], home_room="409", preferred_shift=1),
        Teacher(name="Мельников С.В.", subjects=["Физика"], home_room="405", preferred_shift=2),
        Teacher(name="Куликов В.А.", subjects=["Физика"], home_room="409", preferred_shift=2),
        # Химия — 1 смена (1) & 2 смена (1)
        Teacher(name="Крылова Л.А.", subjects=["Химия"], home_room="307", preferred_shift=1),
        Teacher(name="Орлов В.Г.", subjects=["Химия"], home_room="307", preferred_shift=2),
        # Биология — 1 смена (2) & 2 смена (2)
        Teacher(name="Тихонова Н.Б.", subjects=["Биология"], home_room="311", preferred_shift=1),
        Teacher(name="Карпова И.Е.", subjects=["Биология"], home_room="311", preferred_shift=1),
        Teacher(name="Фролова Е.Г.", subjects=["Биология"], home_room="311", preferred_shift=2),
        Teacher(name="Матвеева С.Ю.", subjects=["Биология"], home_room="311", preferred_shift=2),
        # География — 1 смена (2) & 2 смена (2)
        Teacher(name="Киселева О.Н.", subjects=["География"], home_room="313", preferred_shift=1),
        Teacher(name="Баранова Л.В.", subjects=["География"], home_room="313", preferred_shift=1),
        Teacher(name="Борисова М.Ю.", subjects=["География"], home_room="313", preferred_shift=2),
        Teacher(name="Виноградова Т.А.", subjects=["География"], home_room="402", preferred_shift=2),
        # Информатика — 1 смена (2) & 2 смена (2)
        Teacher(name="Воронов И.С.", subjects=["Информ.", "Программ."], home_room="414", preferred_shift=1),
        Teacher(name="Максимов Д.А.", subjects=["Информ.", "Программ."], home_room="420", preferred_shift=1),
        Teacher(name="Чернов А.А.", subjects=["Информ.", "Программ."], home_room="414", preferred_shift=2),
        Teacher(name="Денисов В.М.", subjects=["Информ.", "Программ."], home_room="420", preferred_shift=2),
        # Труд / Технология — 1 смена (2) & 2 смена (4)
        Teacher(name="Тарасов В.П.", subjects=["Труд(техн)"], home_room="317", preferred_shift=1),
        Teacher(name="Галкина С.И.", subjects=["Труд(техн)"], home_room="158", preferred_shift=1),
        Teacher(name="Жуков А.Е.", subjects=["Труд(техн)"], home_room="103", preferred_shift=2),
        Teacher(name="Беляева Л.М.", subjects=["Труд(техн)"], home_room="164", preferred_shift=2),
        Teacher(name="Титов Н.В.", subjects=["Труд(техн)"], home_room="317", preferred_shift=2),
        Teacher(name="Щербакова А.А.", subjects=["Труд(техн)"], home_room="158", preferred_shift=2),
        # Физкультура — 1 смена (2) & 2 смена (2)
        Teacher(name="Быков Р.О.", subjects=["Ф/К"], home_room="243", preferred_shift=1),
        Teacher(name="Сорокин М.В.", subjects=["Ф/К"], home_room="243", preferred_shift=1),
        Teacher(name="Комаров И.А.", subjects=["Ф/К"], home_room="243", preferred_shift=2),
        Teacher(name="Калинин Д.С.", subjects=["Ф/К"], home_room="243", preferred_shift=2),
        # ИЗО / Музыка / ОБЗР / ОФГ
        Teacher(name="Гусева А.Р.", subjects=["ИЗО", "Музыка", "Искусств."], home_room="415", preferred_shift=1),
        Teacher(name="Миронова В.К.", subjects=["ИЗО", "Музыка", "Искусств."], home_room="163", preferred_shift=2),
        Teacher(name="Степанов К.Б.", subjects=["ОБЗР", "ОФГ", "ВД Разговоры о важном"], home_room="116", preferred_shift=1),
        Teacher(name="Гордеев А.Н.", subjects=["ОБЗР", "ОФГ", "ВД Разговоры о важном"], home_room="116", preferred_shift=2),
    ]

    curriculum: list[CurriculumItem] = []

    def add(
        cls_name: str,
        subj: str,
        hrs: int,
        t1: str,
        *,
        split: bool = False,
        t2: str | None = None,
        subject_2: str | None = None,
        paired: bool = False,
        max_day: int = 2,
        fixed_day: int | None = None,
        fixed_slot: int | None = None,
    ) -> None:
        curriculum.append(
            CurriculumItem(
                class_name=cls_name,
                subject=subj,
                hours_per_week=hrs,
                teacher_1=t1,
                is_split=split,
                teacher_2=t2,
                subject_2=subject_2 or (subj if split else None),
                is_paired=paired,
                max_per_day=max_day,
                fixed_day=fixed_day,
                fixed_slot=fixed_slot,
            )
        )

    s1_rus = ["Иванова Е.А.", "Петрова О.В.", "Сидорова М.Н.", "Соколова Л.П.", "Афанасьева К.Д.", "Власова Р.Т."]
    s2_rus = ["Кузнецова Т.С.", "Волкова Н.И.", "Морозова А.Д.", "Елисеева О.П.", "Данилова С.В.", "Казакова М.И."]
    s1_math = ["Смирнова Г.В.", "Козлова И.Ю.", "Новикова С.А.", "Егорова Н.В.", "Ильина В.П.", "Калинина Т.М."]
    s2_math = ["Федорова Е.М.", "Попова В.Р.", "Лебедева К.О.", "Михайлова Е.С.", "Артемьева Д.Г."]
    s1_eng_pairs = [("Орлова Д.А.", "Андреева П.С."), ("Макарова Ю.В.", "Захарова К.И."), ("Лазарева А.Н.", "Филиппова Е.В.")]
    s2_eng_pairs = [("Зайцева М.А.", "Соловьева Е.С."), ("Романова А.П.", "Белова О.Г."), ("Савельева Л.Р.", "Терентьева В.И.")]
    s1_hist = ["Николаев А.В.", "Васильева Р.Н.", "Марков И.С.", "Антонова Н.К."]
    s2_hist = ["Павлова Т.Д.", "Семенова И.К.", "Ковалева О.В."]
    s1_pe = ["Быков Р.О.", "Сорокин М.В."]
    s2_pe = ["Комаров И.А.", "Калинин Д.С."]
    s2_tech_pairs = [("Жуков А.Е.", "Беляева Л.М."), ("Титов Н.В.", "Щербакова А.А.")]

    # Distinct homeroom teachers for Monday "ВД Разговоры о важном" (23 for S1, 22 for S2)
    s1_homeroom = [t.name for t in teachers if t.preferred_shift == 1]
    s2_homeroom = [t.name for t in teachers if t.preferred_shift == 2]

    s1_counter = 0
    s2_counter = 0

    for cls_name in ["5А", "5Б", "5В", "5Г", "5Д", "5Е", "5Ж", "5З"]:
        idx = s1_counter
        s1_counter += 1
        rus_t = s1_rus[idx % len(s1_rus)]
        math_t = s1_math[idx % len(s1_math)]
        e1, e2 = s1_eng_pairs[idx % len(s1_eng_pairs)]
        hist_t = s1_hist[idx % len(s1_hist)]
        pe_t = s1_pe[idx % len(s1_pe)]
        bio_t = "Тихонова Н.Б." if idx % 2 == 0 else "Карпова И.Е."
        geo_t = "Киселева О.Н." if idx % 2 == 0 else "Баранова Л.В."

        add(cls_name, "ВД Разговоры о важном", 1, s1_homeroom[idx], max_day=1, fixed_day=0, fixed_slot=1)
        add(cls_name, "Рус.яз.", 5, rus_t)
        add(cls_name, "Литерат.", 3, rus_t)
        add(cls_name, "Матем.", 5, math_t)
        add(cls_name, "Ин.яз.", 3, e1, split=True, t2=e2)
        add(cls_name, "История", 3, hist_t)
        add(cls_name, "Биология", 1, bio_t)
        add(cls_name, "География", 1, geo_t)
        add(cls_name, "Ф/К", 2, pe_t)
        add(cls_name, "Труд(техн)", 2, "Тарасов В.П.", split=True, t2="Галкина С.И.", paired=True)
        add(cls_name, "Музыка", 1, "Гусева А.Р.")
        add(cls_name, "ИЗО", 1, "Гусева А.Р.")

    for cls_name in ["6А", "6Б", "6В", "6Г", "6Д", "6Е", "6Ж", "6З"]:
        idx = s2_counter
        s2_counter += 1
        rus_t = s2_rus[idx % len(s2_rus)]
        math_t = s2_math[idx % len(s2_math)]
        e1, e2 = s2_eng_pairs[idx % len(s2_eng_pairs)]
        hist_t = s2_hist[idx % len(s2_hist)]
        pe_t = s2_pe[idx % len(s2_pe)]
        tt1, tt2 = s2_tech_pairs[idx % len(s2_tech_pairs)]
        bio_t = "Фролова Е.Г." if idx % 2 == 0 else "Матвеева С.Ю."
        geo_t = "Борисова М.Ю." if idx % 2 == 0 else "Виноградова Т.А."

        add(cls_name, "ВД Разговоры о важном", 1, s2_homeroom[idx], max_day=1, fixed_day=0, fixed_slot=8)
        add(cls_name, "Рус.яз.", 5, rus_t)
        add(cls_name, "Литерат.", 3, rus_t)
        add(cls_name, "Матем.", 5, math_t)
        add(cls_name, "Ин.яз.", 3, e1, split=True, t2=e2)
        add(cls_name, "История", 2, hist_t)
        add(cls_name, "Биология", 1, bio_t)
        add(cls_name, "География", 1, geo_t)
        add(cls_name, "Ф/К", 2, pe_t)
        add(cls_name, "Труд(техн)", 2, tt1, split=True, t2=tt2, paired=True)
        add(cls_name, "Музыка", 1, "Миронова В.К.")
        add(cls_name, "ОФГ", 1, "Гордеев А.Н.")

    for cls_name in ["7А", "7Б", "7В", "7Г", "7Д", "7Е", "7Ж"]:
        idx = s2_counter
        s2_counter += 1
        rus_t = s2_rus[idx % len(s2_rus)]
        math_t = s2_math[idx % len(s2_math)]
        e1, e2 = s2_eng_pairs[idx % len(s2_eng_pairs)]
        hist_t = s2_hist[idx % len(s2_hist)]
        pe_t = s2_pe[idx % len(s2_pe)]
        tt1, tt2 = s2_tech_pairs[idx % len(s2_tech_pairs)]
        phy_t = "Мельников С.В." if idx % 2 == 0 else "Куликов В.А."
        bio_t = "Фролова Е.Г." if idx % 2 == 0 else "Матвеева С.Ю."
        geo_t = "Борисова М.Ю." if idx % 2 == 0 else "Виноградова Т.А."

        add(cls_name, "ВД Разговоры о важном", 1, s2_homeroom[idx], max_day=1, fixed_day=0, fixed_slot=8)
        add(cls_name, "Рус.яз.", 4, rus_t)
        add(cls_name, "Литерат.", 2, rus_t)
        add(cls_name, "Мат(алг)", 3, math_t)
        add(cls_name, "Мат(геом)", 2, math_t)
        add(cls_name, "Ин.яз.", 3, e1, split=True, t2=e2)
        add(cls_name, "История", 2, hist_t)
        add(cls_name, "Физика", 2, phy_t)
        add(cls_name, "Биология", 1, bio_t)
        add(cls_name, "География", 2, geo_t)
        add(cls_name, "Информ.", 1, "Чернов А.А.", split=True, t2="Денисов В.М.")
        add(cls_name, "Ф/К", 2, pe_t)
        add(cls_name, "Труд(техн)", 2, tt1, split=True, t2=tt2, paired=True)
        add(cls_name, "Музыка", 1, "Миронова В.К.")
        add(cls_name, "ОФГ", 1, "Гордеев А.Н.")

    for cls_name in ["8А", "8Б", "8В", "8Г", "8Д", "8Е", "8Ж"]:
        idx = s2_counter
        s2_counter += 1
        rus_t = s2_rus[idx % len(s2_rus)]
        math_t = s2_math[idx % len(s2_math)]
        e1, e2 = s2_eng_pairs[idx % len(s2_eng_pairs)]
        hist_t = s2_hist[idx % len(s2_hist)]
        pe_t = s2_pe[idx % len(s2_pe)]
        tt1, tt2 = s2_tech_pairs[idx % len(s2_tech_pairs)]
        phy_t = "Мельников С.В." if idx % 2 == 0 else "Куликов В.А."
        bio_t = "Фролова Е.Г." if idx % 2 == 0 else "Матвеева С.Ю."
        geo_t = "Борисова М.Ю." if idx % 2 == 0 else "Виноградова Т.А."

        add(cls_name, "ВД Разговоры о важном", 1, s2_homeroom[idx], max_day=1, fixed_day=0, fixed_slot=8)
        add(cls_name, "Рус.яз.", 3, rus_t)
        add(cls_name, "Литерат.", 2, rus_t)
        add(cls_name, "Мат(алг)", 3, math_t)
        add(cls_name, "Мат(геом)", 2, math_t)
        add(cls_name, "Мат(вер)", 1, math_t)
        add(cls_name, "Ин.яз.", 3, e1, split=True, t2=e2)
        add(cls_name, "История", 2, hist_t)
        add(cls_name, "Физика", 2, phy_t)
        add(cls_name, "Химия", 2, "Орлов В.Г.")
        add(cls_name, "Биология", 2, bio_t)
        add(cls_name, "География", 2, geo_t)
        add(cls_name, "Информ.", 1, "Чернов А.А.", split=True, t2="Денисов В.М.")
        add(cls_name, "Ф/К", 2, pe_t)
        add(cls_name, "Труд(техн)", 1, tt1, split=True, t2=tt2)
        add(cls_name, "ОБЗР", 1, "Гордеев А.Н.")

    for cls_name in ["9А", "9Б", "9В", "9Г", "9Д", "9Е", "9Ж"]:
        idx = s1_counter
        s1_counter += 1
        rus_t = s1_rus[idx % len(s1_rus)]
        math_t = s1_math[idx % len(s1_math)]
        e1, e2 = s1_eng_pairs[idx % len(s1_eng_pairs)]
        hist_t = s1_hist[idx % len(s1_hist)]
        pe_t = s1_pe[idx % len(s1_pe)]
        phy_t = "Громов П.Л." if idx % 2 == 0 else "Сафонов И.О."
        bio_t = "Тихонова Н.Б." if idx % 2 == 0 else "Карпова И.Е."
        geo_t = "Киселева О.Н." if idx % 2 == 0 else "Баранова Л.В."

        add(cls_name, "ВД Разговоры о важном", 1, s1_homeroom[idx], max_day=1, fixed_day=0, fixed_slot=1)
        add(cls_name, "Рус.яз.", 3, rus_t)
        add(cls_name, "Литерат.", 3, rus_t)
        add(cls_name, "Мат(алг)", 3, math_t)
        add(cls_name, "Мат(геом)", 2, math_t)
        add(cls_name, "Мат(вер)", 1, math_t)
        add(cls_name, "Ин.яз.", 3, e1, split=True, t2=e2)
        add(cls_name, "История", 2, hist_t)
        add(cls_name, "Обществ.", 1, hist_t)
        add(cls_name, "Физика", 3, phy_t)
        add(cls_name, "Химия", 2, "Крылова Л.А.")
        add(cls_name, "Биология", 2, bio_t)
        add(cls_name, "География", 2, geo_t)
        add(cls_name, "Информ.", 1, "Воронов И.С.", split=True, t2="Максимов Д.А.")
        add(cls_name, "Ф/К", 2, pe_t)
        add(cls_name, "Труд(техн)", 1, "Тарасов В.П.", split=True, t2="Галкина С.И.")
        add(cls_name, "ОБЗР", 1, "Степанов К.Б.")

    for cls_name in ["10А", "10Б", "10В", "10Г"]:
        idx = s1_counter
        s1_counter += 1
        rus_t = s1_rus[idx % len(s1_rus)]
        math_t = s1_math[idx % len(s1_math)]
        e1, e2 = s1_eng_pairs[idx % len(s1_eng_pairs)]
        hist_t = s1_hist[idx % len(s1_hist)]
        pe_t = s1_pe[idx % len(s1_pe)]
        phy_t = "Громов П.Л." if idx % 2 == 0 else "Сафонов И.О."
        bio_t = "Тихонова Н.Б." if idx % 2 == 0 else "Карпова И.Е."
        geo_t = "Киселева О.Н." if idx % 2 == 0 else "Баранова Л.В."

        add(cls_name, "ВД Разговоры о важном", 1, s1_homeroom[idx], max_day=1, fixed_day=0, fixed_slot=1)
        add(cls_name, "Рус.яз.", 3, rus_t)
        add(cls_name, "Литерат.", 3, rus_t)
        add(cls_name, "Мат(алг)", 4, math_t)
        add(cls_name, "Мат(геом)", 2, math_t)
        add(cls_name, "Мат(вер)", 1, math_t)
        add(cls_name, "Ин.яз.", 3, e1, split=True, t2=e2)
        add(cls_name, "История", 3, hist_t)
        add(cls_name, "Обществ.", 2, hist_t)
        if cls_name == "10В":
            add(cls_name, "Физика", 3, phy_t, split=True, t2="Воронов И.С.", subject_2="Информ.")
            add(cls_name, "Информ.", 3, "Воронов И.С.", split=True, t2=phy_t, subject_2="Физика")
        else:
            add(cls_name, "Физика", 3, phy_t)
            add(cls_name, "Информ.", 2, "Воронов И.С.", split=True, t2="Максимов Д.А.")
        add(cls_name, "Химия", 2, "Крылова Л.А.")
        add(cls_name, "Биология", 1, bio_t)
        add(cls_name, "География", 1, geo_t)
        add(cls_name, "Ф/К", 2, pe_t)
        add(cls_name, "ОБЗР", 1, "Степанов К.Б.")

    for cls_name in ["11А", "11Б", "11В", "11Г"]:
        idx = s1_counter
        s1_counter += 1
        rus_t = s1_rus[idx % len(s1_rus)]
        math_t = s1_math[idx % len(s1_math)]
        e1, e2 = s1_eng_pairs[idx % len(s1_eng_pairs)]
        hist_t = s1_hist[idx % len(s1_hist)]
        pe_t = s1_pe[idx % len(s1_pe)]
        phy_t = "Громов П.Л." if idx % 2 == 0 else "Сафонов И.О."
        bio_t = "Тихонова Н.Б." if idx % 2 == 0 else "Карпова И.Е."
        geo_t = "Киселева О.Н." if idx % 2 == 0 else "Баранова Л.В."

        add(cls_name, "ВД Разговоры о важном", 1, s1_homeroom[idx], max_day=1, fixed_day=0, fixed_slot=1)
        add(cls_name, "Рус.яз.", 3, rus_t)
        add(cls_name, "Литерат.", 3, rus_t)
        add(cls_name, "Мат(алг)", 4, math_t)
        add(cls_name, "Мат(геом)", 2, math_t)
        add(cls_name, "Мат(вер)", 1, math_t)
        add(cls_name, "Ин.яз.", 3, e1, split=True, t2=e2)
        add(cls_name, "История", 3, hist_t)
        add(cls_name, "Обществ.", 2, hist_t)
        if cls_name == "11В":
            add(cls_name, "Физика", 5, phy_t, split=True, t2="Максимов Д.А.", subject_2="Информ.")
        else:
            add(cls_name, "Физика", 3, phy_t)
            add(cls_name, "Информ.", 2, "Воронов И.С.", split=True, t2="Максимов Д.А.")
        add(cls_name, "Химия", 2, "Крылова Л.А.")
        add(cls_name, "Биология", 1, bio_t)
        add(cls_name, "География", 1, geo_t)
        add(cls_name, "Ф/К", 2, pe_t)
        add(cls_name, "ОБЗР", 1, "Степанов К.Б.")

    return classes, rooms, teachers, curriculum
