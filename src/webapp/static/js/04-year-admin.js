function buildYearListHtml() {
  const y = S.yearData;
  if (!y) return `<div class="empty">Загрузка справочников…</div>`;
  const q = S.yearQuery.trim().toLowerCase();

  const ed = S.yearEditObj;
  const isInlineEdit = Boolean(ed && !ed.isNew);
  const inlineBlock = itemHtml => `<div class="inline-editor-wrap">${itemHtml}</div>`;

  if (S.yearTab === 'classes') {
    const list = y.classes.filter(c => !q || c.name.toLowerCase().includes(q));
    return list.length ? `<div class="card">${list.map(c => {
      const matched = isInlineEdit && ed.kind === 'class' && ed.data && ed.data.name === c.name;
      return `
      <div class="simple-row">
        <div>
          <div style="font-weight:600">${E(c.name)} класс · ${c.shift} смена</div>
          <div class="tch-subj">До ${c.max_lessons_per_day} ур./день · ${c.student_count} уч.</div>
        </div>
        <div style="display:flex;gap:6px">
          <button class="jump-btn" data-year-edit="class:${E(c.name)}">Изм.</button>
          <button class="jump-btn" style="color:var(--danger)" data-year-del="class:${E(c.name)}">✕</button>
        </div>
      </div>${matched ? inlineBlock(buildYearEditorFormHtml()) : ''}`;
    }).join('')}</div>` : `<div class="empty">Классы не найдены</div>`;
  }

  if (S.yearTab === 'rooms') {
    const rtMap = Object.fromEntries((y.room_types || []).map(x => [x.key, x.label]));
    const list = y.rooms.filter(r => !q || r.number.toLowerCase().includes(q) || (r.description || '').toLowerCase().includes(q));
    return list.length ? `<div class="card">${list.map(r => {
      const matched = isInlineEdit && ed.kind === 'room' && ed.data && ed.data.number === r.number;
      return `
      <div class="simple-row">
        <div>
          <div style="font-weight:600">каб. ${E(r.number)} · ${r.floor} эт.</div>
          <div class="tch-subj">${E(rtMap[r.room_type] || r.room_type)} · вмест. ${r.capacity}${r.description ? ` · ${E(r.description)}` : ''}</div>
        </div>
        <div style="display:flex;gap:6px">
          <button class="jump-btn" data-year-edit="room:${E(r.number)}">Изм.</button>
          <button class="jump-btn" style="color:var(--danger)" data-year-del="room:${E(r.number)}">✕</button>
        </div>
      </div>${matched ? inlineBlock(buildYearEditorFormHtml()) : ''}`;
    }).join('')}</div>` : `<div class="empty">Кабинеты не найдены</div>`;
  }

  if (S.yearTab === 'teachers') {
    const dayNames = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт'];
    const list = y.teachers.filter(t => !q || t.name.toLowerCase().includes(q) || (t.subjects || []).some(s => s.toLowerCase().includes(q)));
    return list.length ? `<div class="card">${list.map(t => {
      const lim = t.max_hours_per_week ? `${t.max_hours_per_day}/д · ${t.max_hours_per_week}/н` : `${t.max_hours_per_day}/д`;
      const meta = [t.home_room ? `каб. ${t.home_room}` : '', lim, t.homeroom_class ? `кл.рук. ${t.homeroom_class}` : ''].filter(Boolean).join(' · ');
      const uDays = Array.isArray(t.unavailable_days) ? t.unavailable_days.map(Number).filter(x => x >= 0 && x <= 4).sort((a, b2) => a - b2) : [];
      const uSlots = Array.isArray(t.unavailable_slots) ? t.unavailable_slots : [];
      const badges = [];
      if (uDays.length) badges.push(`<span class="warn-pill">Вых: ${esc(uDays.map(d => dayNames[d]).join(', '))}</span>`);
      if (t.preferred_day_off !== null && t.preferred_day_off !== undefined && t.preferred_day_off !== '') {
        const pd = Number(t.preferred_day_off);
        if (dayNames[pd]) badges.push(`<span class="room-pill">Жел. вых: ${esc(dayNames[pd])}</span>`);
      }
      if (Number(t.preferred_shift) === 1 || Number(t.preferred_shift) === 2) {
        badges.push(`<span class="room-pill">${Number(t.preferred_shift)} см.</span>`);
      }
      uSlots.forEach(sk => {
        badges.push(`<span class="warn-tag">${esc(formatSlotChipLabel(sk))}</span>`);
      });
      const edTeacherName = ed && ed.data ? (ed.origName || ed.data.name) : '';
      const matched = isInlineEdit && ed.kind === 'teacher' && edTeacherName === t.name;
      return `
        <div class="simple-row">
          <div style="min-width:0;flex:1">
            <div style="font-weight:600">${E(t.name)}</div>
            <div class="tch-subj">${E(meta)}${(t.subjects || []).length ? ` · ${E(t.subjects.join(', '))}` : ''}</div>
            ${badges.length ? `<div style="display:flex;flex-wrap:wrap;gap:4px;margin-top:4px">${badges.join('')}</div>` : ''}
          </div>
          <div style="display:flex;gap:6px">
            <button class="jump-btn" data-year-edit="teacher:${E(t.name)}">Изм.</button>
            <button class="jump-btn" style="color:var(--danger)" data-year-del="teacher:${E(t.name)}">✕</button>
          </div>
        </div>${matched ? inlineBlock(buildYearEditorFormHtml()) : ''}`;
    }).join('')}</div>` : `<div class="empty">Учителя не найдены</div>`;
  }

  if (S.yearTab === 'curriculum') {
    const list = y.curriculum.filter(i => !q || [
      i.class_name,
      i.subject,
      i.subject_2,
      i.teacher_1,
      i.teacher_2,
    ].some(v => String(v || '').toLowerCase().includes(q)));
    return list.length ? `<div class="card">${list.slice(0, 80).map(i => {
      const rooms = i.is_split && i.required_room_2 && i.required_room_2 !== i.required_room_1
        ? `${i.required_room_1 || '—'} / ${i.required_room_2}`
        : (i.required_room_1 || '');
      const sub = `${i.hours_per_week} ч/нед · ${i.teacher_1}${i.is_split && i.teacher_2 ? ` / ${i.teacher_2}` : ''}${rooms ? ` · обяз. каб. ${rooms}` : ''}`;
      const matched = isInlineEdit && ed.kind === 'cur' && ed.data && String(ed.data.id) === String(i.id);
      return `
        <div class="simple-row">
          <div style="min-width:0;flex:1">
            <div style="font-weight:600"><span class="cls-tag">${E(i.class_name)}</span> ${E(lessonSubjLabel(i))}</div>
            <div class="tch-subj">${E(sub)}</div>
          </div>
          <div style="display:flex;gap:6px">
            <button class="jump-btn" data-year-edit="cur:${i.id}">Изм.</button>
            <button class="jump-btn" style="color:var(--danger)" data-year-del="cur:${i.id}">✕</button>
          </div>
        </div>${matched ? inlineBlock(buildYearEditorFormHtml()) : ''}`;
    }).join('')}</div>` : `<div class="empty">Строки учебного плана не найдены</div>`;
  }
  return '';
}

