function buildFreeRoomAttrs(day, slot, cls, subj, room, room2, isSplit, dateStr, group) {
  return [
    `data-pick-free-room="1"`,
    `data-fr-day="${Number(day)}"`,
    `data-fr-slot="${Number(slot)}"`,
    `data-fr-cls="${E(cls || '')}"`,
    `data-fr-subj="${E(subj || '')}"`,
    `data-fr-room="${E(room || '')}"`,
    `data-fr-room2="${E(room2 || '')}"`,
    `data-fr-split="${isSplit ? '1' : '0'}"`,
    `data-fr-date="${E(dateStr || '')}"`,
    `data-fr-group="${Number(group) || 1}"`,
  ].join(' ');
}

function buildFreeTeacherAttrs(day, slot, cls, subj, t1, t2, isSplit, dateStr, group) {
  return [
    `data-pick-free-teacher="1"`,
    `data-ft-day="${Number(day)}"`,
    `data-ft-slot="${Number(slot)}"`,
    `data-ft-cls="${E(cls || '')}"`,
    `data-ft-subj="${E(subj || '')}"`,
    `data-ft-t1="${E(t1 || '')}"`,
    `data-ft-t2="${E(t2 || '')}"`,
    `data-ft-split="${isSplit ? '1' : '0'}"`,
    `data-ft-date="${E(dateStr || '')}"`,
    `data-ft-group="${Number(group) || 1}"`,
  ].join(' ');
}

function buildLessonQuickAttrs(day, slot, cls, subj, t1, t2, r1, r2, isSplit, dateStr, group) {
  return [
    `data-lesson-quick="1"`,
    `data-lq-day="${Number(day)}"`,
    `data-lq-slot="${Number(slot)}"`,
    `data-lq-cls="${E(cls || '')}"`,
    `data-lq-subj="${E(subj || '')}"`,
    `data-lq-t1="${E(t1 || '')}"`,
    `data-lq-t2="${E(t2 || '')}"`,
    `data-lq-r1="${E(r1 || '')}"`,
    `data-lq-r2="${E(r2 || '')}"`,
    `data-lq-split="${isSplit ? '1' : '0'}"`,
    `data-lq-date="${E(dateStr || '')}"`,
    `data-lq-group="${Number(group) || 1}"`,
  ].join(' ');
}

function swapCellState(cls, day, slot) {
  const src = S.swapSource;
  if (!S.editMode || !src) return { clsName: '', title: '', kind: '' };
  const dNum = Number(day);
  const sNum = Number(slot);
  if (src.class_name !== cls) return { clsName: '', title: '', kind: '' };
  const srcSlot = Number(src.slot ?? src.global_slot);
  if (Number(src.day) === dNum && srcSlot === sNum) {
    return { clsName: 'swap-src', title: 'Выбранный урок', kind: 'source' };
  }
  const tgt = S.swapTargets;
  if (!tgt) return { clsName: '', title: '', kind: '' };
  const v = (tgt.valid || []).find(x => Number(x.day) === dNum && Number(x.slot) === sNum);
  if (v) {
    const rc = (v.room_changes && v.room_changes.length) ? ` (${v.room_changes.join('; ')})` : '';
    const lbl = v.kind === 'move' ? 'Перенести сюда' : 'Поменять местами';
    return { clsName: 'swap-valid', title: `${lbl}${rc}`, kind: v.kind || 'swap' };
  }
  const inv = (tgt.invalid || []).find(x => Number(x.day) === dNum && Number(x.slot) === sNum);
  if (inv) {
    return { clsName: 'swap-invalid', title: inv.reason || 'Перестановка недоступна', kind: 'invalid' };
  }
  return { clsName: '', title: '', kind: '' };
}

function buildEditBannerHtml() {
  if (!S.editMode || !isAdminUser()) return '';
  const helpBtn = `<button type="button" class="btn-mini" data-action="toggleSwapHelp">ℹ️ Как работает?</button>`;
  const helpCard = S.swapHelpOpen ? `
    <div id="swapHelpCard" class="swap-help-card">
      <div><b>Как подбираются доступные слоты:</b></div>
      <div>1. <b>Смена и лимиты класса:</b> учитываются разрешённые уроки смены и дневной максимум класса.</div>
      <div>2. <b>Без «окон»:</b> в расписании класса не допускаются пустые окна, а 1-я смена начинается с 1-го урока.</div>
      <div>3. <b>Учитель:</b> проверяются накладки в других классах, выходные и запрещённые слоты, а также макс. часов в день.</div>
      <div>4. <b>Кабинет:</b> для Ф/К, Химии, Физики, Информатики и Труда подбирается свободный профильный кабинет.</div>
      <div style="margin-top:4px">На телефоне в режиме правки можно как <b>нажать А → Б</b>, так и <b>зажать и перетащить</b> урок пальцем.</div>
    </div>` : '';
  const reasonBanner = S.swapReasonMsg ? `
    <div id="swapReasonBanner" class="swap-reason-banner">
      <span>🚫 <b>Нельзя переставить:</b> ${E(S.swapReasonMsg.reason || 'Конфликт расписания')}</span>
      <button type="button" class="btn-mini" data-action="dismissSwapReason">✕</button>
    </div>` : '';
  if (!S.swapSource) {
    return `<div class="edit-banner"><span>✏️ Нажмите или перетащите урок (можно между днями недели)</span>${helpBtn}</div>${helpCard}${reasonBanner}`;
  }
  const src = S.swapSource;
  return `<div class="edit-banner active">
    <span>Выбран: <b>${E(src.class_name)}</b> (${E(src.subject || 'урок')}) — перетащите или выберите зелёный слот</span>
    <div style="display:flex;gap:6px;align-items:center">${helpBtn}<button type="button" class="btn-mini" data-action="clearSwapSource">Отмена</button></div>
  </div>${helpCard}${reasonBanner}`;
}

