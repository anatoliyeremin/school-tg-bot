function formatDdMm(isoDate) {
  const parts = String(isoDate || '').split('-');
  if (parts.length === 3) return `${parts[2]}.${parts[1]}`;
  return String(isoDate || '');
}

function formatDdMmYyyy(isoDate) {
  const parts = String(isoDate || '').split('-');
  if (parts.length === 3) return `${parts[2]}.${parts[1]}.${parts[0]}`;
  return String(isoDate || '');
}

function formatDateHuman(isoDate) {
  const m = String(isoDate || '').trim().match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) return String(isoDate || 'Выберите дату');
  const y = parseInt(m[1], 10);
  const mo = parseInt(m[2], 10);
  const dayNum = parseInt(m[3], 10);
  const dt = new Date(y, mo - 1, dayNum);
  const months = ['янв', 'фев', 'мар', 'апр', 'мая', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];
  const wds = ['Вс', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб'];
  return `${dayNum} ${months[mo - 1] || m[2]} ${y}, ${wds[dt.getDay()] || ''}`;
}

function formatSlotChipLabel(slotKey) {
  const dayNames = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт'];
  const [dRaw, sRaw] = String(slotKey || '').split(':');
  const d = parseInt(dRaw, 10);
  const s = parseInt(sRaw, 10);
  const dLbl = dayNames[d] || `Д${dRaw}`;
  if (!Number.isFinite(s)) return `${dLbl} ${slotKey}`;
  if (s <= 6) return `${dLbl} ${s} ур.`;
  if (s === 7) return `${dLbl} 7 ур./0(2см)`;
  if (s === 8) return `${dLbl} 8 ур./1(2см)`;
  return `${dLbl} ${s - 7} ур.(2см)`;
}

function buildAbsentPickerHtml() {
  const b = S.boot;
  const d = S.subsData;
  const aq = S.absentQuery.trim().toLowerCase();
  if (!S.absentDropdownOpen && !aq) return '';
  const absSet = new Set((d && d.absent_teachers) || []);
  const plannedSet = new Set(((d && d.planned_absences) || []).map(p => p.teacher_name));
  const forbSet = new Set(S.forbiddenTeachers || []);
  const list = b.teachers.filter(t => !aq || t.name.toLowerCase().includes(aq) || (t.subjects || []).some(s => s.toLowerCase().includes(aq)));
  const shown = aq ? list.slice(0, 15) : list;
  if (!shown.length) {
    return `<div id="absentDropdown" class="ac-dropdown" style="max-height:220px;overflow-y:auto"><div class="tch-subj" style="padding:10px 12px">Учителя не найдены</div></div>`;
  }
  const rows = shown.map(t => {
    let cls = 'ac-item';
    let attr = '';
    let statusBadge = '';
    if (S.dayPickMode === 'absent') {
      if (absSet.has(t.name)) {
        cls += ' sel-green';
        statusBadge = plannedSet.has(t.name)
          ? `<span class="ok-tag">🏖 Планово</span>`
          : `<span class="ok-tag">Отсутствует ✓</span>`;
      }
      attr = `data-toggle-absent="${esc(t.name)}"`;
    } else if (S.dayPickMode === 'forbidden') {
      if (forbSet.has(t.name)) {
        cls += ' on';
        statusBadge = `<span class="warn-tag" style="background:rgba(255,59,48,.14);color:var(--danger)">Запрет ✓</span>`;
      }
      attr = `data-toggle-forbidden="${esc(t.name)}"`;
    } else {
      if (S.manualTeacher === t.name) {
        cls += ' sel-green';
        statusBadge = `<span class="ok-tag">Выбран ✓</span>`;
      }
      attr = `data-pick-manual-teacher="${esc(t.name)}"`;
    }
    const subj = (t.subjects || []).slice(0, 3).join(', ');
    return `
      <button type="button" class="${cls}" ${attr}>
        <div style="min-width:0;flex:1">
          <div class="tch-name">${esc(t.name)}</div>
          ${subj ? `<div class="tch-subj">${esc(subj)}</div>` : ''}
        </div>
        ${statusBadge}
      </button>`;
  }).join('');
  const moreHint = aq && list.length > 15
    ? `<div class="tch-subj" style="padding:7px 12px;border-top:0.5px solid var(--sep)">Показаны первые 15 из ${list.length}</div>`
    : '';
  return `<div id="absentDropdown" class="ac-dropdown" style="max-height:220px;overflow-y:auto">${rows}${moreHint}</div>`;
}