function syncTeacherDraftFromForm() {
  const form = document.getElementById('yearEditForm');
  if (!form || form.dataset.kind !== 'teacher' || !S.yearEditObj) return;
  const fd = new FormData(form);
  const cur = S.yearEditObj.data || {};
  const pDayRaw = fd.get('preferred_day_off');
  const pShiftRaw = fd.get('preferred_shift');
  S.yearEditObj.data = Object.assign({}, cur, {
    name: String(fd.get('name') ?? cur.name ?? ''),
    subjects: String(fd.get('subjects') ?? ''),
    home_room: String(fd.get('home_room') ?? ''),
    homeroom_class: String(fd.get('homeroom_class') ?? ''),
    max_hours_per_day: fd.get('max_hours_per_day') !== null ? Number(fd.get('max_hours_per_day') || 7) : (cur.max_hours_per_day || 7),
    max_hours_per_week: fd.get('max_hours_per_week') ?? '',
    preferred_day_off: pDayRaw === '' || pDayRaw === null ? '' : Number(pDayRaw),
    preferred_shift: pShiftRaw === '' || pShiftRaw === null ? '' : Number(pShiftRaw),
    unavailable_days: Array.isArray(cur.unavailable_days) ? cur.unavailable_days.slice() : [],
    unavailable_slots: Array.isArray(cur.unavailable_slots) ? cur.unavailable_slots.slice() : [],
  });
}