function buildSelectorHtml() {
  const b = S.boot;
  const isAdmin = isAdminUser();
  const editToggleBtn = isAdmin
    ? `<button type="button" class="chip ${S.editMode ? 'on' : ''}" data-action="toggleEditMode">✏️ Режим правки</button>`
    : '';
  if (S.mode === 'school') {
    const d = S.schoolData;
    const grades = (d && d.grades) || [];
    const gradeOpts = [
      `<option value="0"${S.schoolGrade === 0 ? ' selected' : ''}>Все параллели (${S.schoolShift} см.)</option>`,
      ...grades.map(g => `<option value="${g}"${S.schoolGrade === g ? ' selected' : ''}>${g} классы</option>`),
    ].join('');
    return `
      <div class="seg" style="margin-bottom:8px">
        <button class="${S.schoolShift === 1 ? 'on' : ''}" data-school-shift="1">1 смена (5, 9–11)</button>
        <button class="${S.schoolShift === 2 ? 'on' : ''}" data-school-shift="2">2 смена (6–8)</button>
      </div>
      <div class="school-toolbar">
        <div class="select-wrap">
          <select id="schoolGradeSelect" class="hig-select" aria-label="Параллель">${gradeOpts}</select>
          ${CHEVRON_SVG}
        </div>
        <button class="btn ${S.schoolShowTeachers ? '' : 'sec'}" data-toggle-teachers="1">Учителя</button>
        <button id="exportExcelBtn" class="btn sec" data-action="exportExcel">📊 Excel</button>
        <button id="exportSchoolPdfBtn" class="btn sec" data-action="exportSchoolPdf">📄 PDF</button>
        ${editToggleBtn}
      </div>`;
  }
  if (S.mode === 'class') {
    const q = S.query.trim().toLowerCase();
    if (!q) {
      const byGrade = new Map();
      b.classes.forEach(c => {
        if (!byGrade.has(c.grade)) byGrade.set(c.grade, []);
        byGrade.get(c.grade).push(c);
      });
      const grades = Array.from(byGrade.keys()).sort((a, b2) => a - b2);
      const groupsHtml = grades.map(g => {
        const list = byGrade.get(g);
        const shift = list[0] ? list[0].shift : '';
        const opts = list.map(c =>
          `<option value="${E(c.name)}"${S.selectedClass === c.name ? ' selected' : ''}>${E(c.name)} класс</option>`
        ).join('');
        return `<optgroup label="${g} класс · ${shift} смена">${opts}</optgroup>`;
      }).join('');
      return `
        <div class="class-toolbar">
          <div class="select-wrap">
            <select id="classSelect" class="hig-select" aria-label="Выбор класса">${groupsHtml}</select>
            ${CHEVRON_SVG}
          </div>
          ${editToggleBtn}
        </div>`;
    }
    const matches = b.classes.filter(c =>
      c.name.toLowerCase().includes(q) || String(c.grade) === q || `${c.shift} смена`.includes(q)
    );
    const barHtml = editToggleBtn ? `<div class="class-toolbar" style="justify-content:flex-end;margin-bottom:6px">${editToggleBtn}</div>` : '';
    if (!matches.length) {
      return `${barHtml}<div class="empty" style="padding:16px;margin-bottom:10px">Класс «${E(S.query)}» не найден</div>`;
    }
    return `${barHtml}<div class="card tch-list">${matches.slice(0, 24).map(c => `
      <button class="tch-row${S.selectedClass === c.name ? ' on' : ''}" data-pick-class="${E(c.name)}">
        <div>
          <div class="tch-name">${E(c.name)} класс</div>
          <div class="tch-subj">${c.shift} смена · до ${c.max_lessons_per_day} ур./день</div>
        </div>
        <span class="room-pill">${c.shift} см.</span>
      </button>`).join('')}</div>`;
  }

  if (S.mode === 'teacher') {
    const q = S.query.trim().toLowerCase();
    if (!q) {
      const sorted = [...b.teachers].sort((x, y) => x.name.localeCompare(y.name, 'ru'));
      const opts = sorted.map(t => {
        const subTxt = (t.subjects || []).slice(0, 2).join(', ');
        const lbl = subTxt ? `${t.name} · ${subTxt}` : t.name;
        return `<option value="${E(t.name)}"${S.selectedTeacher === t.name ? ' selected' : ''}>${E(lbl)}</option>`;
      }).join('');
      return `
        <div class="select-wrap">
          <select id="teacherSelect" class="hig-select" aria-label="Выбор учителя">${opts}</select>
          ${CHEVRON_SVG}
        </div>`;
    }
    const matches = b.teachers.filter(t =>
      t.name.toLowerCase().includes(q) || (t.subjects || []).some(s => s.toLowerCase().includes(q))
    );
    if (!matches.length) {
      return `<div class="empty" style="padding:16px;margin-bottom:10px">Учитель «${E(S.query)}» не найден</div>`;
    }
    return `<div class="card tch-list">${matches.slice(0, 20).map(t => `
      <button class="tch-row${S.selectedTeacher === t.name ? ' on' : ''}" data-pick-teacher="${E(t.name)}">
        <div>
          <div class="tch-name">${E(t.name)}</div>
          <div class="tch-subj">${E((t.subjects || []).join(', '))}</div>
        </div>
        ${t.home_room ? `<span class="room-pill">каб. ${E(t.home_room)}</span>` : ''}
      </button>`).join('')}</div>`;
  }

  const rq = S.query.trim().toLowerCase();
  if (rq) {
    const matches = b.rooms.filter(r =>
      r.number.toLowerCase().includes(rq)
      || `${r.floor} этаж`.includes(rq)
      || (r.description || '').toLowerCase().includes(rq)
      || (r.room_type || '').toLowerCase().includes(rq)
    );
    if (!matches.length) {
      return `<div class="empty" style="padding:16px;margin-bottom:10px">Кабинет «${E(S.query)}» не найден</div>`;
    }
    return `<div class="card tch-list">${matches.slice(0, 24).map(r => `
      <button class="tch-row${S.selectedRoom === r.number ? ' on' : ''}" data-pick-room="${E(r.number)}">
        <div>
          <div class="tch-name">каб. ${E(r.number)}</div>
          <div class="tch-subj">${r.floor} этаж${r.description ? ` · ${E(r.description)}` : ''}</div>
        </div>
        <span class="room-pill">${r.floor} эт.</span>
      </button>`).join('')}</div>`;
  }

  const byFloor = new Map();
  b.rooms.forEach(r => {
    const fl = r.floor || 1;
    if (!byFloor.has(fl)) byFloor.set(fl, []);
    byFloor.get(fl).push(r);
  });
  const floors = Array.from(byFloor.keys()).sort((a, b2) => a - b2);
  const floorOpts = floors.map(fl => {
    const opts = byFloor.get(fl).map(r => {
      const desc = r.description ? ` · ${r.description}` : '';
      return `<option value="${E(r.number)}"${S.selectedRoom === r.number ? ' selected' : ''}>каб. ${E(r.number)}${E(desc)}</option>`;
    }).join('');
    return `<optgroup label="${fl} этаж">${opts}</optgroup>`;
  }).join('');
  return `
    <div class="select-wrap">
      <select id="roomSelect" class="hig-select" aria-label="Выбор кабинета">${floorOpts}</select>
      ${CHEVRON_SVG}
    </div>`;
}

