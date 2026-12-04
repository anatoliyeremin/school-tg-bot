from __future__ import annotations

import html
import json
import zlib
from collections import defaultdict

from src.domain.bells import BellSlot, get_day_bells, global_to_shift_lesson
from src.domain.constants import DAY_SHORT_RU, get_shift_for_grade, parse_grade_from_class_name
from src.domain.models import (
    CanteenAssignment,
    DailyOverride,
    ScheduledLesson,
    ShortenedDayConfig,
)

WIDGET_MAX_RAW_BYTES = 32768
WIDGET_MAX_ZLIB_BYTES = 4096

_BASE_CSS = (
    "*{box-sizing:border-box;margin:0;padding:0}"
    "body{font-family:system-ui,-apple-system,sans-serif;font-size:13px;line-height:1.3;"
    "color:var(--tg-theme-text-color,#111);background:transparent;padding:8px 10px}"
    ".hd{display:flex;justify-content:space-between;align-items:center;gap:6px;margin-bottom:7px;flex-wrap:wrap}"
    ".tt{font-size:15px;font-weight:700}"
    ".sub{font-size:11px;color:var(--tg-theme-hint-color,#777)}"
    ".pill{display:inline-block;padding:2px 7px;border-radius:99px;font-size:11px;font-weight:600;"
    "background:var(--tg-theme-secondary-bg-color,#eceef2);color:var(--tg-theme-accent-text-color,#2481cc)}"
    ".warn{background:rgba(255,159,10,.16);color:#d97706}"
    ".bad{background:rgba(239,68,68,.15);color:var(--tg-theme-destructive-text-color,#dc2626)}"
    ".tabs{display:flex;gap:4px;margin-bottom:8px}"
    ".tab{flex:1;padding:5px 2px;border:0;border-radius:8px;font-size:12px;font-weight:600;cursor:pointer;"
    "background:var(--tg-theme-secondary-bg-color,#eef1f5);color:var(--tg-theme-text-color,#222)}"
    ".tab.on{background:var(--tg-theme-button-color,#2481cc);color:var(--tg-theme-button-text-color,#fff)}"
    ".list{display:flex;flex-direction:column;gap:4px}"
    ".row{display:flex;align-items:flex-start;gap:7px;padding:6px 8px;border-radius:9px;"
    "background:var(--tg-theme-secondary-bg-color,#f3f5f8)}"
    ".row.subd{outline:1.5px solid #f59e0b}"
    ".num{min-width:18px;font-weight:700;color:var(--tg-theme-accent-text-color,#2481cc)}"
    ".tm{font-size:11px;color:var(--tg-theme-hint-color,#666);white-space:nowrap;margin-top:1px}"
    ".mid{flex:1;min-width:0}"
    ".sb{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}"
    ".tc{font-size:11px;color:var(--tg-theme-hint-color,#666)}"
    ".rm{padding:2px 6px;border-radius:6px;font-size:11px;font-weight:700;"
    "background:var(--tg-theme-bg-color,#fff);color:var(--tg-theme-text-color,#222);white-space:nowrap}"
    ".empty{padding:14px 8px;text-align:center;color:var(--tg-theme-hint-color,#777);"
    "background:var(--tg-theme-secondary-bg-color,#f3f5f8);border-radius:9px}"
)

_JS_ESC = "const E=s=>String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');"


def widget_compressed_size(html_str: str) -> int:
    return len(zlib.compress(html_str.encode("utf-8"), 9))


def _safe_json_for_script(obj: object) -> str:
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return raw.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _wrap_doc(css_extra: str, body_html: str, script_js: str) -> str:
    return (
        "<!doctype html><html><head><meta charset=utf-8>"
        f"<style>{_BASE_CSS}{css_extra}</style></head>"
        f"<body>{body_html}<script>{_JS_ESC}{script_js}</script></body></html>"
    )


def _lesson_time(global_slot: int, day: int, bells_map: dict[int, BellSlot] | None) -> str:
    b = (bells_map or get_day_bells(day)).get(global_slot)
    return b.time_range if b else f"#{global_slot}"