function buildYearEditorFormHtml() {
  const ed = S.yearEditObj;
  const y = S.yearData;
  if (!ed || !y) return '';
  if (ed.kind === 'class') {
    const d = ed.data || { name: '', student_count: 25 };
    return `
      <form id="yearEditForm" class="card" style="padding:12px 14px" data-kind="class">
        <div style="font-weight:700;margin-bottom:8px">${ed.isNew ? 'Новый класс' : `Класс ${E(d.name)}`}</div>
        <div class="form-grid">
          <div><label class="field-lbl">Класс</label><input class="hig-input" name="name" value="${E(d.name)}" placeholder="5А" required /></div>
          <div><label class="field-lbl">Учеников</label><input class="hig-input" name="student_count" type="number" value="${d.student_count || 25}" /></div>
        </div>
        <div style="display:flex;gap:8px"><button class="btn" type="submit">Сохранить</button><button class="btn sec" type="button" data-action="cancelYearEdit">Отмена</button></div>
      </form>`;
  }
  if (ed.kind === 'room') {
    const d = ed.data || { number: '', floor: 1, room_type: 'general', capacity: 1, description: '' };
    const rtOpts = (y.room_types || []).map(rt => `<option value="${E(rt.key)}"${d.room_type === rt.key ? ' selected' : ''}>${E(rt.label)}</option>`).join('');
    return `
      <form id="yearEditForm" class="card" style="padding:12px 14px" data-kind="room">
        <div style="font-weight:700;margin-bottom:8px">${ed.isNew ? 'Новый кабинет' : `Кабинет ${E(d.number)}`}</div>
        <div class="form-grid">
          <div><label class="field-lbl">Номер</label><input class="hig-input" name="number" value="${E(d.number)}" required /></div>
          <div><label class="field-lbl">Этаж</label><input class="hig-input" name="floor" type="number" value="${d.floor || 1}" /></div>
          <div><label class="field-lbl">Профиль</label><select class="hig-input" name="room_type">${rtOpts}</select></div>
          <div><label class="field-lbl">Вместимость</label><input class="hig-input" name="capacity" type="number" value="${d.capacity || 1}" /></div>
          <div class="full"><label class="field-lbl">Описание</label><input class="hig-input" name="description" value="${E(d.description || '')}" /></div>
        </div>
        <div style="display:flex;gap:8px"><button class="btn" type="submit">Сохранить</button><button class="btn sec" type="button" data-action="cancelYearEdit">Отмена</button></div>
      </form>`;
  }
  if (ed.kind === 'teacher') {
    const dayNames = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт'];
    const d = ed.data || { name: '', subjects: [], home_room: '', max_hours_per_day: 7, max_hours_per_week: '', homeroom_class: '', preferred_day_off: '', preferred_shift: '', unavailable_days: [], unavailable_slots: [] };
    const subjVal = Array.isArray(d.subjects) ? d.subjects.join(', ') : (d.subjects || '');
    const pDayVal = (d.preferred_day_off === null || d.preferred_day_off === undefined) ? '' : String(d.preferred_day_off);
    const pShiftVal = (d.preferred_shift === null || d.preferred_shift === undefined) ? '' : String(d.preferred_shift);
    const uDays = Array.isArray(d.unavailable_days) ? d.unavailable_days.map(Number).filter(x => x >= 0 && x <= 4) : [];
    const uSlots = Array.isArray(d.unavailable_slots) ? d.unavailable_slots : [];
    const oldName = ed.isNew ? '' : (ed.origName !== undefined ? ed.origName : d.name);
    const prefDayOpts = [
      `<option value=""${pDayVal === '' ? ' selected' : ''}>Нет</option>`,
      ...dayNames.map((lbl, idx) => `<option value="${idx}"${pDayVal === String(idx) ? ' selected' : ''}>${lbl}</option>`),
    ].join('');
    const prefShiftOpts = [
      `<option value=""${pShiftVal === '' ? ' selected' : ''}>Любая</option>`,
      `<option value="1"${pShiftVal === '1' ? ' selected' : ''}>1 смена</option>`,
      `<option value="2"${pShiftVal === '2' ? ' selected' : ''}>2 смена</option>`,
    ].join('');
    const slotDayOpts = dayNames.map((lbl, idx) => `<option value="${idx}">${lbl}</option>`).join('');
    const slotNumOpts = Array.from({ length: 13 }, (_, idx) => {
      const s = idx + 1;
      const lbl = s <= 6 ? `${s} ур.` : (s === 7 ? '7 ур. / 0(2см)' : (s === 8 ? '8 ур. / 1(2см)' : `${s - 7} ур.(2см)`));
      return `<option value="${s}">${lbl}</option>`;
    }).join('');
    const dayBtnsHtml = dayNames.map((lbl, idx) => {
      const on = uDays.includes(idx);
      return `<button type="button" class="tag-pill${on ? ' on' : ''}" data-toggle-unavail-day="${idx}">${lbl}</button>`;
    }).join('');
    const slotChipsHtml = uSlots.length
      ? `<div class="chips" style="margin-top:6px">${uSlots.map(sk => `<button type="button" class="day-chip forbidden" data-remove-unavail-slot="${esc(sk)}">${esc(formatSlotChipLabel(sk))} ✕</button>`).join('')}</div>`
      : '';
    return `
      <form id="yearEditForm" class="card" style="padding:12px 14px" data-kind="teacher" data-old-name="${E(oldName)}">
        <div style="font-weight:700;margin-bottom:8px">${ed.isNew ? 'Новый учитель' : E(d.name)}</div>
        <div class="form-grid">
          <div class="full"><label class="field-lbl">ФИО</label><input class="hig-input" name="name" value="${E(d.name)}" required /></div>
          <div class="full"><label class="field-lbl">Предметы (через запятую)</label><input class="hig-input" name="subjects" value="${E(subjVal)}" /></div>
          <div><label class="field-lbl">Кабинет</label><input class="hig-input" name="home_room" value="${E(d.home_room || '')}" /></div>
          <div><label class="field-lbl">Классное рук.</label><input class="hig-input" name="homeroom_class" value="${E(d.homeroom_class || '')}" placeholder="5А" /></div>
          <div><label class="field-lbl">Макс. в день</label><input class="hig-input" name="max_hours_per_day" type="number" value="${d.max_hours_per_day || 7}" /></div>
          <div><label class="field-lbl">Макс. в неделю</label><input class="hig-input" name="max_hours_per_week" type="number" value="${d.max_hours_per_week ?? ''}" /></div>
          <div><label class="field-lbl">Желаемый выходной</label><select class="hig-input" name="preferred_day_off">${prefDayOpts}</select></div>
          <div><label class="field-lbl">Предпочит. смена</label><select class="hig-input" name="preferred_shift">${prefShiftOpts}</select></div>
          <div class="full">
            <label class="field-lbl">Недоступные дни (выходные / метод. дни)</label>
            <div style="display:flex;gap:6px;flex-wrap:wrap">${dayBtnsHtml}</div>
          </div>
          <div class="full">
            <label class="field-lbl">Запрещённые уроки (окна/слоты)</label>
            <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
              <select id="unavailSlotDay" class="hig-input" style="width:76px;flex:0 0 auto">${slotDayOpts}</select>
              <select id="unavailSlotNum" class="hig-input" style="flex:1 1 120px">${slotNumOpts}</select>
              <button type="button" class="btn sec" data-action="addUnavailSlot">+ Слот</button>
            </div>
            ${slotChipsHtml}
          </div>
        </div>
        <div style="display:flex;gap:8px"><button class="btn" type="submit">Сохранить</button><button class="btn sec" type="button" data-action="cancelYearEdit">Отмена</button></div>
      </form>`;
  }
  if (ed.kind === 'cur') {
    const d = ed.data || { id: null, class_name: '', subject: '', hours_per_week: 2, teacher_1: '', is_split: false, teacher_2: '', subject_2: '', is_paired: false, required_room_1: '', required_room_2: '' };
    const subj2Val = (d.subject_2 && String(d.subject_2).trim() !== String(d.subject || '').trim()) ? d.subject_2 : '';
    const mirrorHtml = !d.id ? `
          <div class="full" style="display:flex;align-items:center;gap:8px;padding:4px 0">
            <input id="curMirrorChk" type="checkbox" name="create_mirror" value="1" style="width:18px;height:18px;accent-color:var(--accent);flex-shrink:0" />
            <label for="curMirrorChk" style="font-size:13px;color:var(--text);cursor:pointer">Создать зеркальную пару (Предмет2 / Предмет1)</label>
          </div>` : '';
    return `
      <form id="yearEditForm" class="card" style="padding:12px 14px" data-kind="cur" data-id="${d.id || ''}">
        <div style="font-weight:700;margin-bottom:8px">${ed.isNew ? 'Новая строка плана' : `${E(d.class_name)} · ${E(lessonSubjLabel(d))}`}</div>
        <div class="form-grid">
          <div><label class="field-lbl">Класс</label><input class="hig-input" name="class_name" value="${E(d.class_name)}" required /></div>
          <div><label class="field-lbl">Часов в неделю</label><input class="hig-input" name="hours_per_week" type="number" min="1" value="${d.hours_per_week || 1}" required /></div>
          <div><label class="field-lbl">Предмет</label><input class="hig-input" name="subject" value="${E(d.subject)}" required /></div>
          <div><label class="field-lbl">Предмет 2 гр. (опц.)</label><input class="hig-input" name="subject_2" value="${E(subj2Val)}" placeholder="Если другой предмет" /></div>
          <div><label class="field-lbl">Учитель 1</label><input class="hig-input" name="teacher_1" value="${E(d.teacher_1)}" required /></div>
          <div><label class="field-lbl">Обяз. кабинет 1</label><input class="hig-input" name="required_room_1" value="${E(d.required_room_1 || '')}" /></div>
          <div><label class="field-lbl">Учитель 2 (подгруппа)</label><input class="hig-input" name="teacher_2" value="${E(d.teacher_2 || '')}" /></div>
          <div><label class="field-lbl">Обяз. кабинет 2</label><input class="hig-input" name="required_room_2" value="${E(d.required_room_2 || '')}" /></div>
          <div><label class="field-lbl">Деление на 2 гр.</label><select class="hig-input" name="is_split"><option value="0"${!d.is_split ? ' selected' : ''}>Нет</option><option value="1"${d.is_split ? ' selected' : ''}>Да</option></select></div>
          <div><label class="field-lbl">Обязат. пара</label><select class="hig-input" name="is_paired"><option value="0"${!d.is_paired ? ' selected' : ''}>Нет</option><option value="1"${d.is_paired ? ' selected' : ''}>Да</option></select></div>
          ${mirrorHtml}
        </div>
        <div style="display:flex;gap:8px"><button class="btn" type="submit">Сохранить</button><button class="btn sec" type="button" data-action="cancelYearEdit">Отмена</button></div>
      </form>`;
  }
  return '';
}