function buildMetaStripHtml() {
  const d = S.schedData;
  if (!d) return '';
  if (S.mode === 'class') {
    const parts = [`${d.class.shift} смена`, `до ${d.class.max_lessons_per_day} ур.`];
    if (d.canteen) parts.push(`Столовая: ${d.canteen.break_number} перем., ст. ${d.canteen.table_number}`);
    const warn = (d.shortened && d.effective_day === S.selectedDay)
      ? `<span class="warn-pill">Сокращённый день · ${d.shortened.lesson_minutes} мин</span>`
      : '';
    return `<div class="meta-strip" style="justify-content:space-between">
      <div style="display:flex;flex-wrap:wrap;align-items:center;gap:8px"><span>${E(parts.join(' · '))}</span>${warn}</div>
      <button type="button" class="jump-btn" data-action="exportClassPdf">📄 PDF</button>
    </div>`;
  }
  if (S.mode === 'teacher') {
    const parts = [`${d.total_hours} ч/нед`];
    if (d.teacher.home_room) parts.push(`каб. ${d.teacher.home_room}`);
    if ((d.teacher.subjects || []).length) parts.push(d.teacher.subjects.slice(0, 2).join(', '));
    return `<div class="meta-strip"><span>${E(parts.join(' · '))}</span></div>`;
  }
  const roomObj = S.boot.rooms.find(r => r.number === S.selectedRoom);
  if (!roomObj) return '';
  const parts = [`${roomObj.floor} этаж`];
  if (roomObj.description) parts.push(roomObj.description);
  return `<div class="meta-strip"><span>${E(parts.join(' · '))}</span></div>`;
}

function buildLessonActionsHtml(l) {
  const btns = [];
  if (S.mode === 'class') {
    if (l.teacher_1) btns.push(`<button class="jump-btn" data-jump-teacher="${E(l.teacher_1)}">${E(l.teacher_1)} →</button>`);
    if (l.room_1) btns.push(`<button class="jump-btn" data-jump-room="${E(l.room_1)}">Каб. ${E(l.room_1)} →</button>`);
    if (l.is_split && l.teacher_2) btns.push(`<button class="jump-btn" data-jump-teacher="${E(l.teacher_2)}">${E(l.teacher_2)} →</button>`);
    if (l.is_split && l.room_2 && l.room_2 !== l.room_1) btns.push(`<button class="jump-btn" data-jump-room="${E(l.room_2)}">Каб. ${E(l.room_2)} →</button>`);
  } else {
    if (l.class_name) btns.push(`<button class="jump-btn" data-jump-class="${E(l.class_name)}">Класс ${E(l.class_name)} →</button>`);
    if (S.mode === 'room' && l.teacher) btns.push(`<button class="jump-btn" data-jump-teacher="${E(l.teacher)}">${E(l.teacher)} →</button>`);
    if (S.mode === 'teacher' && l.room) btns.push(`<button class="jump-btn" data-jump-room="${E(l.room)}">Каб. ${E(l.room)} →</button>`);
  }
  return btns.join('');
}

function isVdSubject(subj) {
  const s = String(subj || '').toLowerCase();
  return s.includes('вд') || s.includes('разговор') || s.includes('горизонт');
}

function shortLastName(name) {
  return String(name || '').trim().split(/\s+/)[0] || '';
}

function buildSchoolDetailHtml() {
  const sel = S.selectedSchoolCell;
  if (!sel || !sel.cell) return '';
  const c = sel.cell;
  const teachersTxt = (c.is_split && c.teacher_2)
    ? `1 гр: ${c.teacher_1} (каб. ${c.room_1}) · 2 гр: ${c.teacher_2} (каб. ${c.room_2})`
    : `${c.teacher_1} · каб. ${c.room_1}`;
  const btns = [];
  btns.push(`<button class="jump-btn" data-jump-class="${E(sel.className)}">Класс ${E(sel.className)} →</button>`);
  if (c.teacher_1) btns.push(`<button class="jump-btn" data-jump-teacher="${E(c.teacher_1)}">${E(c.teacher_1)} →</button>`);
  if (c.room_1) btns.push(`<button class="jump-btn" data-jump-room="${E(c.room_1)}">Каб. ${E(c.room_1)} →</button>`);
  if (c.is_split && c.teacher_2) btns.push(`<button class="jump-btn" data-jump-teacher="${E(c.teacher_2)}">${E(c.teacher_2)} →</button>`);
  if (c.is_split && c.room_2 && c.room_2 !== c.room_1) btns.push(`<button class="jump-btn" data-jump-room="${E(c.room_2)}">Каб. ${E(c.room_2)} →</button>`);
  return `
    <div id="schoolCellDetail" class="detail-card">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:4px">
        <div class="les-title-row">
          <span class="cls-tag">${E(sel.className)}</span>
          <span class="les-subj">${E(lessonSubjLabel(c))}</span>
          ${lessonStatusBadgeHtml(c)}
        </div>
        <span class="tch-subj">${E(sel.dayName)} · ${sel.localSlot} ур. (${E(sel.time)})</span>
      </div>
      <div class="les-sub" style="margin-bottom:8px">${E(teachersTxt)}${c.substitution_note ? ` · ${E(c.substitution_note)}` : ''}</div>
      <div class="drawer-actions">${btns.join('')}</div>
    </div>`;
}