def build_class_schedule_widget(
    class_name: str,
    week_lessons: list[ScheduledLesson],
    *,
    initial_day: int = 0,
    date_label: str | None = None,
    canteen: CanteenAssignment | None = None,
    shortened: ShortenedDayConfig | None = None,
    day_override_lessons: list[ScheduledLesson] | None = None,
    day_bells_override: dict[int, BellSlot] | None = None,
) -> tuple[str, str, str | None]:
    """Build interactive 5-day tab widget for a school class."""
    shift = get_shift_for_grade(parse_grade_from_class_name(class_name))
    days_data: list[list[list[object]]] = []

    for d in range(5):
        if d == initial_day and day_override_lessons is not None:
            d_lessons = [l for l in day_override_lessons if l.class_name == class_name]
            bmap = day_bells_override or get_day_bells(d)
        else:
            d_lessons = [l for l in week_lessons if l.class_name == class_name and l.day == d]
            bmap = get_day_bells(d)

        d_lessons.sort(key=lambda l: l.global_slot)
        packed: list[list[object]] = []
        for l in d_lessons:
            loc = global_to_shift_lesson(l.global_slot, shift)
            tm = _lesson_time(l.global_slot, d, bmap)
            if l.is_split and l.teacher_2:
                tc = f"1г: {l.teacher_1} ({l.room_1}) | 2г: {l.teacher_2} ({l.room_2})"
                rm = f"{l.room_1}/{l.room_2}"
            else:
                tc = l.teacher_1
                rm = l.room_1
            packed.append([loc, tm, l.subject, tc, rm, 1 if l.is_substituted else 0, l.substitution_note or ""])
        days_data.append(packed)

    badges: list[str] = [f"<span class='pill'>{shift} смена</span>"]
    if canteen:
        badges.append(f"<span class='pill'>🍽 {canteen.break_number} перем. ст.{canteen.table_number}</span>")
    if shortened:
        badges.append(f"<span class='pill warn'>⏱ {shortened.lesson_minutes}м ≤{shortened.max_lessons}ур</span>")
    if date_label:
        badges.append(f"<span class='sub'>{html.escape(date_label)}</span>")

    body = (
        f"<div class='hd'><div><span class='tt'>📚 {html.escape(class_name)}</span> "
        f"{' '.join(badges)}</div></div>"
        "<div class='tabs' id='T'></div>"
        "<div class='list' id='L'></div>"
    )
    js = (
        f"const N={_safe_json_for_script(list(DAY_SHORT_RU))},D={_safe_json_for_script(days_data)};"
        f"let cur={max(0, min(4, initial_day))};"
        "const T=document.getElementById('T'),L=document.getElementById('L');"
        "function R(){"
        "T.innerHTML=N.map((n,i)=>`<button class='tab${i===cur?' on':''}' onclick='S(${i})'>${n}</button>`).join('');"
        "const a=D[cur]||[];"
        "if(!a.length){L.innerHTML=`<div class='empty'>Уроков нет</div>`;return;}"
        "L.innerHTML=a.map(x=>`<div class='row${x[5]?' subd':''}'>"
        "<div class='num'>${x[0]}</div>"
        "<div class='mid'><div class='sb'>${E(x[2])}${x[5]?` <span class='pill warn'>${E(x[6]||'Замена')}</span>`:''}</div>"
        "<div class='tc'>${E(x[1])} · ${E(x[3])}</div></div>"
        "<div class='rm'>${E(x[4])}</div></div>`).join('');"
        "}"
        "window.S=i=>{cur=i;R();};R();"
    )
    widget_html = _wrap_doc("", body, js)
    caption = f"📚 Расписание {class_name} ({shift} смена)"
    return widget_html, caption, None