function buildYearWizardHtml(d) {
  if (!d) return `<div class="empty">Загрузка мастера учебного года…</div>`;
  const st = d.stats || {};
  const val = d.validation || {};
  const steps = val.ready_steps || {};
  const errs = Array.isArray(val.errors) ? val.errors : [];
  const warns = Array.isArray(val.warnings) ? val.warnings : [];
  const isValid = Boolean(val.is_valid);
  const dictsReady = Boolean(steps.classes && steps.rooms && steps.teachers && steps.curriculum);
  const readyCount = [
    Boolean(steps.classes),
    Boolean(steps.rooms),
    Boolean(steps.teachers),
    Boolean(steps.curriculum),
    dictsReady,
    Boolean(steps.valid && isValid),
    Boolean(steps.generated),
  ].filter(Boolean).length;

  const stepBadge = (ok, warnLabel = 'Нужно') => ok
    ? `<span class="ok-tag">Готово</span>`
    : `<span class="warn-tag">${esc(warnLabel)}</span>`;

  const valBadge = (isValid && steps.valid)
    ? `<span class="ok-tag">Ок</span>`
    : (errs.length
      ? `<span class="warn-pill" style="background:rgba(255,59,48,.14);color:var(--danger)">Ошибок: ${errs.length}</span>`
      : `<span class="warn-tag">Ожидание</span>`);

  const valDetails = (errs.length || warns.length) ? `
    <div class="card" style="padding:12px 14px">
      <div style="font-weight:700;font-size:13px;margin-bottom:6px">${errs.length ? '❌ Ошибки и замечания' : '⚠️ Предупреждения'}</div>
      ${errs.length ? `<div style="color:var(--danger);font-size:12px;line-height:1.45;margin-bottom:${warns.length ? '6px' : '0'}">${errs.slice(0, 8).map(e => `• ${esc(e)}`).join('<br>')}</div>` : ''}
      ${warns.length ? `<div style="color:var(--warn);font-size:12px;line-height:1.45">${warns.slice(0, 5).map(w => `• ${esc(w)}`).join('<br>')}</div>` : ''}
    </div>` : '';

  return `
    <div class="meta-strip" style="justify-content:space-between;padding-bottom:8px">
      <span>Чек-лист запуска года</span>
      <span class="${readyCount === 7 ? 'ok-tag' : 'room-pill'}">${readyCount} / 7 шагов</span>
    </div>
    <div class="card">
      <div class="simple-row">
        <div style="min-width:0;flex:1">
          <div style="font-weight:600">1. Классы</div>
          <div class="tch-subj">В базе: ${Number(st.classes || 0)}</div>
        </div>
        <div style="display:flex;align-items:center;gap:6px">
          ${stepBadge(Boolean(steps.classes))}
          <button type="button" class="jump-btn" data-year-tab="classes">Открыть</button>
        </div>
      </div>
      <div class="simple-row">
        <div style="min-width:0;flex:1">
          <div style="font-weight:600">2. Кабинеты</div>
          <div class="tch-subj">В базе: ${Number(st.rooms || 0)}</div>
        </div>
        <div style="display:flex;align-items:center;gap:6px">
          ${stepBadge(Boolean(steps.rooms))}
          <button type="button" class="jump-btn" data-year-tab="rooms">Открыть</button>
        </div>
      </div>
      <div class="simple-row">
        <div style="min-width:0;flex:1">
          <div style="font-weight:600">3. Учителя</div>
          <div class="tch-subj">В базе: ${Number(st.teachers || 0)}</div>
        </div>
        <div style="display:flex;align-items:center;gap:6px">
          ${stepBadge(Boolean(steps.teachers))}
          <button type="button" class="jump-btn" data-year-tab="teachers">Открыть</button>
        </div>
      </div>
      <div class="simple-row">
        <div style="min-width:0;flex:1">
          <div style="font-weight:600">4. Учебный план</div>
          <div class="tch-subj">Строк нагрузки: ${Number(st.curriculum || 0)}</div>
        </div>
        <div style="display:flex;align-items:center;gap:6px">
          ${stepBadge(Boolean(steps.curriculum))}
          <button type="button" class="jump-btn" data-year-tab="curriculum">Открыть</button>
        </div>
      </div>
      <div class="simple-row">
        <div style="min-width:0;flex:1">
          <div style="font-weight:600">5. Excel-импорт и шаблон</div>
          <div class="tch-subj">Пакетная загрузка или выгрузка .xlsx</div>
        </div>
        <div style="display:flex;align-items:center;gap:6px">
          ${dictsReady ? '<span class="ok-tag">Загружено</span>' : '<span class="room-pill">Опц.</span>'}
          <button type="button" class="jump-btn" data-year-tab="excel">Excel</button>
        </div>
      </div>
      <div class="simple-row">
        <div style="min-width:0;flex:1">
          <div style="font-weight:600">6. Проверка данных</div>
          <div class="tch-subj">${isValid && steps.valid ? 'Противоречий нет — можно собирать' : (errs.length ? 'Исправьте ошибки перед сборкой' : 'Заполните справочники выше')}</div>
        </div>
        <div style="display:flex;align-items:center;gap:6px">
          ${valBadge}
        </div>
      </div>
      <div class="simple-row">
        <div style="min-width:0;flex:1">
          <div style="font-weight:600">7. Основная сетка</div>
          <div class="tch-subj">Уроков в сетке: ${Number(st.master_lessons || 0)}</div>
        </div>
        <div style="display:flex;align-items:center;gap:6px">
          ${stepBadge(Boolean(steps.generated), 'Не собрано')}
          <button type="button" class="jump-btn" data-year-tab="solve">Параметры</button>
        </div>
      </div>
    </div>
    ${valDetails}
    <div style="display:flex;flex-direction:column;gap:8px">
      <button type="button" class="btn" style="width:100%;justify-content:center;padding:12px" data-action="generateYear" ${S.solvingNow ? 'disabled' : ''}>
        ${S.solvingNow ? '⏳ Сборка годовой сетки…' : '🚀 Собрать годовую сетку (предпросмотр)'}
      </button>
      <button type="button" class="btn sec" style="width:100%;justify-content:center" data-year-tab="solve">⚙️ Перейти к параметрам сборки</button>
    </div>
    ${buildYearDraftPreviewHtml()}`;
}