function buildSchoolMatrixHtml() {
  const b = S.boot;
  const d = S.schoolData;
  const isAdmin = isAdminUser();
  const editActive = isAdmin && S.editMode;
  const dayBtns = `
    <div class="school-days">
      ${b.day_short.map((n, i) => `<button class="${S.schoolDay === i ? 'on' : ''}" data-school-day="${i}">${n}</button>`).join('')}
      <button class="${S.schoolDay === -1 ? 'on' : ''}" data-school-day="-1">Неделя</button>
    </div>`;

  const editBannerHtml = isAdmin ? buildEditBannerHtml() : '';
  if (!d) return dayBtns + editBannerHtml + `<div class="empty">Загрузка общей таблицы…</div>`;
  if (!d.classes.length) return dayBtns + editBannerHtml + `<div class="empty">Нет классов для выбранного фильтра</div>`;

  const ths = d.classes.map(c =>
    `<th><button class="th-cls-btn" data-jump-class="${E(c.name)}">${E(c.name)}</button></th>`
  ).join('');

  const showDayBanners = d.days.length > 1;
  const colSpan = 1 + d.classes.length;
  const bodyRows = d.days.map(dayObj => {
    const dayDate = (d.date && (d.effective_day === undefined || d.effective_day === null || Number(d.effective_day) === Number(dayObj.day)))
      ? String(d.date)
      : '';
    const banner = showDayBanners
      ? `<tr class="day-sep"><td colspan="${colSpan}"><span class="day-sep-label">${E(dayObj.name)}</span></td></tr>`
      : '';
    const rows = dayObj.slots.map(sl => {
      const tds = d.classes.map(cls => {
        const c = sl.cells[cls.name];
        if (!c) {
          if (editActive && S.swapSource && S.swapSource.class_name === cls.name) {
            const sw = swapCellState(cls.name, dayObj.day, sl.global_slot);
            if (sw.clsName === 'swap-valid') {
              return `<td class="m-cell m-empty swap-valid" data-swap-cell="1" data-sw-day="${dayObj.day}" data-sw-slot="${sl.global_slot}" data-sw-cls="${E(cls.name)}" data-sw-subj="" data-sw-date="${E(dayDate)}" title="${E(sw.title)}"><span class="m-move-hint">+ Перенести</span></td>`;
            }
            if (sw.clsName === 'swap-invalid') {
              return `<td class="m-cell m-empty swap-invalid" data-swap-cell="1" data-sw-day="${dayObj.day}" data-sw-slot="${sl.global_slot}" data-sw-cls="${E(cls.name)}" data-sw-subj="" data-sw-date="${E(dayDate)}" data-sw-reason="${E(sw.title)}" title="${E(sw.title)}"><span style="font-size:10px;opacity:.7">ⓘ</span></td>`;
            }
          }
          return `<td></td>`;
        }
        const rooms = (c.is_split && c.room_2 && c.room_2 !== c.room_1) ? `${c.room_1}/${c.room_2}` : c.room_1;
        const roomBadgeHtml = isAdmin
          ? `<span class="m-room clickable" ${buildFreeRoomAttrs(dayObj.day, sl.global_slot, cls.name, c.subject, c.room_1, c.room_2, c.is_split, dayDate, 1)}>${E(rooms)}</span>`
          : `<span class="m-room">${E(rooms)}</span>`;
        const quickBtnHtml = (isAdmin && !editActive)
          ? `<span role="button" tabindex="0" class="les-quick-btn" title="Замена / перенос / кабинет" ${buildLessonQuickAttrs(dayObj.day, sl.global_slot, cls.name, c.subject, c.teacher_1, c.teacher_2, c.room_1, c.room_2, c.is_split, dayDate, 1)}>▾</span>`
          : '';
        const tchLabel = c.is_split && c.teacher_2 ? `${shortLastName(c.teacher_1)} / ${shortLastName(c.teacher_2)}` : c.teacher_1;
        const tchTxt = S.schoolShowTeachers
          ? (isAdmin
            ? `<div class="m-tch clickable" ${buildFreeTeacherAttrs(dayObj.day, sl.global_slot, cls.name, c.subject, c.teacher_1, c.teacher_2, c.is_split, dayDate, 1)}>${E(tchLabel)}</div>`
            : `<div class="m-tch">${E(tchLabel)}</div>`)
          : '';
        const isSel = !editActive && S.selectedSchoolCell &&
          S.selectedSchoolCell.day === dayObj.day &&
          S.selectedSchoolCell.globalSlot === sl.global_slot &&
          S.selectedSchoolCell.className === cls.name;
        const sw = editActive ? swapCellState(cls.name, dayObj.day, sl.global_slot) : { clsName: '', title: '' };
        const clsNames = [
          'm-cell',
          isVdSubject(c.subject) ? 'vd' : '',
          c.is_substituted ? 'subd' : '',
          isSel ? 'sel' : '',
          sw.clsName,
        ].filter(Boolean).join(' ');
        const accent = colorForSubject(c.subject);
        const swapAttrs = editActive
          ? `data-swap-cell="1" data-sw-day="${dayObj.day}" data-sw-slot="${sl.global_slot}" data-sw-cls="${E(cls.name)}" data-sw-subj="${E(c.subject)}" data-sw-date="${E(dayDate)}"${sw.clsName === 'swap-invalid' ? ` data-sw-reason="${E(sw.title || 'Недоступно')}"` : ''} draggable="true"${sw.title ? ` title="${E(sw.title)}"` : ''}`
          : `data-pick-cell="1" data-c-day="${dayObj.day}" data-c-slot="${sl.global_slot}" data-c-cls="${E(cls.name)}"`;
        return `
          <td class="${clsNames}" ${swapAttrs}>
            <div class="m-inner" style="border-left-color:${accent}">
              <div class="m-subj">${E(lessonSubjLabel(c))}${roomBadgeHtml}${quickBtnHtml}</div>
              ${tchTxt}
            </div>
          </td>`;
      }).join('');
      const [tStart] = splitTimeRange(sl.time);
      const dayBadge = showDayBanners ? `<div class="slot-day-tag">${E(dayObj.short)}</div>` : '';
      return `
        <tr>
          <td class="slot-sticky">
            ${dayBadge}
            <div style="font-weight:700">${sl.local_slot} ур.</div>
            <div style="font-size:10.5px;color:var(--subtitle)">${E(tStart)}</div>
          </td>
          ${tds}
        </tr>`;
    }).join('');
    return banner + rows;
  }).join('');

  return `
    ${dayBtns}
    ${editBannerHtml}
    ${buildSchoolDetailHtml()}
    <div class="matrix-scroll">
      <table id="schoolMatrix">
        <thead>
          <tr>
            <th class="slot-sticky">Урок</th>
            ${ths}
          </tr>
        </thead>
        <tbody>${bodyRows}</tbody>
      </table>
    </div>`;
}