function renderDayRuleChipsHtml() {
  const d = S.subsData;
  const abs = (d && Array.isArray(d.absent_teachers)) ? d.absent_teachers : [];
  const planned = (d && Array.isArray(d.planned_absences)) ? d.planned_absences : [];
  const plannedNames = new Set(planned.map(pa => pa.teacher_name));
  const chips = [];

  planned.forEach(pa => {
    const rangeTxt = `${formatDdMm(pa.date_from)}–${formatDdMm(pa.date_to)}`;
    const reasonTxt = pa.reason ? ` · ${pa.reason}` : '';
    chips.push(`<span class="day-chip short">🏖 ${esc(pa.teacher_name)}${esc(reasonTxt)} (${esc(rangeTxt)})</span>`);
  });

  abs.forEach(t => {
    if (plannedNames.has(t)) return;
    chips.push(`<button type="button" class="day-chip absent" data-toggle-absent="${esc(t)}">🤒 ${esc(t)} ✕</button>`);
  });

  (S.forbiddenTeachers || []).forEach(t => {
    chips.push(`<button type="button" class="day-chip forbidden" data-remove-forbidden="${esc(t)}">🚫 Не на замену: ${esc(t)} ✕</button>`);
  });

  if (d && d.shortened) {
    chips.push(`<button type="button" class="day-chip short" data-action="clearShortened">⏱ Сокр. день ${Number(d.shortened.lesson_minutes)}м/${Number(d.shortened.max_lessons)}ур ✕</button>`);
  }

  (S.cancelSlots || []).forEach(c => {
    chips.push(`<button type="button" class="day-chip absent" data-remove-cancel-slot="${esc(c.class_name)}" data-gslot="${Number(c.global_slot)}">🗑 Снять: ${esc(c.class_name)} ${Number(c.local_slot)} ур. ✕</button>`);
  });

  (S.pinnedSubstitutes || []).forEach(p => {
    const grp = Number(p.group || 1);
    chips.push(`<button type="button" class="day-chip pin" data-remove-pinned="${esc(p.class_name)}" data-gslot="${Number(p.global_slot)}" data-grp="${grp}">📌 ${esc(p.class_name)} ${Number(p.local_slot)} ур. (гр.${grp}) → ${esc(p.teacher)} ✕</button>`);
  });

  if (!chips.length) return '';
  return `
    <div class="card" style="padding:10px 14px">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px">
        <div style="font-size:11.5px;font-weight:600;color:var(--subtitle)">Активные условия на день (нажмите ✕ для снятия):</div>
        <button type="button" class="jump-btn" data-action="openPlannedAbsences">🏖 Отпуска →</button>
      </div>
      <div class="chips" style="margin-top:0">${chips.join('')}</div>
    </div>`;
}

function inferDaySlotGroup(lesson, absSet) {
  if (!lesson || !lesson.is_split) return 1;
  const t1Abs = absSet.has(lesson.teacher_1);
  const t2Abs = Boolean(lesson.teacher_2 && absSet.has(lesson.teacher_2));
  if (t2Abs && !t1Abs) return 2;
  if (t1Abs && !t2Abs) return 1;
  return S.manualGroup === 2 ? 2 : 1;
}

function buildDayCandidatesHtml() {
  const dc = S.dayCandidates;
  if (!dc) return '';
  const renderCandList = (list, isAll) => list.map(c => {
    const slotsStr = (c.available_local_slots || []).join(', ');
    const isSel = S.selectedCandidate === c.teacher_name;
    const warns = (c.warnings || []).map(w => `<span class="warn-tag">${E(w)}</span>`).join(' ');
    const badge = isAll
      ? `<span class="ok-tag">все ${c.total_requested} ур.</span>`
      : `<span class="warn-tag">ур.: ${E(slotsStr)}</span>`;
    return `
      <button class="tch-row${isSel ? ' sel-green' : ''}" data-select-cand="${E(c.teacher_name)}">
        <div>
          <div class="tch-name">${E(c.teacher_name)}</div>
          <div style="display:flex;flex-wrap:wrap;gap:4px;margin-top:3px">${badge} ${warns}</div>
        </div>
        <span class="room-pill">${c.current_day_hours}/${c.max_hours_per_day} ур.</span>
      </button>`;
  }).join('');

  const confirmBar = S.selectedCandidate ? `
    <div style="padding:10px 14px;border-top:0.5px solid var(--sep);display:flex;justify-content:space-between;align-items:center;gap:8px;background:var(--accent-soft)">
      <div style="font-size:13px"><b>${E(S.selectedCandidate)}</b></div>
      <button class="btn" data-action="confirmReplace">Подтвердить замену</button>
    </div>` : '';

  const allHtml = dc.all_lessons.length
    ? `<div class="section-hdr" style="padding-top:10px">Могут взять все уроки (${dc.all_lessons.length})</div>${renderCandList(dc.all_lessons, true)}`
    : '';
  const partHtml = dc.partial_lessons.length
    ? `<div class="section-hdr" style="padding-top:10px">Могут взять часть уроков (${dc.partial_lessons.length})</div>${renderCandList(dc.partial_lessons, false)}`
    : '';
  const noneHtml = (!allHtml && !partHtml)
    ? `<div class="tch-subj" style="padding:14px">Нет свободных кандидатов без накладок по времени.</div>`
    : '';

  return `<div id="dayCandidatesCard" class="card">${allHtml}${partHtml}${noneHtml}${confirmBar}</div>`;
}