function buildYearDraftPreviewHtml() {
  const dr = S.yearDraft;
  if (!dr || !dr.draft_id) return '';
  const m = dr.metrics || {};
  const clsList = Array.isArray(dr.classes) && dr.classes.length ? dr.classes : Object.keys(dr.summary_by_class || {});
  const curCls = (S.yearDraftClass && clsList.includes(S.yearDraftClass)) ? S.yearDraftClass : (clsList[0] || '');
  const byDay = (dr.summary_by_class && dr.summary_by_class[curCls]) || {};
  const dayNames = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт'];
  const clsOpts = clsList.map(cn => `<option value="${E(cn)}"${cn === curCls ? ' selected' : ''}>${E(cn)} класс</option>`).join('');
  const dayCols = dayNames.map((dn, idx) => {
    const items = Array.isArray(byDay[String(idx)]) ? byDay[String(idx)] : [];
    const rowsHtml = items.length
      ? items.map(it => {
        const room = it.is_split && it.room_2 ? `${it.room_1}/${it.room_2}` : (it.room_1 || '');
        return `<div class="class-week-item"><div><b>${it.local_slot} ур.</b> ${E(lessonSubjLabel(it))}</div><div class="tch-subj">${E(it.teacher_1 || '')}${room ? ` · каб. ${E(room)}` : ''}</div></div>`;
      }).join('')
      : `<div class="tch-subj">Нет уроков</div>`;
    return `<div class="class-week-col"><div class="class-week-hdr"><span>${dn}</span><span class="tch-subj">${items.length} ур.</span></div>${rowsHtml}</div>`;
  }).join('');
  const warns = Array.isArray(dr.warnings) ? dr.warnings : [];
  return `
    <div id="yearDraftPreviewCard" class="card year-preview-card">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px">
        <div style="font-weight:700;font-size:14.5px">📋 Предпросмотр собранной сетки</div>
        <span class="ok-tag">Черновик</span>
      </div>
      <div class="tch-subj" style="margin-bottom:8px">
        Уроков: <b>${Number(m.total_lessons || 0)}</b> · Время: <b>${Number(m.solve_time_sec || 0)}с</b>${m.window_count !== undefined ? ` · Окон: <b>${Number(m.window_count)}</b>` : ''}
      </div>
      ${warns.length ? `<div style="color:var(--warn);font-size:12px;margin-bottom:8px">${warns.slice(0, 4).map(w => `• ${E(w)}`).join('<br>')}</div>` : ''}
      <div style="margin-bottom:8px">
        <label class="field-lbl">Проверить класс</label>
        <div class="select-wrap">
          <select id="yearDraftClassSelect" class="hig-select" aria-label="Класс предпросмотра">${clsOpts}</select>
          ${CHEVRON_SVG}
        </div>
      </div>
      <div class="draft-week-grid">${dayCols}</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px">
        <button type="button" class="btn" style="flex:1 1 180px;justify-content:center" data-action="applyYearDraft">✅ Утвердить и сохранить</button>
        <button type="button" class="btn sec" style="flex:1 1 120px;justify-content:center" data-action="discardYearDraft">✕ Отклонить</button>
      </div>
    </div>`;
}