function buildClassWeekGridHtml(d, isAdmin, editActive) {
  const b = S.boot;
  const activeClsName = (d.class && d.class.name) || S.selectedClass;
  const clsShift = (d.class && d.class.shift) || 1;
  const daysList = Array.isArray(d.days) ? d.days : [];
  const validList = (editActive && S.swapSource && S.swapSource.class_name === activeClsName && S.swapTargets && Array.isArray(S.swapTargets.valid))
    ? S.swapTargets.valid
    : [];
  const cols = daysList.map((dayObj, idx) => {
    const dayIdx = dayObj.day !== undefined ? Number(dayObj.day) : idx;
    const dayDate = (d.date && (d.effective_day === undefined || d.effective_day === null || Number(d.effective_day) === dayIdx))
      ? String(d.date)
      : '';
    const lessons = Array.isArray(dayObj.lessons) ? dayObj.lessons : [];
    const occSet = new Set(lessons.map(l => Number(l.global_slot)));
    const emptyValid = validList.filter(v => Number(v.day) === dayIdx && !occSet.has(Number(v.slot)));
    const items = lessons.map(l => {
      const sw = editActive ? swapCellState(activeClsName, dayIdx, l.global_slot) : { clsName: '', title: '' };
      const swAttrs = editActive
        ? `data-swap-cell="1" data-sw-day="${dayIdx}" data-sw-slot="${l.global_slot}" data-sw-cls="${E(activeClsName)}" data-sw-subj="${E(l.subject)}" data-sw-date="${E(dayDate)}"${sw.clsName === 'swap-invalid' ? ` data-sw-reason="${E(sw.title || 'Недоступно')}"` : ''} draggable="true"${sw.title ? ` title="${E(sw.title)}"` : ''}`
        : '';
      const roomTxt = l.is_split && l.room_2 ? `${l.room_1}/${l.room_2}` : l.room_1;
      const roomPill = isAdmin
        ? `<span class="m-room clickable" ${buildFreeRoomAttrs(dayIdx, l.global_slot, activeClsName, l.subject, l.room_1, l.room_2, l.is_split, dayDate, l.group || 1)}>${E(roomTxt)}</span>`
        : `<span class="m-room">${E(roomTxt)}</span>`;
      const quickBtn = (isAdmin && !editActive)
        ? `<span role="button" tabindex="0" class="les-quick-btn" title="Быстрые действия" ${buildLessonQuickAttrs(dayIdx, l.global_slot, activeClsName, l.subject, l.teacher_1, l.teacher_2, l.room_1, l.room_2, l.is_split, dayDate, l.group || 1)}>▾</span>`
        : '';
      const tchTxt = l.is_split && l.teacher_2 ? `${shortLastName(l.teacher_1)} / ${shortLastName(l.teacher_2)}` : l.teacher_1;
      const tchNode = isAdmin
        ? `<div class="m-tch clickable" ${buildFreeTeacherAttrs(dayIdx, l.global_slot, activeClsName, l.subject, l.teacher_1, l.teacher_2, l.is_split, dayDate, 1)}>${E(tchTxt)}</div>`
        : `<div class="m-tch">${E(tchTxt)}</div>`;
      return {
        slot: Number(l.global_slot),
        html: `
          <div class="class-week-item ${sw.clsName}" ${swAttrs}>
            <div style="display:flex;justify-content:space-between;align-items:center;gap:4px">
              <b>${l.local_slot} ур. · ${E(lessonSubjLabel(l))}</b>
              <span style="display:inline-flex;align-items:center;gap:3px">${roomPill}${quickBtn}</span>
            </div>
            ${tchNode}
          </div>`,
      };
    });
    emptyValid.forEach(v => {
      const gs = Number(v.slot);
      const loc = clsShift === 2 ? gs - 7 : gs;
      items.push({
        slot: gs,
        html: `
          <div class="class-week-item swap-valid" data-swap-cell="1" data-sw-day="${dayIdx}" data-sw-slot="${gs}" data-sw-cls="${E(activeClsName)}" data-sw-subj="" data-sw-date="${E(dayDate)}" title="Перенести сюда">
            <span class="m-move-hint">${loc} ур. · + Перенести</span>
          </div>`,
      });
    });
    items.sort((a, b2) => a.slot - b2.slot);
    const dayTitle = (b.day_names && b.day_names[dayIdx]) || dayObj.name || `День ${dayIdx + 1}`;
    return `
      <div class="class-week-col">
        <div class="class-week-hdr">
          <span>${E(dayTitle)}</span>
          <span class="tch-subj">${lessons.length} ур.</span>
        </div>
        ${items.length ? items.map(x => x.html).join('') : `<div class="tch-subj">Уроков нет</div>`}
      </div>`;
  }).join('');
  return `<div id="classWeekGrid" class="class-week-grid">${cols}</div>`;
}