def build_teacher_schedule_widget(
    teacher_name: str,
    week_lessons: list[ScheduledLesson],
    *,
    initial_day: int = 0,
    date_label: str | None = None,
    home_room: str | None = None,
    day_override_lessons: list[ScheduledLesson] | None = None,
    day_bells_override: dict[int, BellSlot] | None = None,
) -> tuple[str, str, str | None]:
    """Build interactive 5-day tab widget for a teacher."""
    days_data: list[list[list[object]]] = []
    total_hrs = 0

    for d in range(5):
        if d == initial_day and day_override_lessons is not None:
            d_lessons = [l for l in day_override_lessons if l.teacher_1 == teacher_name or l.teacher_2 == teacher_name]
            bmap = day_bells_override or get_day_bells(d)
        else:
            d_lessons = [l for l in week_lessons if l.day == d and (l.teacher_1 == teacher_name or l.teacher_2 == teacher_name)]
            bmap = get_day_bells(d)

        d_lessons.sort(key=lambda l: l.global_slot)
        total_hrs += len(d_lessons)
        packed: list[list[object]] = []
        for l in d_lessons:
            shift = get_shift_for_grade(parse_grade_from_class_name(l.class_name))
            loc = global_to_shift_lesson(l.global_slot, shift)
            tm = _lesson_time(l.global_slot, d, bmap)
            rm = l.room_1 if l.teacher_1 == teacher_name else (l.room_2 or l.room_1)
            subj = l.subject if l.teacher_1 == teacher_name else (l.subject_2 or l.subject)
            grp = " (1г)" if l.is_split and l.teacher_1 == teacher_name else (" (2г)" if l.is_split else "")
            packed.append([loc, tm, shift, l.class_name, f"{subj}{grp}", rm, 1 if l.is_substituted else 0])
        days_data.append(packed)

    badges = [f"<span class='pill'>{total_hrs} ч/нед</span>"]
    if home_room:
        badges.append(f"<span class='pill'>каб. {html.escape(home_room)}</span>")
    if date_label:
        badges.append(f"<span class='sub'>{html.escape(date_label)}</span>")

    body = (
        f"<div class='hd'><div><span class='tt'>👩‍🏫 {html.escape(teacher_name)}</span> "
        f"{' '.join(badges)}</div></div>"
        "<div class='tabs' id='T'></div>"
        "<div class='list' id='L'></div>"
    )
    js = (
        f"const N={_safe_json_for_script(list(DAY_SHORT_RU))},D={_safe_json_for_script(days_data)};"
        f"let cur={max(0, min(4, initial_day))};"
        "const T=document.getElementById('T'),L=document.getElementById('L');"
        "function R(){"
        "T.innerHTML=N.map((n,i)=>`<button class='tab${i===cur?' on':''}' onclick='S(${i})'>${n}</button>`).join('');"
        "const a=D[cur]||[];"
        "if(!a.length){L.innerHTML=`<div class='empty'>Свободный / методический день</div>`;return;}"
        "L.innerHTML=a.map(x=>`<div class='row${x[6]?' subd':''}'>"
        "<div class='num'>${x[0]}</div>"
        "<div class='mid'><div class='sb'><span class='pill'>${E(x[3])}</span> ${E(x[4])}</div>"
        "<div class='tc'>${E(x[1])} · ${x[2]} смена</div></div>"
        "<div class='rm'>${E(x[5])}</div></div>`).join('');"
        "}"
        "window.S=i=>{cur=i;R();};R();"
    )
    widget_html = _wrap_doc("", body, js)
    caption = f"👩‍🏫 Расписание: {teacher_name}"
    return widget_html, caption, None