function buildDaySubsViewHtml() {
  const b = S.boot;
  const d = S.subsData;
  const dayLessons = (S.dayData && S.dayData.lessons) || [];
  const absSet = new Set((d && d.absent_teachers) || []);
  const forbSet = new Set(S.forbiddenTeachers || []);
  const totalPickedTeachers = absSet.size + forbSet.size + (S.manualTeacher ? 1 : 0);

  const pickerModeHints = {
    absent: 'Отметьте учителей, которые отсутствуют весь день.',
    forbidden: 'Эти учителя не будут назначаться авто-заменой при сборке.',
    manual: 'Выберите учителя для прямой замены или закрепления на сборку.',
  };

  const picker = S.showTeacherPicker ? `
    <div style="margin-top:10px">
      <div class="seg" style="margin-bottom:6px">
        <button class="${S.dayPickMode === 'absent' ? 'on' : ''}" data-day-pick-mode="absent">Заболели</button>
        <button class="${S.dayPickMode === 'forbidden' ? 'on' : ''}" data-day-pick-mode="forbidden">Не на замену</button>
        <button class="${S.dayPickMode === 'manual' ? 'on' : ''}" data-day-pick-mode="manual">Ручная замена</button>
      </div>
      <div class="tch-subj" style="margin-bottom:6px">${esc(pickerModeHints[S.dayPickMode] || '')}</div>
      <div id="absentAcWrap" style="position:relative">
        <div class="search-wrap" style="margin-bottom:4px">
          ${SEARCH_SVG}
          <input id="absentSearch" class="search" type="search" placeholder="Найти учителя по имени..." value="${esc(S.absentQuery)}" autocomplete="off" />
        </div>
        <div id="absentPickerList">${buildAbsentPickerHtml()}</div>
      </div>
    </div>` : '';

  const shActive = Boolean(d && d.shortened);
  const _now = new Date();
  const _todayStr = `${_now.getFullYear()}-${String(_now.getMonth() + 1).padStart(2, '0')}-${String(_now.getDate()).padStart(2, '0')}`;
  const _dates = (b && Array.isArray(b.dates)) ? b.dates : [];
  const _tomorrowDate = (_dates[0] === _todayStr && _dates[1]) ? _dates[1] : (_dates[0] || '');
  const _selParts = String(S.selectedDate || '').split('-');
  const _ddmm = _selParts.length === 3 ? `${_selParts[2]}.${_selParts[1]}` : S.selectedDate;
  const _buildBtnLabel = S.selectedDate && S.selectedDate === _tomorrowDate
    ? '✨ Сделать расписание на завтра'
    : `✨ Сделать расписание на ${_ddmm}`;

  const builtinPresetsFallback = [
    { id: 'builtin_mon', name: 'Понедельник (40 мин + классный час)' },
    { id: 'builtin_regular', name: 'Вт–Пт (40 мин, стандарт)' },
    { id: 'builtin_short_30', name: 'Сокращённый (30 мин)' },
    { id: 'builtin_short_35', name: 'Предпраздничный (35 мин)' },
  ];
  const bellPresets = (S.bellsData && Array.isArray(S.bellsData.presets) && S.bellsData.presets.length)
    ? S.bellsData.presets
    : builtinPresetsFallback;
  const dailyPresets = (S.bellsData && S.bellsData.daily_presets) || {};
  const activeDailyPreset = dailyPresets[S.selectedDate] || '';
  const bellPresetSelectHtml = `
    <select id="dayBellPresetSelect" class="sel" aria-label="Режим звонков на дату">
      <option value=""${!activeDailyPreset ? ' selected' : ''}>🔔 Звонки: по умолчанию</option>
      ${bellPresets.map(p => `<option value="${esc(p.id)}"${activeDailyPreset === p.id ? ' selected' : ''}>🔔 ${esc(p.name)}</option>`).join('')}
    </select>`;

  const controls = `
    <div class="card" style="padding:12px 14px">
      <div style="display:flex;gap:7px;flex-wrap:wrap;align-items:center">
        <button class="btn" data-action="buildDaySchedule">${esc(_buildBtnLabel)}</button>
        <button class="btn sec" data-action="togglePicker">Учителя (${totalPickedTeachers})</button>
        <button class="btn sec" data-action="exportDayExcel">📥 Excel на день</button>
        <button class="btn sec" data-action="exportDayPdf">📄 PDF на день</button>
        <button class="btn sec" data-action="openPlannedAbsences">🏖 Отпуска</button>
        <button class="btn sec" data-action="broadcastSubs">📢 Разослать</button>
        <button class="btn sec" data-action="toggleShortened" data-enable="${shActive ? 'false' : 'true'}">${shActive ? '⏱ Обычный день' : '⏱ Сокр. 30м/4ур'}</button>
        ${bellPresetSelectHtml}
        <button class="btn danger" data-action="clearSubs">🗑 Сбросить всё</button>
      </div>
      ${picker}
    </div>`;

  const chipsCardHtml = renderDayRuleChipsHtml();

  const _lb = (S.lastDayBuild && S.lastDayBuild.date === S.selectedDate) ? S.lastDayBuild : null;
  const _lbSt = (_lb && _lb.stats) ? _lb.stats : null;
  const _lbNotes = (_lb && Array.isArray(_lb.notes)) ? _lb.notes.slice(0, 6) : [];
  const buildSummaryHtml = _lb ? `
    <div class="card" style="padding:10px 14px;border-left:3px solid var(--accent)">
      <div style="font-size:13px;font-weight:700;margin-bottom:4px">Собрано расписание на ${esc(_ddmm)}</div>
      ${_lbSt ? `<div style="font-size:12.5px;color:var(--subtitle);margin-bottom:${_lbNotes.length ? '6px' : '4px'}">Замен: <b>${_lbSt.replaced ?? 0}</b> · Переносов: <b>${_lbSt.moved ?? 0}</b> · Снятий: <b>${(_lbSt.cancelled ?? 0) + (_lbSt.partial_cancelled ?? 0)}</b> · Время: <b>${_lbSt.solve_time_sec ?? 0}с</b></div>` : ''}
      ${_lbNotes.length ? `<div style="font-size:12px;line-height:1.45;margin-bottom:4px">${_lbNotes.map(n => `<div>${esc(n)}</div>`).join('')}</div>` : ''}
      <div style="font-size:11.5px;color:var(--subtitle)">Годовая сетка и другие дни недели не изменены.</div>
    </div>` : '';

  const targetLessons = absSet.size
    ? dayLessons.filter(l => absSet.has(l.teacher_1) || (l.is_split && absSet.has(l.teacher_2)))
    : (S.selectedDayClasses.length ? dayLessons.filter(l => S.selectedDayClasses.includes(l.class_name)) : []);

  const involvedClasses = Array.from(new Set(
    (absSet.size ? targetLessons : dayLessons).map(l => l.class_name)
  )).sort();

  const lessonByKey = new Map(dayLessons.map(l => [`${l.class_name}:${l.global_slot}`, l]));
  const hasSplitChoice = S.selectedDaySlots.some(sp => {
    const les = lessonByKey.get(`${sp.class_name}:${sp.global_slot}`);
    if (!les || !les.is_split) return false;
    const t1Abs = absSet.has(les.teacher_1);
    const t2Abs = Boolean(les.teacher_2 && absSet.has(les.teacher_2));
    return (t1Abs && t2Abs) || (!t1Abs && !t2Abs);
  });

  const manualBannerHtml = S.manualTeacher ? `
    <div class="detail-card" style="border-left:3px solid #22c55e">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px">
        <div style="font-size:13px">Ручная замена: <b>${esc(S.manualTeacher)}</b></div>
        <button type="button" class="jump-btn" data-action="clearManualTeacher">✕ Сбросить</button>
      </div>
      ${hasSplitChoice ? `
        <div style="display:flex;align-items:center;gap:6px;margin-bottom:8px">
          <span class="tch-subj" style="margin-top:0">Подгруппа:</span>
          <button type="button" class="tag-pill${S.manualGroup === 1 ? ' on' : ''}" style="padding:3px 9px;font-size:12px" data-set-pin-group="1">1 гр.</button>
          <button type="button" class="tag-pill${S.manualGroup === 2 ? ' on' : ''}" style="padding:3px 9px;font-size:12px" data-set-pin-group="2">2 гр.</button>
        </div>` : ''}
      ${S.selectedDaySlots.length ? `
        <div style="display:flex;gap:7px;flex-wrap:wrap">
          <button type="button" class="btn" style="padding:6px 11px;font-size:12px" data-action="applyManualReplace">✅ Поставить замену (${S.selectedDaySlots.length})</button>
          <button type="button" class="btn sec" style="padding:6px 11px;font-size:12px" data-action="addPinnedSubstitutes">📌 Закрепить замену на сборку</button>
        </div>` : `<div class="tch-subj">Отметьте уроки ниже, чтобы назначить замену сейчас или закрепить её на сборку дня.</div>`}
    </div>` : '';

  const classPillsHtml = involvedClasses.length ? `
    <div class="card" style="padding:10px 14px">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:7px;gap:8px">
        <span style="font-size:12.5px;font-weight:600;color:var(--subtitle)">Классы (зелёным — выбранные):</span>
        <button class="jump-btn" data-action="noReplacement">Оставить без замены</button>
      </div>
      <div class="chips" style="margin-top:0">${involvedClasses.map(cn => {
        const isClsSel = S.selectedDayClasses.includes(cn);
        return `<button class="pick-item${isClsSel ? ' sel-green' : ''}" style="padding:5px 10px" data-toggle-day-class="${esc(cn)}">${esc(cn)}</button>`;
      }).join('')}</div>
    </div>` : '';

  const slotKey = (cn, gs) => `${cn}:${gs}`;
  const selectedKeys = new Set(S.selectedDaySlots.map(s => slotKey(s.class_name, s.global_slot)));
  const cancelKeys = new Set((S.cancelSlots || []).map(c => slotKey(c.class_name, c.global_slot)));
  const pinKeys = new Set((S.pinnedSubstitutes || []).map(p => slotKey(p.class_name, p.global_slot)));

  const slotActionsBar = S.selectedDaySlots.length ? `
    <div style="display:flex;gap:6px;flex-wrap:wrap;padding:0 2px 8px">
      <button class="btn" style="padding:6px 11px;font-size:12px" data-action="findCandidates">Подобрать замену (${S.selectedDaySlots.length})</button>
      <button class="btn sec" style="padding:6px 11px;font-size:12px" data-action="addCancelSlots">🚫 Снять при сборке</button>
      ${S.manualTeacher ? `<button class="btn sec" style="padding:6px 11px;font-size:12px" data-action="addPinnedSubstitutes">📌 Закрепить замену на сборку</button>` : ''}
      <button class="btn danger" style="padding:6px 11px;font-size:12px" data-action="noReplacement">Без замены</button>
    </div>` : '';

  const lessonsHtml = targetLessons.length ? `
    <div style="display:flex;justify-content:space-between;align-items:center;padding:4px 4px 7px">
      <span class="section-hdr" style="padding:0">Уроки (${targetLessons.length})</span>
      <button class="jump-btn" data-action="selectAllDaySlots">Выбрать все</button>
    </div>
    ${slotActionsBar}
    <div class="card">${targetLessons.map(l => {
      const k = slotKey(l.class_name, l.global_slot);
      const isSel = selectedKeys.has(k);
      const grp = l.is_split ? inferDaySlotGroup(l, absSet) : 0;
      const tch = l.is_split && l.teacher_2 ? `${l.teacher_1} / ${l.teacher_2}` : l.teacher_1;
      const statusBadge = lessonStatusBadgeHtml(l);
      const ruleTag = cancelKeys.has(k)
        ? `<span class="warn-pill" style="background:rgba(255,59,48,.14);color:var(--danger)">Снять при сборке</span>`
        : (pinKeys.has(k) ? `<span class="ok-tag">Закреплено</span>` : '');
      return `
        <button class="tch-row${isSel ? ' sel-green' : ''}" data-toggle-day-slot="${esc(l.class_name)}" data-gslot="${l.global_slot}" data-grp="${grp}">
          <div style="min-width:0;flex:1">
            <div class="les-title-row">
              <span class="cls-tag">${esc(l.class_name)}</span>
              <span class="tch-name">${Number(l.local_slot)} ур. · ${esc(lessonSubjLabel(l))}</span>
              ${statusBadge}
              ${ruleTag}
            </div>
            <div class="tch-subj">${esc(l.time)} · ${esc(tch)} · каб. ${esc(l.room_1)}</div>
          </div>
          <span class="room-pill">${isSel ? '✓' : 'Выбрать'}</span>
        </button>`;
    }).join('')}</div>` : `<div class="empty" style="padding:18px 14px">Нажмите «Учителя» выше, чтобы отметить заболевших или настроить ограничения, либо выберите классы выше для точечных правок.</div>`;

  return controls + chipsCardHtml + buildSummaryHtml + manualBannerHtml + classPillsHtml + lessonsHtml + buildDayCandidatesHtml();
}