function buildTeachersExtrasHtml() {
  const y = S.yearData;
  const teachers = (y && Array.isArray(y.teachers)) ? y.teachers : [];
  const dayNames = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт'];

  const summaryRows = dayNames.map((lbl, idx) => {
    const exactOff = teachers.filter(t => Array.isArray(t.unavailable_days) && t.unavailable_days.map(Number).includes(idx));
    const prefOff = teachers.filter(t =>
      t.preferred_day_off !== null && t.preferred_day_off !== undefined && t.preferred_day_off !== ''
      && Number(t.preferred_day_off) === idx
      && !(Array.isArray(t.unavailable_days) && t.unavailable_days.map(Number).includes(idx))
    );
    const items = [
      ...exactOff.map(t => esc(t.name)),
      ...prefOff.map(t => `${esc(t.name)} (жел.)`),
    ];
    return `
      <div class="summary-day-row">
        <b style="width:26px;flex:0 0 26px">${lbl}</b>
        <div style="flex:1;min-width:0;color:var(--subtitle)">${items.length ? items.join(', ') : 'нет'}</div>
      </div>`;
  }).join('');

  const summaryCard = `
    <div class="section-hdr" style="padding-top:12px">Выходные дни учителей по дням недели</div>
    <div class="card">${summaryRows}</div>`;

  const sortedTeachers = teachers.slice().sort((a, b2) => a.name.localeCompare(b2.name, 'ru'));
  const tchOpts = sortedTeachers.map(t => `<option value="${esc(t.name)}">${esc(t.name)}</option>`).join('');
  const absences = Array.isArray(S.plannedAbsences) ? S.plannedAbsences : [];
  const absenceRows = absences.length
    ? absences.map(pa => {
        const rangeTxt = `${formatDdMm(pa.date_from)}–${formatDdMm(pa.date_to)}`;
        return `
          <div class="simple-row" style="padding:8px 0">
            <div style="min-width:0;flex:1">
              <div style="font-weight:600;font-size:13px">${esc(pa.teacher_name)}</div>
              <div class="tch-subj">${esc(rangeTxt)}${pa.reason ? ` · ${esc(pa.reason)}` : ''}</div>
            </div>
            <button type="button" class="jump-btn" style="color:var(--danger)" data-del-planned-absence="${Number(pa.id)}" aria-label="Удалить отсутствие">✕</button>
          </div>`;
      }).join('')
    : `<div class="tch-subj" style="margin-top:8px">Плановых отсутствий пока нет</div>`;

  const plannedCard = `
    <div id="plannedAbsencesCard" class="card" style="padding:12px 14px">
      <div style="font-weight:700;margin-bottom:8px">🏖 Плановые отсутствия и отпуска</div>
      <form id="plannedAbsenceForm">
        <div class="form-grid">
          <div class="full">
            <label class="field-lbl">Учитель</label>
            <select class="hig-input" name="teacher_name" required>
              ${tchOpts || '<option value="">Нет учителей</option>'}
            </select>
          </div>
          <div><label class="field-lbl">С даты</label><input class="hig-input" type="date" name="date_from" value="${esc(S.selectedDate || '')}" required /></div>
          <div><label class="field-lbl">По дату</label><input class="hig-input" type="date" name="date_to" value="${esc(S.selectedDate || '')}" required /></div>
          <div class="full"><label class="field-lbl">Причина (необязательно)</label><input class="hig-input" type="text" name="reason" placeholder="Отпуск, курсы, больничный…" /></div>
        </div>
        <button class="btn" type="submit">Добавить отсутствие</button>
      </form>
      <div style="margin-top:10px;border-top:0.5px solid var(--sep);padding-top:4px">${absenceRows}</div>
    </div>`;

  const ir = S.rulesImportResult;
  const importResHtml = ir ? `
    <div style="margin-top:10px;padding-top:10px;border-top:0.5px solid var(--sep);font-size:12.5px">
      <div style="font-weight:700;margin-bottom:4px">✅ Импорт завершён</div>
      <div class="tch-subj">Обновлено учителей: <b>${Number(ir.updated_count || 0)}</b> · Отсутствий добавлено: <b>${Number(ir.planned_absences_added || 0)}</b> (всего: ${Number(ir.planned_absences_total || 0)})</div>
      ${Array.isArray(ir.updated_names) && ir.updated_names.length ? `<div class="tch-subj" style="margin-top:3px">${esc(ir.updated_names.join(', '))}</div>` : ''}
      ${Array.isArray(ir.warnings) && ir.warnings.length ? `<div style="color:var(--warn);font-size:12px;margin-top:4px">${ir.warnings.map(w => `• ${esc(w)}`).join('<br>')}</div>` : ''}
    </div>` : '';

  const googleFormCard = `
    <div id="googleFormCard" class="card" style="padding:12px 14px">
      <div style="font-weight:700;margin-bottom:6px">📋 Google Форма (анкета + импорт CSV)</div>
      <div class="tch-subj" style="margin-bottom:10px">Скачайте скрипт для Google Apps Script, соберите ответы педагогов о методических днях, окнах и отпусках и загрузите CSV-выгрузку ответов.</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px">
        <button type="button" class="btn sec" data-action="downloadGoogleFormScript">📜 Скачать скрипт (.gs)</button>
      </div>
      <input id="rulesCsvFile" type="file" accept=".csv,text/csv" style="margin-bottom:8px;width:100%;font-size:13px" />
      <button type="button" class="btn" data-action="importRulesCsv">📥 Импортировать CSV</button>
      ${importResHtml}
    </div>`;

  return summaryCard + plannedCard + googleFormCard;
}

function getKtpSelectionContext() {
  const y = S.yearData || {};
  const classes = Array.isArray(y.classes) ? y.classes : [];
  const curriculum = Array.isArray(y.curriculum) ? y.curriculum : [];
  const cls = S.ktpClass || (classes[0] ? classes[0].name : '');
  const classCur = cls ? curriculum.filter(i => i.class_name === cls) : [];
  const srcList = classCur.length ? classCur : curriculum;
  const subjSet = new Set();
  srcList.forEach(i => {
    if (i.subject && String(i.subject).trim()) subjSet.add(String(i.subject).trim());
    if (i.subject_2 && String(i.subject_2).trim()) subjSet.add(String(i.subject_2).trim());
  });
  if (S.ktpSubject && String(S.ktpSubject).trim()) subjSet.add(String(S.ktpSubject).trim());
  const subjects = Array.from(subjSet).sort((a, b2) => a.localeCompare(b2, 'ru'));
  const subj = S.ktpSubject || (subjects[0] || '');
  return { classes, cls, subjects, subj };
}