function buildSchedBodyHtml() {
  if (S.mode === 'school') return buildSchoolMatrixHtml();
  const b = S.boot;
  const d = S.schedData;
  const isAdmin = isAdminUser();
  const editActive = isAdmin && S.mode === 'class' && S.editMode;
  const dayCounts = (d && d.days) ? d.days.map(x => x.lessons.length) : null;
  const activeClsForBadge = S.mode === 'class' ? ((d && d.class && d.class.name) || S.selectedClass) : '';
  const validTargetsAll = (editActive && S.swapSource && S.swapSource.class_name === activeClsForBadge && S.swapTargets && Array.isArray(S.swapTargets.valid))
    ? S.swapTargets.valid
    : [];

  const dayBtns = `<div class="days">${b.day_short.map((n, i) => {
    const cnt = dayCounts ? `<span class="d-cnt">${dayCounts[i]} ур.</span>` : '';
    const swDayCnt = validTargetsAll.filter(v => Number(v.day) === i).length;
    const swBadge = swDayCnt > 0 ? `<span class="d-sw-badge">+${swDayCnt}</span>` : '';
    const isToday = i === realTodayIdx ? ' today' : '';
    const isOn = S.selectedDay === i ? ' on' : '';
    return `<button class="day-btn${isToday}${isOn}" data-pick-day="${i}"><span class="d-name">${n}</span>${cnt}${swBadge}</button>`;
  }).join('')}${S.mode === 'class' ? `<button class="day-btn${S.selectedDay === -1 ? ' on' : ''}" data-pick-day="-1"><span class="d-name">Неделя</span><span class="d-cnt">Пн–Пт</span></button>` : ''}</div>`;

  const editBannerHtml = (S.mode === 'class' && isAdmin) ? buildEditBannerHtml() : '';
  if (!d) return buildMetaStripHtml() + dayBtns + editBannerHtml + `<div class="empty">Нет данных</div>`;

  if (S.mode === 'class' && S.selectedDay === -1) {
    return `${buildMetaStripHtml()}${dayBtns}${editBannerHtml}${buildClassWeekGridHtml(d, isAdmin, editActive)}`;
  }

  let lessons = [];
  let emptyText = 'Уроков нет';
  if (S.mode === 'class') {
    lessons = (d.days[S.selectedDay] || { lessons: [] }).lessons;
  } else if (S.mode === 'teacher') {
    lessons = (d.days[S.selectedDay] || { lessons: [] }).lessons;
    emptyText = 'Свободный или методический день';
  } else {
    lessons = d.lessons || [];
    emptyText = 'Кабинет свободен весь день';
  }

  const activeDate = (d.date && (d.effective_day === undefined || d.effective_day === null || Number(d.effective_day) === Number(S.selectedDay)))
    ? String(d.date)
    : '';
  const activeClsName = S.mode === 'class' ? ((d.class && d.class.name) || S.selectedClass) : '';
  const occupiedSlots = new Set(lessons.map(l => Number(l.global_slot)));
  const emptyValidTargets = (editActive && S.swapSource && S.swapSource.class_name === activeClsName && S.swapTargets && Array.isArray(S.swapTargets.valid))
    ? S.swapTargets.valid.filter(v => Number(v.day) === Number(S.selectedDay) && !occupiedSlots.has(Number(v.slot)))
    : [];

  const headerName = b.day_names[S.selectedDay] || '';
  const countLabel = lessons.length ? `${headerName} · ${lessons.length} ур.` : headerName;

  if (!lessons.length && !emptyValidTargets.length) {
    return `${buildMetaStripHtml()}${dayBtns}${editBannerHtml}<div class="section-hdr">${E(countLabel)}</div><div class="empty">${emptyText}</div>`;
  }

  const rowItems = lessons.map((l, idx) => {
    const [tStart, tEnd] = splitTimeRange(l.time);
    const tState = lessonTimeState(l.time, S.selectedDay);
    const accent = colorForSubject(l.subject);
    const isExpanded = !editActive && S.expandedIdx === idx;
    const subTag = lessonStatusBadgeHtml(l);
    const nowDot = tState === 'now' ? `<span class="now-dot" title="Идёт сейчас"></span>` : '';

    let midHtml = '';
    let rightHtml = '';

    if (S.mode === 'class') {
      const lesDayForFt = l.day !== undefined ? l.day : S.selectedDay;
      const teachersLine = l.is_split && l.teacher_2
        ? `<div class="split-line">${isAdmin ? `<span role="button" tabindex="0" class="les-tch-click" ${buildFreeTeacherAttrs(lesDayForFt, l.global_slot, activeClsName || l.class_name, l.subject, l.teacher_1, l.teacher_2, l.is_split, activeDate, 1)}>1 гр · ${E(l.teacher_1)}</span>` : `<span>1 гр · ${E(l.teacher_1)}</span>`}<span>каб. ${E(l.room_1)}</span></div>
           <div class="split-line">${isAdmin ? `<span role="button" tabindex="0" class="les-tch-click" ${buildFreeTeacherAttrs(lesDayForFt, l.global_slot, activeClsName || l.class_name, l.subject_2 || l.subject, l.teacher_1, l.teacher_2, l.is_split, activeDate, 2)}>2 гр · ${E(l.teacher_2)}</span>` : `<span>2 гр · ${E(l.teacher_2)}</span>`}<span>каб. ${E(l.room_2)}</span></div>`
        : `<div class="les-sub">${isAdmin ? `<span role="button" tabindex="0" class="les-tch-click" ${buildFreeTeacherAttrs(lesDayForFt, l.global_slot, activeClsName || l.class_name, l.subject, l.teacher_1, l.teacher_2, l.is_split, activeDate, 1)}>${E(l.teacher_1)}</span>` : E(l.teacher_1)}</div>`;
      const topicHtml = l.topic
        ? `<div class="les-topic">📚 ${E(l.topic)}${l.topic_part ? ` (${E(l.topic_part)})` : ''}</div>`
        : '';
      const roomTxt = l.is_split && l.room_2 ? `${E(l.room_1)} / ${E(l.room_2)}` : E(l.room_1);
      const quickTag = (isAdmin && !editActive)
        ? `<span role="button" tabindex="0" class="les-quick-btn" title="Быстрые действия" ${buildLessonQuickAttrs(lesDayForFt, l.global_slot, activeClsName || l.class_name, l.subject, l.teacher_1, l.teacher_2, l.room_1, l.room_2, l.is_split, activeDate, l.group || 1)}>▾</span>`
        : '';
      midHtml = `
        <div class="les-title-row">${nowDot}<span class="les-subj">${E(lessonSubjLabel(l))}</span>${subTag}${quickTag}</div>
        ${teachersLine}
        ${topicHtml}`;
      if (roomTxt) {
        rightHtml = isAdmin
          ? `<div class="room-pill clickable" ${buildFreeRoomAttrs(lesDayForFt, l.global_slot, activeClsName || l.class_name, l.subject, l.room_1, l.room_2, l.is_split, activeDate, l.group || 1)}>${roomTxt}</div>`
          : `<div class="room-pill">${roomTxt}</div>`;
      }
    } else if (S.mode === 'teacher') {
      const grp = l.group ? ` · ${l.group} гр.` : '';
      const frSlotT = l.global_slot !== undefined ? l.global_slot : (l.shift === 2 ? Number(l.local_slot) + 7 : Number(l.local_slot));
      const frGroupT = l.is_split ? (Number(l.group) === 2 ? 2 : 1) : (Number(l.group) || 1);
      const frRoom1T = l.room_1 || (frGroupT === 2 ? '' : (l.room || ''));
      const frRoom2T = l.is_split ? (l.room_2 || (frGroupT === 2 ? (l.room || '') : '')) : '';
      const quickTagT = isAdmin
        ? `<span role="button" tabindex="0" class="les-quick-btn" title="Быстрые действия" ${buildLessonQuickAttrs(l.day !== undefined ? l.day : S.selectedDay, frSlotT, l.class_name, l.subject, frGroupT === 2 ? '' : S.selectedTeacher, frGroupT === 2 ? S.selectedTeacher : '', frRoom1T, frRoom2T, l.is_split, activeDate, frGroupT)}>▾</span>`
        : '';
      midHtml = `
        <div class="les-title-row">${nowDot}<span class="cls-tag">${E(l.class_name)}</span><span class="les-subj">${E(lessonSubjLabel(l))}</span>${subTag}${quickTagT}</div>
        <div class="les-sub">${l.shift} смена${grp}</div>`;
      if (l.room) {
        rightHtml = isAdmin
          ? `<div class="room-pill clickable" ${buildFreeRoomAttrs(l.day !== undefined ? l.day : S.selectedDay, frSlotT, l.class_name, l.subject, frRoom1T, frRoom2T, l.is_split, activeDate, frGroupT)}>${E(l.room)}</div>`
          : `<div class="room-pill">${E(l.room)}</div>`;
      }
    } else {
      midHtml = `
        <div class="les-title-row">${nowDot}<span class="cls-tag">${E(l.class_name)}</span><span class="les-subj">${E(lessonSubjLabel(l))}</span></div>
        <div class="les-sub">${E(l.teacher)} · ${l.shift} смена</div>`;
    }

    const drawerHtml = isExpanded ? `
      <div class="les-drawer">
        ${l.substitution_note ? `<div class="drawer-note">${E(l.substitution_note)}</div>` : ''}
        <div class="drawer-actions">${buildLessonActionsHtml(l)}</div>
      </div>` : '';

    const lesDay = l.day !== undefined ? l.day : S.selectedDay;
    const sw = editActive ? swapCellState(activeClsName, lesDay, l.global_slot) : { clsName: '', title: '' };
    const rowAttrs = editActive
      ? `data-swap-cell="1" data-sw-day="${lesDay}" data-sw-slot="${l.global_slot}" data-sw-cls="${E(activeClsName)}" data-sw-subj="${E(l.subject)}" data-sw-date="${E(activeDate)}"${sw.clsName === 'swap-invalid' ? ` data-sw-reason="${E(sw.title || 'Недоступно')}"` : ''} draggable="true"${sw.title ? ` title="${E(sw.title)}"` : ''}`
      : '';
    const mainAttrs = editActive ? '' : `data-expand-row="${idx}"`;

    return {
      slot: Number(l.global_slot ?? idx),
      html: `
        <div class="lesson-row ${tState} ${sw.clsName}" ${rowAttrs}>
          <button class="lesson-main" ${mainAttrs}>
            <div class="time-col">
              <span class="t-start">${E(tStart)}</span>
              <span class="t-end">${E(tEnd)}</span>
              <span class="t-slot">${l.local_slot} ур.</span>
            </div>
            <div class="cat-bar" style="background:${accent}"></div>
            <div class="les-mid">${midHtml}</div>
            ${rightHtml}
          </button>
          ${drawerHtml}
        </div>`,
    };
  });

  const clsShift = (d.class && d.class.shift) || 1;
  emptyValidTargets.forEach(v => {
    const gSlot = Number(v.slot);
    const localSlot = clsShift === 2 ? gSlot - 7 : gSlot;
    const rc = (v.room_changes && v.room_changes.length) ? v.room_changes.join('; ') : '';
    const titleTxt = rc ? `Перенести сюда (${rc})` : 'Перенести сюда';
    rowItems.push({
      slot: gSlot,
      html: `
        <div class="lesson-row swap-valid" data-swap-cell="1" data-sw-day="${S.selectedDay}" data-sw-slot="${gSlot}" data-sw-cls="${E(activeClsName)}" data-sw-subj="" data-sw-date="${E(activeDate)}" title="${E(titleTxt)}">
          <button type="button" class="lesson-main">
            <div class="time-col">
              <span class="t-slot">${localSlot} ур.</span>
            </div>
            <div class="cat-bar" style="background:#22c55e"></div>
            <div class="les-mid">
              <div class="les-title-row"><span class="les-subj" style="color:#16a34a">+ Перенести сюда</span></div>
              ${rc ? `<div class="les-sub">${E(rc)}</div>` : ''}
            </div>
          </button>
        </div>`,
    });
  });

  rowItems.sort((a, b2) => a.slot - b2.slot);
  const rowsHtml = rowItems.map(x => x.html).join('');

  return `${buildMetaStripHtml()}${dayBtns}${editBannerHtml}<div class="section-hdr">${E(countLabel)}</div><div class="card">${rowsHtml}</div>`;
}