function buildDayCurrentListHtml() {
  const dd = S.dayData;
  if (!dd || !Array.isArray(dd.lessons)) return `<div class="empty">Нет данных уроков на выбранную дату</div>`;
  const q = (S.currentDayQuery || '').trim().toLowerCase();
  const list = dd.lessons.filter(l => {
    if (S.currentDayShift && l.shift !== S.currentDayShift) return false;
    if (!q) return true;
    return [
      l.class_name,
      l.subject,
      l.subject_2,
      l.teacher_1,
      l.teacher_2,
      l.room_1,
      l.room_2,
      l.substitution_note,
    ].some(v => String(v || '').toLowerCase().includes(q));
  });
  if (!list.length) return `<div class="empty">Уроки по выбранному фильтру не найдены</div>`;
  return `<div class="card">${list.map(l => {
    const isNoRep = isNoReplacementNote(l.substitution_note);
    const rowBg = isNoRep
      ? 'background:rgba(255,59,48,0.08)'
      : (l.is_substituted ? 'background:var(--warn-bg)' : '');
    const tch = l.is_split && l.teacher_2
      ? `1 гр: ${l.teacher_1} (каб. ${l.room_1}) · 2 гр: ${l.teacher_2} (каб. ${l.room_2})`
      : `${l.teacher_1} · каб. ${l.room_1}`;
    return `
      <div class="simple-row" style="align-items:flex-start;${rowBg}">
        <div class="time-col" style="width:52px;flex:0 0 52px">
          <span class="t-start">${Number(l.local_slot)} ур.</span>
          <span class="t-end">${esc(l.time)}</span>
        </div>
        <div class="les-mid">
          <div class="les-title-row">
            <span class="cls-tag">${esc(l.class_name)}</span>
            <span class="les-subj">${esc(lessonSubjLabel(l))}</span>
            ${lessonStatusBadgeHtml(l)}
          </div>
          <div class="les-sub">${esc(tch)}</div>
          ${l.substitution_note ? `<div class="drawer-note" style="margin-top:2px">${esc(l.substitution_note)}</div>` : ''}
        </div>
        <span class="room-pill">${Number(l.shift)} см.</span>
      </div>`;
  }).join('')}</div>`;
}