function buildKtpCardHtml() {
  const { classes, cls, subjects, subj } = getKtpSelectionContext();
  const summary = Array.isArray(S.ktpSummary) ? S.ktpSummary : [];
  const isOpen = Boolean(S.ktpOpen);
  const startVal = S.ktpStart || '2026-09-01';
  const endVal = S.ktpEnd || '2027-05-26';

  let bodyHtml = '';
  if (isOpen) {
    const summaryChips = summary.length
      ? summary.map(item => {
          const isCur = item.class_name === cls && item.subject === subj;
          const cnt = Number(item.topics_count || 0);
          const hrs = Number(item.total_hours || 0);
          return `<button type="button" class="tag-pill${isCur ? ' on' : ''}" data-ktp-pick="${E(item.class_name)}|${E(item.subject)}">${E(item.class_name)} · ${E(item.subject)} (${cnt} т. / ${hrs} ч)</button>`;
        }).join('')
      : `<span class="tch-subj">Сохранённых КТП пока нет</span>`;

    const clsOpts = classes.length
      ? classes.map(c => `<option value="${E(c.name)}"${c.name === cls ? ' selected' : ''}>${E(c.name)}</option>`).join('')
      : `<option value="">Нет классов</option>`;
    const subjOpts = subjects.length
      ? subjects.map(s => `<option value="${E(s)}"${s === subj ? ' selected' : ''}>${E(s)}</option>`).join('')
      : `<option value="">Нет предметов</option>`;

    const dist = S.ktpData && S.ktpData.distribution ? S.ktpData.distribution : null;
    let distHtml = '';
    if (dist) {
      const avail = Number(dist.total_available_slots || 0);
      const topicHrs = Number(dist.total_topic_hours || 0);
      const overflow = Number(dist.overflow_hours || 0);
      const scheduled = Array.isArray(dist.scheduled) ? dist.scheduled : [];
      const rowsHtml = scheduled.length
        ? scheduled.map(r => `
            <tr>
              <td>${Number(r.lesson_num || 0)}</td>
              <td style="white-space:nowrap">${E(typeof formatDdMm === 'function' ? formatDdMm(r.date) : r.date)}</td>
              <td>${Number(r.global_slot || 0)}</td>
              <td>${E(r.topic || '')}</td>
              <td style="white-space:nowrap">${E(r.hour_part || '—')}</td>
              <td>${E(r.homework || '')}</td>
            </tr>`).join('')
        : `<tr><td colspan="6" style="text-align:center;color:var(--subtitle);padding:10px">Нет уроков для распределения в выбранном периоде</td></tr>`;

      distHtml = `
        <div style="margin-top:10px;padding-top:10px;border-top:0.5px solid var(--sep)">
          <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-bottom:8px">
            <span class="room-pill">Занятий: ${avail} · Тем (ч): ${topicHrs}</span>
            ${overflow > 0 ? `<span class="warn-pill">Не помещается (ч): ${overflow}</span>` : `<span class="ok-tag">Помещается полностью</span>`}
          </div>
          <div class="ktp-table-wrap" style="max-height:260px;overflow:auto;border:0.5px solid var(--sep);border-radius:10px">
            <table class="ktp-table" style="width:100%;border-collapse:collapse;font-size:12px">
              <thead>
                <tr>
                  <th style="text-align:left;padding:6px;border-bottom:0.5px solid var(--sep)">№</th>
                  <th style="text-align:left;padding:6px;border-bottom:0.5px solid var(--sep)">Дата</th>
                  <th style="text-align:left;padding:6px;border-bottom:0.5px solid var(--sep)">Слот</th>
                  <th style="text-align:left;padding:6px;border-bottom:0.5px solid var(--sep)">Тема</th>
                  <th style="text-align:left;padding:6px;border-bottom:0.5px solid var(--sep)">Часть</th>
                  <th style="text-align:left;padding:6px;border-bottom:0.5px solid var(--sep)">ДЗ</th>
                </tr>
              </thead>
              <tbody>${rowsHtml}</tbody>
            </table>
          </div>
        </div>`;
    }

    bodyHtml = `
      <div style="margin-top:10px">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px">
          <span class="field-lbl" style="margin-bottom:0">Сохранённые КТП (${summary.length})</span>
          <button type="button" class="jump-btn" data-action="refreshKtp">🔄 Обновить</button>
        </div>
        <div class="tag-pills" style="margin-bottom:10px">${summaryChips}</div>
        <div class="form-grid">
          <div>
            <label class="field-lbl">Класс</label>
            <select id="ktpClassSelect" class="hig-input">${clsOpts}</select>
          </div>
          <div>
            <label class="field-lbl">Предмет</label>
            <select id="ktpSubjectSelect" class="hig-input">${subjOpts}</select>
          </div>
          <div>
            <label class="field-lbl">Начало периода</label>
            <input type="date" id="ktpStartInput" class="hig-input" value="${E(startVal)}" />
          </div>
          <div>
            <label class="field-lbl">Конец периода</label>
            <input type="date" id="ktpEndInput" class="hig-input" value="${E(endVal)}" />
          </div>
          <div class="full">
            <label class="field-lbl">Темы уроков (строка: Тема | часы | ДЗ)</label>
            <textarea id="ktpTextInput" class="hig-textarea" placeholder="1. Введение | 1 | §1&#10;2. ...">${E(S.ktpText || '')}</textarea>
          </div>
          <div class="full">
            <label class="field-lbl">Или файл (.xlsx, .csv, .tsv, .txt)</label>
            <input type="file" id="ktpFileInput" accept=".xlsx,.csv,.tsv,.txt" style="width:100%;font-size:13px" />
          </div>
        </div>
        <div style="display:flex;gap:7px;flex-wrap:wrap">
          <button type="button" class="btn" data-action="importKtp">Загрузить темы</button>
          <button type="button" class="btn sec" data-action="exportKtpTemplate">Шаблон КТП .xlsx</button>
          <button type="button" class="btn sec" data-action="exportKtpExcel">Скачать КТП с датами .xlsx</button>
          <button type="button" class="btn danger" data-action="deleteKtp">Удалить КТП</button>
        </div>
        ${distHtml}
      </div>`;
  }

  return `
    <div id="ktpCard" class="card" style="padding:12px 14px">
      <button type="button" data-action="toggleKtpCard" style="width:100%;border:0;background:transparent;color:inherit;text-align:left;font-family:inherit;display:flex;justify-content:space-between;align-items:center;gap:8px;cursor:pointer">
        <div>
          <div style="font-weight:700;font-size:14.5px">📚 Темы уроков (КТП) — доп. для завучей</div>
          <div class="tch-subj">Загрузка тем, распределение по реальным датам и экспорт в Excel</div>
        </div>
        <span class="room-pill">${isOpen ? '▾ Скрыть' : `▸ Открыть${summary.length ? ` (${summary.length})` : ''}`}</span>
      </button>
      ${bodyHtml}
    </div>`;
}