function renderSched() {
  const b = S.boot;
  if (!b.classes.length) {
    return `<div class="empty">База школы пока пуста. Загрузите демо-базу или Excel через команды бота.</div>`;
  }
  const searchPh = {
    class: 'Поиск класса (например 9А, 7, 11)...',
    teacher: 'Поиск учителя по имени или предмету...',
    room: 'Поиск кабинета (номер, этаж, профиль)...',
  }[S.mode] || '';
  const searchBar = searchPh ? `
    <div class="search-wrap">
      ${SEARCH_SVG}
      <input id="schedSearch" class="search" type="search" placeholder="${searchPh}" value="${E(S.query)}" />
      <button id="clearSearchBtn" class="search-clear" style="display:${S.query ? 'flex' : 'none'}" aria-label="Очистить">✕</button>
    </div>` : '';

  return `
    <div class="seg">
      <button class="${S.mode === 'class' ? 'on' : ''}" data-set-mode="class">Классы</button>
      <button class="${S.mode === 'teacher' ? 'on' : ''}" data-set-mode="teacher">Учителя</button>
      <button class="${S.mode === 'room' ? 'on' : ''}" data-set-mode="room">Кабинеты</button>
      <button class="${S.mode === 'school' ? 'on' : ''}" data-set-mode="school">Вся школа</button>
    </div>
    ${searchBar}
    <div id="selectorResults">${buildSelectorHtml()}</div>
    <div id="schedBody">${buildSchedBodyHtml()}</div>
  `;
}

function buildBellPresetsPanelHtml(d) {
  if (!isAdminUser()) return '';
  const presets = Array.isArray(d.presets) ? d.presets : [];
  const defaults = d.defaults || {};
  const rowsHtml = presets.map(p => {
    const badges = [
      defaults.mon === p.id ? `<span class="ok-tag">Пн</span>` : '',
      defaults.regular === p.id ? `<span class="ok-tag">Вт–Пт</span>` : '',
    ].filter(Boolean).join(' ');
    const customBtns = !p.is_builtin ? `
      <button type="button" class="btn-mini" data-bell-edit="${E(p.id)}">Изм.</button>
      <button type="button" class="btn-mini danger" data-bell-del="${E(p.id)}">Удалить</button>
    ` : '';
    return `
      <div class="bell-preset-row">
        <div class="bell-preset-head">
          <div>
            <div style="font-weight:600;font-size:13.5px">${E(p.name)} ${badges}</div>
            ${p.description ? `<div class="tch-subj">${E(p.description)}</div>` : ''}
          </div>
        </div>
        <div class="bell-preset-actions">
          <button type="button" class="btn-mini" data-bell-default-mon="${E(p.id)}">По умолч. Пн</button>
          <button type="button" class="btn-mini" data-bell-default-reg="${E(p.id)}">По умолч. Вт–Пт</button>
          <button type="button" class="btn-mini" data-bell-clone="${E(p.id)}">Клон</button>
          <button type="button" class="btn-mini" data-bell-assign-date="${E(p.id)}">На дату</button>
          ${customBtns}
        </div>
      </div>`;
  }).join('');
  return `
    <div id="bellPresetsPanel" class="card bell-presets-card">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:8px">
        <span style="font-weight:700;font-size:14px">⚙️ Режимы звонков</span>
        <button type="button" class="btn-mini" data-action="newBellPreset">+ Новый режим звонков</button>
      </div>
      ${rowsHtml || '<div class="tch-subj">Нет доступных режимов</div>'}
    </div>`;
}