function buildDayCurrentViewHtml() {
  const dd = S.dayData;
  if (!dd) return `<div class="empty">Загрузка уроков дня…</div>`;
  const sh = dd.shortened || (S.subsData && S.subsData.shortened);
  const ovCount = Number(dd.overrides_count ?? (S.subsData ? S.subsData.overrides.length : 0));
  return `
    <div class="meta-strip" style="justify-content:space-between;padding-bottom:10px">
      <div style="display:flex;flex-wrap:wrap;align-items:center;gap:6px">
        <span>${esc(dd.day_name || '')} · ${esc(dd.date || S.selectedDate)} · Правок: <b>${ovCount}</b></span>
        ${sh ? `<span class="warn-pill">⏱ Сокр. ${Number(sh.lesson_minutes)}м/${Number(sh.max_lessons)}ур</span>` : ''}
      </div>
      <div style="display:flex;gap:6px;flex-wrap:wrap">
        <button class="btn sec" style="padding:6px 10px;font-size:12px" data-action="exportDayExcel">📥 Excel на день</button>
        <button class="btn sec" style="padding:6px 10px;font-size:12px" data-action="exportDayPdf">📄 PDF на день</button>
      </div>
    </div>
    <div class="seg">
      <button class="${S.currentDayShift === 0 ? 'on' : ''}" data-current-shift="0">Все</button>
      <button class="${S.currentDayShift === 1 ? 'on' : ''}" data-current-shift="1">1 смена</button>
      <button class="${S.currentDayShift === 2 ? 'on' : ''}" data-current-shift="2">2 смена</button>
    </div>
    <div class="search-wrap">
      ${SEARCH_SVG}
      <input id="currentDaySearch" class="search" type="search" placeholder="Поиск класса, предмета или учителя..." value="${esc(S.currentDayQuery)}" />
    </div>
    <div id="currentDayLessonsList">${buildDayCurrentListHtml()}</div>`;
}