def build_bells_and_canteen_widget(
    canteen_assignments: list[CanteenAssignment],
    *,
    initial_tab: str = "s1",
    shortened: ShortenedDayConfig | None = None,
) -> tuple[str, str, str | None]:
    """Build interactive widget with tabs for 1st shift bells, 2nd shift bells, Monday, and Canteen."""
    reg_bells = get_day_bells(1)
    mon_bells = get_day_bells(0)

    s1_rows = [
        [b.shift1_lesson, b.time_range, "🍽" if b.shift1_lesson in (2, 3, 4) else ""]
        for b in sorted(reg_bells.values(), key=lambda x: x.global_slot)
        if b.shift1_lesson is not None
    ]
    s2_rows = [
        ["0*" if b.shift2_lesson == 0 else b.shift2_lesson, b.time_range, "🍽" if b.shift2_lesson in (2, 3, 4) else ""]
        for b in sorted(reg_bells.values(), key=lambda x: x.global_slot)
        if b.shift2_lesson is not None
    ]
    mon_rows = [
        [
            f"1см:{b.shift1_lesson}" if b.shift1_lesson is not None else f"2см:{b.shift2_lesson}",
            b.time_range,
            b.note.replace("ВД Разговоры о важном", "ВД") if b.note else "",
        ]
        for b in sorted(mon_bells.values(), key=lambda x: x.global_slot)
        if b.shift1_lesson is not None or b.shift2_lesson is not None
    ]

    short_rows: list[list[object]] = []
    if shortened:
        sh_bells = get_day_bells(1, shortened.lesson_minutes, shortened.break_minutes, shortened.max_lessons)
        for b in sorted(sh_bells.values(), key=lambda x: x.global_slot):
            lbl = f"1см:{b.shift1_lesson}" if b.shift1_lesson is not None else f"2см:{b.shift2_lesson}"
            short_rows.append([lbl, b.time_range, f"{shortened.lesson_minutes}м"])

    # Compact canteen structure: {"1": {2: ["5А (1)", ...], 3: [...], 4: [...]}, "2": {...}}
    canteen_data: dict[str, dict[str, list[str]]] = {"1": {"2": [], "3": [], "4": []}, "2": {"2": [], "3": [], "4": []}}
    for a in canteen_assignments:
        s_key = str(a.shift)
        b_key = str(a.break_number)
        if s_key in canteen_data and b_key in canteen_data[s_key]:
            canteen_data[s_key][b_key].append(f"{a.class_name}·{a.table_number}")

    tab_keys = ["s1", "s2", "mon", "cant"]
    tab_labels = ["1 смена", "2 смена", "Пн (ВД)", "🍽 Столовая"]
    if shortened:
        tab_keys.insert(0, "short")
        tab_labels.insert(0, "⏱ Сокр.")
    if initial_tab not in tab_keys:
        initial_tab = tab_keys[0]

    css = ".chips{display:flex;flex-wrap:wrap;gap:4px;margin-top:4px}.chip{padding:2px 6px;border-radius:6px;background:var(--tg-theme-bg-color,#fff);font-size:11px;font-weight:600}"
    body = (
        "<div class='hd'><span class='tt'>🔔 Звонки и столовая</span><span class='sub'>2026–2027</span></div>"
        "<div class='tabs' id='T'></div>"
        "<div id='C'></div>"
    )
    js = (
        f"const K={_safe_json_for_script(tab_keys)},N={_safe_json_for_script(tab_labels)},"
        f"S1={_safe_json_for_script(s1_rows)},S2={_safe_json_for_script(s2_rows)},"
        f"MN={_safe_json_for_script(mon_rows)},SH={_safe_json_for_script(short_rows)},"
        f"CN={_safe_json_for_script(canteen_data)};"
        f"let cur={_safe_json_for_script(initial_tab)},cs='1';"
        "const T=document.getElementById('T'),C=document.getElementById('C');"
        "function rows(a){return `<div class='list'>`+a.map(r=>`<div class='row'><div class='num'>${E(r[0])}</div><div class='mid'><div class='sb'>${E(r[1])}</div></div>${r[2]?`<div class='rm'>${E(r[2])}</div>`:''}</div>`).join('')+`</div>`;}"
        "function cant(){"
        "const b=CN[cs]||{};"
        "let h=`<div class='tabs'><button class='tab${cs==='1'?' on':''}' onclick='CS(\"1\")'>1 смена (5,9,10,11)</button><button class='tab${cs==='2'?' on':''}' onclick='CS(\"2\")'>2 смена (6,7,8)</button></div><div class='list'>`;"
        "for(const k of ['2','3','4']){const xs=b[k]||[];h+=`<div class='row'><div class='mid'><div class='sb'>${k}-я перемена</div><div class='chips'>${xs.length?xs.map(x=>`<span class='chip'>${E(x)}</span>`).join(''):`<span class='sub'>—</span>`}</div></div></div>`;}"
        "return h+`</div>`;}"
        "function R(){"
        "T.innerHTML=K.map((k,i)=>`<button class='tab${k===cur?' on':''}' onclick='S(\"${k}\")'>${N[i]}</button>`).join('');"
        "if(cur==='s1')C.innerHTML=rows(S1);"
        "else if(cur==='s2')C.innerHTML=rows(S2);"
        "else if(cur==='mon')C.innerHTML=rows(MN.slice(0,9));"
        "else if(cur==='short')C.innerHTML=rows(SH);"
        "else C.innerHTML=cant();"
        "}"
        "window.S=k=>{cur=k;R();};window.CS=s=>{cs=s;R();};R();"
    )
    widget_html = _wrap_doc(css, body, js)
    caption = "🔔 Расписание звонков и график столовой"
    return widget_html, caption, None