function renderBells() {
  const d = S.bellsData;
  if (!d) return `<div class="empty">Загрузка звонков…</div>`;
  const presets = Array.isArray(d.presets) ? d.presets : [];
  const customTabs = presets.filter(p => !p.is_builtin).map(p => [`preset:${p.id}`, p.name]);
  const tabs = [
    d.shortened ? ['short', 'Сокр.'] : null,
    ['s1', '1 смена'],
    ['s2', '2 смена'],
    ['mon', 'Пн (ВД)'],
    ...customTabs,
    ['cant', 'Столовая'],
    ['cal', 'График'],
  ].filter(Boolean);

  let content = '';
  if (S.bellsTab === 'cal') {
    const cal = d.calendar || {};
    const status = cal.selected_status;
    const statusBadge = status ? `
      <div class="card" style="padding:12px 14px;margin-bottom:10px">
        <div class="tch-subj" style="margin-bottom:4px">Выбранная дата · ${E(status.date)}</div>
        <div style="font-weight:700;font-size:15px">${E(status.summary || '')}</div>
        ${status.compensation ? `<div class="warn-tag" style="margin-top:6px;display:inline-block">Учимся по расписанию Пн (${E(status.compensation.replaces)})</div>` : ''}
      </div>` : '';
    const periodsHtml = (cal.periods || []).map(p => `
      <div class="simple-row" style="flex-direction:column;align-items:flex-start;gap:3px">
        <div style="display:flex;width:100%;justify-content:space-between;align-items:center;gap:8px">
          <span style="font-weight:600;font-size:14px">${E(p.title)}</span>
          <span class="room-pill">${E(p.duration)}</span>
        </div>
        <div class="tch-subj">${E(p.start)} — ${E(p.end)}${p.note ? ` · ${E(p.note)}` : ''}</div>
      </div>`).join('');
    const compHtml = (cal.compensation_days || []).map(c => `
      <div class="simple-row" style="flex-direction:column;align-items:flex-start;gap:2px">
        <div style="display:flex;width:100%;justify-content:space-between;align-items:center;gap:8px">
          <span style="font-weight:600;font-size:14px">${E(c.date)} (${E(c.actual_day_ru)})</span>
          <span class="room-pill">за Пн</span>
        </div>
        <div class="tch-subj">${E(c.label)}</div>
      </div>`).join('');
    content = `
      ${statusBadge}
      <div class="section-hdr">Календарный график 2026–2027 (Приказ № 156/2)</div>
      <div class="card">${periodsHtml}</div>
      <div class="section-hdr">Компенсация понедельников</div>
      <div class="card">${compHtml}</div>`;
  } else if (S.bellsTab === 'cant') {
    const items = d.canteen.filter(c => c.shift === S.canteenShift);
    const shiftBreaks = S.canteenShift === 1 ? [2, 3, 4] : [1, 2, 3];
    const shiftSeg = `<div class="seg">
      <button class="${S.canteenShift === 1 ? 'on' : ''}" data-canteen-shift="1">1 смена (2–4 пер.)</button>
      <button class="${S.canteenShift === 2 ? 'on' : ''}" data-canteen-shift="2">2 смена (1–3 пер.)</button>
    </div>`;
    const breaksHtml = shiftBreaks.map(brk => {
      const list = items.filter(c => c.break_number === brk);
      const chips = list.length
        ? list.map(c => `<span class="chip">${E(c.class_name)} · ст. ${c.table_number}</span>`).join('')
        : `<span class="tch-subj">Нет классов</span>`;
      return `
        <div class="simple-row" style="flex-direction:column;align-items:flex-start;gap:2px">
          <div style="font-weight:600;font-size:15px">${brk}-я перемена</div>
          <div class="chips">${chips}</div>
        </div>`;
    }).join('');
    const off = d.official_canteen;
    let offHtml = '';
    if (off && off.shifts && off.shifts[String(S.canteenShift)]) {
      const offRows = off.shifts[String(S.canteenShift)].map(row => {
        const chips = (row.classes || []).length
          ? row.classes.map(cn => `<span class="chip">${E(cn)}</span>`).join('')
          : `<span class="tch-subj">Нет классов</span>`;
        return `
          <div class="simple-row" style="flex-direction:column;align-items:flex-start;gap:2px">
            <div style="display:flex;width:100%;justify-content:space-between;align-items:center">
              <span style="font-weight:600;font-size:15px">${row.break_number}-я перемена</span>
              <span class="room-pill">${E(row.time)}</span>
            </div>
            <div class="chips">${chips}</div>
          </div>`;
      }).join('');
      offHtml = `
        <div class="section-hdr">Официальный график СОШ № 1 (Приказ № 156/12 от 28.08.2026)</div>
        <div class="card">
          ${offRows}
          ${off.benefit_lunch ? `<div class="simple-row"><span class="tch-subj">${E(off.benefit_lunch)}</span></div>` : ''}
        </div>`;
    }
    content = shiftSeg + `<div class="section-hdr">Расчёт по текущей базе</div><div class="card">${breaksHtml}</div>` + offHtml;
  } else {
    let rows = [];
    if (String(S.bellsTab || '').startsWith('preset:')) {
      const pId = String(S.bellsTab).slice(7);
      const preset = presets.find(p => p.id === pId);
      if (preset && Array.isArray(preset.slots)) {
        rows = preset.slots.map(sl => {
          const s1 = sl.shift1_lesson !== null && sl.shift1_lesson !== undefined;
          const s2 = sl.shift2_lesson !== null && sl.shift2_lesson !== undefined;
          let lbl = `Слот ${sl.global_slot}`;
          if (s1 && s2) lbl = `1 см ${sl.shift1_lesson} / 2 см ${sl.shift2_lesson}`;
          else if (s1) lbl = `1 см · ${sl.shift1_lesson}`;
          else if (s2) lbl = `2 см · ${sl.shift2_lesson}`;
          return [lbl, `${sl.start}–${sl.end}`, sl.note || ''];
        });
      }
    } else if (S.bellsTab === 'short' && d.shortened_bells) {
      rows = d.shortened_bells.map(b => [
        b.shift1_lesson !== null ? `1 см · ${b.shift1_lesson}` : `2 см · ${b.shift2_lesson}`,
        b.time,
        `${d.shortened.lesson_minutes} мин`,
      ]);
    } else if (S.bellsTab === 's1') {
      rows = d.regular.filter(b => b.shift1_lesson !== null).map(b => [
        `${b.shift1_lesson} урок`,
        b.time,
        [2, 3, 4].includes(b.shift1_lesson) ? 'Столовая' : '',
      ]);
    } else if (S.bellsTab === 's2') {
      rows = d.regular.filter(b => b.shift2_lesson !== null).map(b => [
        b.shift2_lesson === 0 ? '0* урок' : `${b.shift2_lesson} урок`,
        b.time,
        [1, 2, 3].includes(b.shift2_lesson) ? 'Столовая' : '',
      ]);
    } else {
      rows = d.monday.map(b => [
        b.shift1_lesson !== null ? `1 см · ${b.shift1_lesson}` : `2 см · ${b.shift2_lesson}`,
        b.time,
        b.note ? 'ВД' : '',
      ]);
    }
    const tableHtml = rows.length
      ? `<div class="card">${rows.map(r => `
        <div class="simple-row">
          <span class="bell-slot">${E(r[0])}</span>
          <span class="bell-time">${E(r[1])}</span>
          ${r[2] ? `<span class="room-pill">${E(r[2])}</span>` : ''}
        </div>`).join('')}</div>`
      : `<div class="empty">Нет слотов звонков</div>`;
    content = tableHtml + buildBellPresetsPanelHtml(d);
  }

  return `<div class="seg scroll-seg">${tabs.map(t => `<button class="${S.bellsTab === t[0] ? 'on' : ''}" data-bells-tab="${E(t[0])}">${E(t[1])}</button>`).join('')}</div>${content}`;
}