function buildDaySwapViewHtml() {
  const b = S.boot;
  const dayLessons = (S.dayData && S.dayData.lessons) || [];
  const clsName = S.swapClass || (b.classes[0] ? b.classes[0].name : '');
  const clsLessons = dayLessons.filter(l => l.class_name === clsName);

  const clsOptions = b.classes.map(c =>
    `<option value="${E(c.name)}"${c.name === clsName ? ' selected' : ''}>${E(c.name)} класс (${c.shift} см.)</option>`
  ).join('');

  const selSet = new Set(S.swapSlots);
  const canSwap = S.swapSlots.length === 2;
  const swapBar = canSwap ? `
    <div class="detail-card sel-green" style="display:flex;justify-content:space-between;align-items:center;gap:8px">
      <div style="font-size:13px"><b>Обменять выбранные 2 урока местами?</b><div class="tch-subj">Проверка занятости учителей и кабинетов</div></div>
      <button class="btn" data-action="doSwap">Поменять</button>
    </div>` : '';

  const rows = clsLessons.length ? `<div class="card">${clsLessons.map(l => {
    const isSel = selSet.has(l.global_slot);
    const tch = l.is_split && l.teacher_2 ? `${l.teacher_1} / ${l.teacher_2}` : l.teacher_1;
    return `
      <button class="tch-row${isSel ? ' sel-green' : ''}" data-swap-slot="${l.global_slot}">
        <div>
          <div class="tch-name">${l.local_slot} ур. · ${E(lessonSubjLabel(l))}</div>
          <div class="tch-subj">${E(l.time)} · ${E(tch)} · каб. ${E(l.room_1)}</div>
        </div>
        <span class="room-pill">${isSel ? 'Выбран' : 'Выбрать'}</span>
      </button>`;
  }).join('')}</div>` : `<div class="empty">У класса ${E(clsName)} нет уроков на выбранную дату.</div>`;

  return `
    <div class="select-wrap">
      <select id="swapClassSelect" class="hig-select" aria-label="Класс для перестановки">${clsOptions}</select>
      ${CHEVRON_SVG}
    </div>
    <div class="meta-strip"><span>Выберите 2 урока в списке ниже, чтобы поменять их местами внутри дня (годовая сетка не меняется)</span></div>
    ${swapBar}
    ${rows}`;
}