function renderAdmin() {
  const b = S.boot;
  const st = b.stats;
  const isAdmin = Boolean(b.user && b.user.is_admin);
  const cfg = b.settings;

  const statsHtml = `
    <div class="grid2">
      <div class="stat-card"><div class="stat-val">${st.classes}</div><div class="stat-lbl">Классов</div></div>
      <div class="stat-card"><div class="stat-val">${st.rooms}</div><div class="stat-lbl">Кабинетов</div></div>
      <div class="stat-card"><div class="stat-val">${st.teachers}</div><div class="stat-lbl">Учителей</div></div>
      <div class="stat-card"><div class="stat-val">${st.lessons}</div><div class="stat-lbl">Уроков в сетке</div></div>
    </div>`;

  if (!isAdmin) {
    return statsHtml + `<div class="empty">Управление учебным годом и настройками доступно завучу или администратору.</div>`;
  }

  const yTabs = `
    <div class="seg scroll-seg">
      <button class="${S.yearTab === 'wizard' ? 'on' : ''}" data-year-tab="wizard">Старт года</button>
      <button class="${S.yearTab === 'classes' ? 'on' : ''}" data-year-tab="classes">Классы</button>
      <button class="${S.yearTab === 'rooms' ? 'on' : ''}" data-year-tab="rooms">Кабинеты</button>
      <button class="${S.yearTab === 'teachers' ? 'on' : ''}" data-year-tab="teachers">Учителя</button>
      <button class="${S.yearTab === 'curriculum' ? 'on' : ''}" data-year-tab="curriculum">Учебный план</button>
      <button class="${S.yearTab === 'excel' ? 'on' : ''}" data-year-tab="excel">Excel</button>
      <button class="${S.yearTab === 'solve' ? 'on' : ''}" data-year-tab="solve">Сборка</button>
    </div>`;

  if (S.yearTab === 'wizard') {
    return statsHtml + yTabs + buildYearWizardHtml(S.yearData);
  }

  if (S.yearTab === 'excel') {
    const pv = S.yearPreview;
    const previewCard = pv ? `
      <div class="card" style="padding:12px 14px">
        <div style="font-weight:700;margin-bottom:6px">${pv.valid ? '✅ Проверка файла пройдена' : '❌ Обнаружены ошибки'}</div>
        <div class="tch-subj" style="margin-bottom:8px">
          Классов: <b>${pv.counts.classes}</b> · Кабинетов: <b>${pv.counts.rooms}</b> · Учителей: <b>${pv.counts.teachers}</b> · План: <b>${pv.counts.curriculum}</b>
        </div>
        ${pv.errors.length ? `<div style="color:var(--danger);font-size:12px;margin-bottom:8px">${pv.errors.slice(0, 8).map(e => `• ${E(e)}`).join('<br>')}</div>` : ''}
        ${pv.warnings.length ? `<div style="color:var(--warn);font-size:12px;margin-bottom:8px">${pv.warnings.slice(0, 5).map(w => `• ${E(w)}`).join('<br>')}</div>` : ''}
        ${pv.valid ? `<button class="btn" data-action="saveYearExcel">Сохранить в базу</button>` : ''}
      </div>` : '';

    return statsHtml + yTabs + `
      <div class="card" style="padding:12px 14px">
        <div style="font-weight:700;margin-bottom:6px">Загрузка и проверка Excel</div>
        <div class="tch-subj" style="margin-bottom:10px">Сначала выберите файл и нажмите «Проверить», затем отдельно подтвердите сохранение.</div>
        <input id="yearExcelFile" type="file" accept=".xlsx" style="margin-bottom:10px;width:100%;font-size:13px" />
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <button class="btn" data-action="previewYearExcel">Проверить файл</button>
          <button class="btn sec" data-action="exportTemplateCurrent">📥 Заполненный (база)</button>
          <button class="btn sec" data-action="exportTemplateEmpty">📄 Пустой шаблон</button>
        </div>
      </div>
      ${previewCard}`;
  }

  if (S.yearTab === 'solve') {
    return statsHtml + yTabs + `
      <div class="section-hdr">Параметры и генерация</div>
      <div class="card">
        <div class="simple-row">
          <div>
            <div style="font-weight:600">Режим СанПиН</div>
            <div class="tch-subj">Сложные предметы на 2–4 уроках</div>
          </div>
          <button class="ios-switch${cfg.sanpin_enabled ? ' on' : ''}" data-action="toggleSanpin" aria-label="Режим СанПиН"></button>
        </div>
        <div class="simple-row">
          <div>
            <div style="font-weight:600">Столы в столовой</div>
            <div class="tch-subj">Макс. классов на перемену</div>
          </div>
          <div class="stepper">
            <button data-step-tables="-1" aria-label="Уменьшить">−</button>
            <span>${cfg.canteen_tables}</span>
            <button data-step-tables="1" aria-label="Увеличить">+</button>
          </div>
        </div>
        <div class="simple-row">
          <div>
            <div style="font-weight:600">Сохранить дни текущей сетки</div>
            <div class="tch-subj">Меняются слоты внутри дня и кабинеты, дни уроков сохраняются</div>
          </div>
          <button class="ios-switch${S.preserveDays ? ' on' : ''}" data-action="togglePreserveDays" aria-label="Сохранить дни"></button>
        </div>
      </div>
      <button class="btn" style="width:100%;justify-content:center;padding:12px" data-action="generateYear" ${S.solvingNow ? 'disabled' : ''}>
        ${S.solvingNow ? '⏳ Пересчёт расписания…' : '🚀 Пересчитать годовую сетку (предпросмотр)'}
      </button>
      ${buildYearDraftPreviewHtml()}`;
  }

  const addKind = S.yearTab === 'classes' ? 'class' : (S.yearTab === 'rooms' ? 'room' : (S.yearTab === 'teachers' ? 'teacher' : 'cur'));
  const extrasHtml = S.yearTab === 'teachers'
    ? buildTeachersExtrasHtml()
    : (S.yearTab === 'curriculum' ? buildKtpCardHtml() : '');
  return statsHtml + yTabs + `
    <div style="display:flex;gap:8px;align-items:center;margin-bottom:8px">
      <div class="search-wrap" style="flex:1;margin-bottom:0">
        ${SEARCH_SVG}
        <input id="yearSearch" class="search" type="search" placeholder="Поиск по справочнику..." value="${E(S.yearQuery)}" />
      </div>
      <button class="btn" data-year-new="${addKind}">+ Добавить</button>
    </div>
    ${(S.yearEditObj && S.yearEditObj.isNew) ? buildYearEditorFormHtml() : ''}
    <div id="yearList">${buildYearListHtml()}</div>
    ${extrasHtml}
  `;
}