def build_admin_settings_widget(
    stats: dict[str, int],
    sanpin_enabled: bool,
    canteen_tables: int,
) -> tuple[str, str, str]:
    """
    Build live bidirectional settings & dashboard widget using TelegramWidget.chatData
    and TelegramWidget.request(...).
    """
    initial_state = {
        "sanpin": sanpin_enabled,
        "tables": canteen_tables,
        "cls": stats.get("classes", 0),
        "rm": stats.get("rooms", 0),
        "tch": stats.get("teachers", 0),
        "les": stats.get("lessons", 0),
    }
    chat_data = _safe_json_for_script(initial_state)

    css = (
        ".grid{display:grid;grid-template-columns:1fr 1fr;gap:5px;margin-bottom:8px}"
        ".card{padding:7px 9px;border-radius:9px;background:var(--tg-theme-secondary-bg-color,#f3f5f8)}"
        ".val{font-size:17px;font-weight:700;color:var(--tg-theme-accent-text-color,#2481cc)}"
        ".ctrl{display:flex;justify-content:space-between;align-items:center;padding:8px 10px;border-radius:9px;"
        "background:var(--tg-theme-secondary-bg-color,#f3f5f8);margin-bottom:6px}"
        ".btn{padding:6px 12px;border:0;border-radius:8px;font-weight:600;cursor:pointer;"
        "background:var(--tg-theme-button-color,#2481cc);color:var(--tg-theme-button-text-color,#fff)}"
        ".btn.off{background:var(--tg-theme-bg-color,#fff);color:var(--tg-theme-text-color,#222)}"
        ".step{display:flex;align-items:center;gap:8px}"
    )
    body = (
        "<div class='hd'><span class='tt'>🎛 Панель завуча</span><span class='sub' id='st'></span></div>"
        "<div class='grid' id='G'></div>"
        "<div class='ctrl'><div><b>СанПиН</b><div class='sub'>Сложные предметы на 2–4 ур.</div></div>"
        "<button class='btn' id='bs' onclick='Q(\"cfg:sanpin\")'></button></div>"
        "<div class='ctrl'><div><b>Столовая</b><div class='sub'>Макс. классов на перемену</div></div>"
        "<div class='step'><button class='btn off' onclick='Q(\"cfg:tbl:-\")'>−</button>"
        "<b id='tb'></b><button class='btn' onclick='Q(\"cfg:tbl:+\")'>+</button></div></div>"
    )
    js = (
        "const W=window.TelegramWidget,G=document.getElementById('G'),bs=document.getElementById('bs'),"
        "tb=document.getElementById('tb'),st=document.getElementById('st');"
        "function R(){"
        "let d={};try{d=JSON.parse((W&&W.chatData)||'{}');}catch(e){}"
        "G.innerHTML=`<div class='card'><div class='val'>${d.cls||0}</div><div class='sub'>Классов</div></div>"
        "<div class='card'><div class='val'>${d.rm||0}</div><div class='sub'>Кабинетов</div></div>"
        "<div class='card'><div class='val'>${d.tch||0}</div><div class='sub'>Учителей</div></div>"
        "<div class='card'><div class='val'>${d.les||0}</div><div class='sub'>Уроков в сетке</div></div>`;"
        "bs.textContent=d.sanpin?'ВКЛ':'ВЫКЛ';bs.className='btn'+(d.sanpin?'':' off');"
        "tb.textContent=(d.tables||8)+' ст.';"
        "}"
        "window.Q=cmd=>{if(!W||!W.request)return;st.textContent='Сохраняю...';"
        "W.request(cmd).then(()=>{st.textContent='Сохранено';R();}).catch(()=>{st.textContent='Ошибка';});};"
        "if(W&&W.onEvent)W.onEvent('chatDataChanged',R);R();"
    )
    widget_html = _wrap_doc(css, body, js)
    caption = "🎛 Настройки генератора и статистика школы"
    return widget_html, caption, chat_data