function buildCustomCalendarPopupHtml() {
  const b = S.boot;
  const year = Number(S.calYear) || 2026;
  const month = Math.min(12, Math.max(1, Number(S.calMonth) || 12));
  const monthsRu = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь', 'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'];
  const yearsList = Array.from(new Set([2025, 2026, 2027, 2028, year])).sort((a, b2) => a - b2);

  const monthOpts = monthsRu.map((mName, idx) =>
    `<option value="${idx + 1}"${month === (idx + 1) ? ' selected' : ''}>${esc(mName)}</option>`
  ).join('');
  const yearOpts = yearsList.map(y =>
    `<option value="${y}"${year === y ? ' selected' : ''}>${y}</option>`
  ).join('');

  const now = new Date();
  const todayIso = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
  const calMeta = (b && b.calendar_meta) || {};
  const periods = Array.isArray(calMeta.periods) ? calMeta.periods : [];
  const holidayPeriods = periods.filter(p => p && p.kind === 'holiday');
  const compRaw = calMeta.compensation_days || {};
  const compMap = new Map();
  if (Array.isArray(compRaw)) {
    compRaw.forEach(c => {
      if (typeof c === 'string' && c.trim()) compMap.set(c.trim(), 'Учебный день за Пн');
      else if (c && c.date) compMap.set(c.date, c.label || 'Учебный день за Пн');
    });
  } else if (compRaw && typeof compRaw === 'object') {
    Object.keys(compRaw).forEach(k => {
      const info = compRaw[k];
      compMap.set(k, (info && info.label) || 'Учебный день за Пн');
    });
  }
  const activity = (S.dayData && S.dayData.day_activity) || (b && b.day_activity) || {};

  const firstWd = (new Date(year, month - 1, 1).getDay() + 6) % 7;
  const daysInMonth = new Date(year, month, 0).getDate();
  const cells = [];
  for (let i = 0; i < firstWd; i += 1) {
    cells.push(`<div class="cal-day empty"></div>`);
  }
  for (let dNum = 1; dNum <= daysInMonth; dNum += 1) {
    const iso = `${year}-${String(month).padStart(2, '0')}-${String(dNum).padStart(2, '0')}`;
    const wd = (firstWd + dNum - 1) % 7;
    const isWknd = wd >= 5;
    const isToday = iso === todayIso;
    const isSel = iso === S.selectedDate;
    const holPeriod = holidayPeriods.find(p => iso >= p.start && iso <= p.end);
    const compLabel = compMap.get(iso);
    const tags = Array.isArray(activity[iso]) ? activity[iso] : [];
    const cls = [
      'cal-day',
      isWknd ? 'wknd' : '',
      holPeriod ? 'hol' : '',
      compLabel ? 'comp' : '',
      isToday ? 'today' : '',
      isSel ? 'sel' : '',
    ].filter(Boolean).join(' ');
    const titleParts = [];
    if (holPeriod && holPeriod.title) titleParts.push(holPeriod.title);
    if (compLabel) titleParts.push(compLabel);
    if (tags.length) titleParts.push(`Активность: ${tags.join(', ')}`);
    const dotsHtml = tags.length
      ? `<span class="cal-dots">${tags.slice(0, 4).map(t => `<span class="cal-dot ${esc(t)}"></span>`).join('')}</span>`
      : `<span class="cal-dots"></span>`;
    cells.push(`<button type="button" class="${cls}" data-cal-pick="${iso}"${titleParts.length ? ` title="${esc(titleParts.join(' · '))}"` : ''}><span>${dNum}</span>${dotsHtml}</button>`);
  }

  return `
    <div id="customCalPopup" class="cal-popup">
      <div class="cal-header">
        <button type="button" class="btn-mini" data-action="calPrevMonth" aria-label="Предыдущий месяц">‹</button>
        <div class="cal-nav">
          <select id="calMonthSelect" class="sel" aria-label="Месяц">${monthOpts}</select>
          <select id="calYearSelect" class="sel" aria-label="Год">${yearOpts}</select>
        </div>
        <button type="button" class="btn-mini" data-action="calNextMonth" aria-label="Следующий месяц">›</button>
      </div>
      <div class="cal-weekdays">
        <span>Пн</span><span>Вт</span><span>Ср</span><span>Чт</span><span>Пт</span><span>Сб</span><span>Вс</span>
      </div>
      <div class="cal-grid">${cells.join('')}</div>
      <div class="cal-quick">
        <button type="button" class="btn-mini" data-cal-quick="today">Сегодня</button>
        <button type="button" class="btn-mini" data-cal-quick="tomorrow">Завтра</button>
        <button type="button" class="btn-mini" data-cal-quick="next_mon">След. Пн</button>
      </div>
    </div>`;
}