def build_substitutions_widget(
    date_str: str,
    overrides: list[DailyOverride],
    absent_teachers: list[str],
    shortened: ShortenedDayConfig | None = None,
) -> tuple[str, str, str | None]:
    """Build interactive substitutions sheet widget with shift filter and pagination."""
    rows: list[list[object]] = []
    for ov in sorted(overrides, key=lambda o: (o.class_name, o.global_slot)):
        shift = get_shift_for_grade(parse_grade_from_class_name(ov.class_name))
        loc = ov.global_slot if shift == 1 else (ov.global_slot - 7)
        if ov.action == "cancel":
            detail = f"Отменён ({ov.reason})"
        elif ov.action == "move_out":
            detail = f"Перенесён ({ov.reason})"
        elif ov.is_split and ov.new_teacher_2:
            detail = f"{ov.new_teacher_1} ({ov.new_room_1}) / {ov.new_teacher_2} ({ov.new_room_2})"
        else:
            detail = f"{ov.new_teacher_1} · каб. {ov.new_room_1}"
        rows.append([shift, ov.class_name, loc, ov.action, ov.subject or "Урок", detail])

    abs_txt = ", ".join(absent_teachers) if absent_teachers else "нет"
    sh_badge = f"<span class='pill warn'>⏱ {shortened.lesson_minutes}м ≤{shortened.max_lessons}ур</span>" if shortened else ""
    body = (
        f"<div class='hd'><div><span class='tt'>📋 Замены на {html.escape(date_str)}</span> {sh_badge}</div></div>"
        f"<div class='sub' style='margin-bottom:6px'>🤒 Отсутствуют: {html.escape(abs_txt)}</div>"
        "<div class='tabs' id='T'></div>"
        "<div class='list' id='L'></div>"
        "<div class='tabs' id='P' style='margin-top:6px;margin-bottom:0'></div>"
    )
    js = (
        f"const D={_safe_json_for_script(rows)};let sf=0,pg=0;"
        "const T=document.getElementById('T'),L=document.getElementById('L'),P=document.getElementById('P');"
        "const I={replace:'🔄',cancel:'❌',move_in:'⬆️',move_out:'↕️'};"
        "function R(){"
        "T.innerHTML=[[0,'Все'],[1,'1 смена'],[2,'2 смена']].map(x=>`<button class='tab${sf===x[0]?' on':''}' onclick='F(${x[0]})'>${x[1]}</button>`).join('');"
        "const fl=sf?D.filter(r=>r[0]===sf):D,ps=6,tp=Math.max(1,Math.ceil(fl.length/ps));"
        "pg=Math.max(0,Math.min(pg,tp-1));const sl=fl.slice(pg*ps,(pg+1)*ps);"
        "L.innerHTML=sl.length?sl.map(r=>`<div class='row'>"
        "<div class='num'>${I[r[3]]||'•'}</div>"
        "<div class='mid'><div class='sb'><span class='pill'>${E(r[1])}</span> ${r[2]} ур. · ${r[3]==='cancel'||r[3]==='move_out'?`<s>${E(r[4])}</s>`:E(r[4])}</div>"
        "<div class='tc'>${E(r[5])}</div></div></div>`).join(''):`<div class='empty'>Изменений нет</div>`;"
        "P.innerHTML=tp>1?`<button class='tab' onclick='G(${pg-1})'>⬅️</button><button class='tab on'>${pg+1}/${tp}</button><button class='tab' onclick='G(${pg+1})'>➡️</button>`:'';"
        "}"
        "window.F=s=>{sf=s;pg=0;R();};window.G=p=>{pg=p;R();};R();"
    )
    widget_html = _wrap_doc("", body, js)
    caption = f"📋 Лист замен на {date_str}"
    return widget_html, caption, None