function renderSubs() {
  const b = S.boot;
  const d = S.subsData;
  const baseDates = (b && Array.isArray(b.dates)) ? b.dates : [];
  const dateOptions = (S.selectedDate && !baseDates.includes(S.selectedDate))
    ? [S.selectedDate, ...baseDates]
    : baseDates;
  const quickDates = baseDates.slice(0, 5);
  const quickDateChips = quickDates.length ? `
    <div class="chips" style="margin-top:0;margin-bottom:10px">
      ${quickDates.map(dt => `<button type="button" class="tag-pill${S.selectedDate === dt ? ' on' : ''}" data-pick-sub-date="${esc(dt)}">${esc(formatDdMm(dt))}</button>`).join('')}
    </div>` : '';
  const dateSelect = `
    <div class="cal-wrap">
      <div class="date-row">
        <button type="button" class="cal-trigger" id="calPickerTrigger" data-action="toggleCalPopup">📅 ${esc(formatDateHuman(S.selectedDate))} ▾</button>
        <div class="select-wrap">
          <select id="subDateSelect" class="hig-select" aria-label="Дата замен">
            ${dateOptions.map(dt => `<option value="${esc(dt)}"${S.selectedDate === dt ? ' selected' : ''}>Дата: ${esc(dt)}</option>`).join('')}
          </select>
          ${CHEVRON_SVG}
        </div>
        <input type="date" id="dayDatePicker" class="hig-input cal-date-compact" value="${esc(S.selectedDate || '')}" aria-label="Выбрать дату" />
      </div>
      ${S.calOpen ? buildCustomCalendarPopupHtml() : ''}
    </div>
    ${quickDateChips}`;

  if (!d) return dateSelect + `<div class="empty">Загрузка данных дня…</div>`;

  const isAdmin = Boolean(b.user && b.user.is_admin);
  const absTxt = (d.absent_teachers || []).length ? d.absent_teachers.join(', ') : 'нет';
  const filtered = S.subsShift ? d.overrides.filter(o => o.shift === S.subsShift) : d.overrides;
  const actLabel = { replace: 'Замена', cancel: 'Отмена', move_in: 'Перенос', move_out: 'Сдвиг' };

  const listHtml = filtered.length ? `<div class="card">${filtered.map(o => {
    const gSlot = Number(o.global_slot ?? (o.shift === 2 ? Number(o.local_slot) + 7 : Number(o.local_slot)));
    const isNoRep = o.action === 'cancel' || Boolean(o.cancelled_group);
    const subjTxt = lessonSubjLabel(o) || 'Урок';
    const subjHtml = (o.action === 'cancel' || o.action === 'move_out') ? `<s>${esc(subjTxt)}</s>` : esc(subjTxt);
    const detail = o.action === 'cancel'
      ? (o.cancelled_group ? `Отменён (${o.cancelled_group} гр.: ${o.reason})` : `Отменён (${o.reason})`)
      : o.action === 'move_out' ? `Перенесён (${o.reason})`
      : (o.is_split && o.new_teacher_2) ? `${o.new_teacher_1} (${o.new_room_1}) / ${o.new_teacher_2} (${o.new_room_2})`
      : `${o.new_teacher_1 || ''} · каб. ${o.new_room_1 || ''}`;
    const statusPill = isNoRep
      ? `<span class="warn-pill" style="background:rgba(255,59,48,.14);color:var(--danger)">Без замены</span>`
      : `<span class="room-pill">${esc(actLabel[o.action] || o.action)}</span>`;
    const delBtn = isAdmin
      ? `<button type="button" class="jump-btn" style="color:var(--danger);padding:4px 8px" data-del-override="1" data-cls="${esc(o.class_name)}" data-slot="${gSlot}" aria-label="Удалить правку">✕</button>`
      : '';
    return `
      <div class="simple-row" style="align-items:flex-start">
        <span class="bell-slot">${esc(o.class_name)} · ${Number(o.local_slot)} ур.</span>
        <div class="les-mid">
          <div class="les-subj">${subjHtml}</div>
          <div class="les-sub">${esc(detail)}</div>
        </div>
        <div style="display:flex;align-items:center;gap:6px;flex:0 0 auto">
          ${statusPill}
          ${delBtn}
        </div>
      </div>`;
  }).join('')}</div>` : `<div class="empty">Замен и изменений на ${esc(d.date)} пока нет</div>`;

  const summaryHtml = `
    <div class="meta-strip" style="padding-bottom:10px">
      <span>Отсутствуют: <b style="color:var(--text)">${esc(absTxt)}</b></span>
      ${d.affected_count ? `<span class="warn-pill" style="background:rgba(255,59,48,.14);color:var(--danger)">Не распределено: ${d.affected_count}</span>` : ''}
      ${d.shortened ? `<span class="warn-pill">Сокр. ${d.shortened.lesson_minutes}м, до ${d.shortened.max_lessons} ур.</span>` : ''}
    </div>
    <div class="seg">
      <button class="${S.subsShift === 0 ? 'on' : ''}" data-subs-shift="0">Все</button>
      <button class="${S.subsShift === 1 ? 'on' : ''}" data-subs-shift="1">1 смена</button>
      <button class="${S.subsShift === 2 ? 'on' : ''}" data-subs-shift="2">2 смена</button>
    </div>
    ${listHtml}`;

  if (!isAdmin) {
    return dateSelect + `
      <div style="margin-bottom:10px;display:flex;gap:7px;flex-wrap:wrap">
        <button class="btn sec" data-action="exportDayPdf">📄 PDF на день</button>
      </div>` + summaryHtml;
  }

  const subTabs = `
    <div class="seg scroll-seg">
      <button class="${S.daySubTab === 'subs' ? 'on' : ''}" data-day-sub-tab="subs">Сборка</button>
      <button class="${S.daySubTab === 'current' ? 'on' : ''}" data-day-sub-tab="current">Текущий день</button>
      <button class="${S.daySubTab === 'list' ? 'on' : ''}" data-day-sub-tab="list">Правки (${d.overrides.length})</button>
      <button class="${S.daySubTab === 'swap' ? 'on' : ''}" data-day-sub-tab="swap">Обмен</button>
    </div>`;

  let subBody = '';
  if (S.daySubTab === 'subs') subBody = buildDaySubsViewHtml();
  else if (S.daySubTab === 'current') subBody = buildDayCurrentViewHtml();
  else if (S.daySubTab === 'swap') subBody = buildDaySwapViewHtml();
  else subBody = `
    <div style="margin-bottom:10px;display:flex;gap:7px;flex-wrap:wrap">
      <button class="btn sec" data-action="exportDayExcel">📥 Excel на день</button>
      <button class="btn sec" data-action="exportDayPdf">📄 PDF на день</button>
      <button class="btn" data-action="broadcastSubs">📢 Разослать</button>
      <button class="btn danger" data-action="clearSubs">🗑 Сбросить всё</button>
    </div>
    ${summaryHtml}`;

  return dateSelect + subTabs + subBody;
}

