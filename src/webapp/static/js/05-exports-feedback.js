const TAB_TITLES = {
  sched: 'Расписание',
  bells: 'Звонки',
  subs: 'На день',
  admin: 'Учебный год',
};

const EXCEL_URL = '/api/export/school.xlsx';

function syncBackButton() {
  if (!tg || !tg.BackButton) return;
  try {
    const canGoBack = Boolean(S.actionOpen) || S.feedbackOpen || S.history.length > 0 || Boolean(S.selectedSchoolCell) || S.showTeacherPicker || S.expandedIdx >= 0;
    if (canGoBack) tg.BackButton.show();
    else tg.BackButton.hide();
  } catch (_) {}
}

function pushHistory() {
  S.history.push({
    tab: S.tab,
    mode: S.mode,
    selectedClass: S.selectedClass,
    selectedTeacher: S.selectedTeacher,
    selectedRoom: S.selectedRoom,
    selectedDay: S.selectedDay,
    schoolShift: S.schoolShift,
    schoolGrade: S.schoolGrade,
    schoolDay: S.schoolDay,
  });
  if (S.history.length > 20) S.history.shift();
}

async function goBack() {
  haptic();
  if (S.actionOpen) {
    closeActionSheet();
    return;
  }
  if (S.feedbackOpen) {
    closeFeedbackSheet();
    return;
  }
  if (S.selectedSchoolCell) {
    S.selectedSchoolCell = null;
    const sc = document.querySelector('.matrix-scroll');
    const sx = sc ? sc.scrollLeft : 0;
    const sy = sc ? sc.scrollTop : 0;
    const bodyEl = document.getElementById('schedBody');
    if (bodyEl) bodyEl.innerHTML = buildSchedBodyHtml();
    const sc2 = document.querySelector('.matrix-scroll');
    if (sc2) { sc2.scrollLeft = sx; sc2.scrollTop = sy; }
    syncBackButton();
    return;
  }
  if (S.expandedIdx >= 0) {
    S.expandedIdx = -1;
    const bodyEl = document.getElementById('schedBody');
    if (bodyEl) bodyEl.innerHTML = buildSchedBodyHtml();
    syncBackButton();
    return;
  }
  if (S.showTeacherPicker) {
    S.showTeacherPicker = false;
    S.absentDropdownOpen = false;
    render();
    return;
  }
  const prev = S.history.pop();
  if (!prev) {
    syncBackButton();
    return;
  }
  Object.assign(S, prev);
  storeSet('st_mode', S.mode);
  document.querySelectorAll('#nav button').forEach(b => b.classList.toggle('on', b.dataset.tab === S.tab));
  try {
    if (S.tab === 'sched') await loadCurrentSchedule();
    else if (S.tab === 'bells') await loadBells();
    else if (S.tab === 'subs') {
      await Promise.all([loadSubs(), S.bellsData ? Promise.resolve() : loadBells().catch(() => null)]);
    } else {
      await loadBootstrap();
      if (S.tab === 'admin') await loadYear();
    }
  } catch (e) {
    toast(e.message);
  }
  render();
}

async function exportExcelSafe() {
  const absUrl = new URL(EXCEL_URL, window.location.origin).href;
  const triggerExternalDownload = () => {
    if (tg && tg.isVersionAtLeast && tg.isVersionAtLeast('8.0') && typeof tg.downloadFile === 'function') {
      try {
        tg.downloadFile({ url: absUrl, file_name: 'raspisanie_vsey_shkoly.xlsx' });
        return;
      } catch (_) {}
    }
    if (tg && typeof tg.openLink === 'function') {
      try {
        tg.openLink(absUrl);
        return;
      } catch (_) {}
    }
    const a = document.createElement('a');
    a.href = EXCEL_URL;
    a.download = 'raspisanie_vsey_shkoly.xlsx';
    document.body.appendChild(a);
    a.click();
    a.remove();
  };

  const sendToChat = async () => {
    try {
      await api('/api/export/school-to-chat', { method: 'POST', body: '{}' });
      toast('✅ Файл отправлен в чат с ботом');
    } catch (e) {
      toast(e.message);
    }
  };

  if (tg && typeof tg.showPopup === 'function') {
    try {
      tg.showPopup(
        {
          title: 'Экспорт расписания',
          message: 'Выберите способ получения Excel-файла, чтобы не закрывать приложение:',
          buttons: [
            { id: 'chat', type: 'default', text: 'Отправить в чат' },
            { id: 'download', type: 'default', text: 'Скачать файл' },
            { id: 'cancel', type: 'cancel' },
          ],
        },
        btnId => {
          if (btnId === 'chat') sendToChat();
          else if (btnId === 'download') triggerExternalDownload();
        }
      );
      return;
    } catch (_) {}
  }

  if (tg && tg.initData) {
    await sendToChat();
  } else {
    triggerExternalDownload();
  }
}

async function exportTemplateSafe(mode) {
  const urlPath = `/api/export/template.xlsx?mode=${encodeURIComponent(mode)}`;
  const fname = mode === 'empty' ? 'shablon_empty.xlsx' : 'shablon_tekushchaya_baza.xlsx';
  const absUrl = new URL(urlPath, window.location.origin).href;
  const triggerDownload = () => {
    if (tg && tg.isVersionAtLeast && tg.isVersionAtLeast('8.0') && typeof tg.downloadFile === 'function') {
      try { tg.downloadFile({ url: absUrl, file_name: fname }); return; } catch (_) {}
    }
    if (tg && typeof tg.openLink === 'function') {
      try { tg.openLink(absUrl); return; } catch (_) {}
    }
    const a = document.createElement('a');
    a.href = urlPath;
    a.download = fname;
    document.body.appendChild(a);
    a.click();
    a.remove();
  };
  const sendToChat = async () => {
    try {
      await api('/api/export/template-to-chat', { method: 'POST', body: JSON.stringify({ mode }) });
      toast('✅ Шаблон отправлен в чат с ботом');
    } catch (e) {
      toast(e.message);
    }
  };
  if (tg && typeof tg.showPopup === 'function') {
    try {
      tg.showPopup(
        {
          title: mode === 'empty' ? 'Пустой шаблон' : 'Заполненный шаблон',
          message: 'Выберите способ получения Excel-шаблона:',
          buttons: [
            { id: 'chat', type: 'default', text: 'Отправить в чат' },
            { id: 'download', type: 'default', text: 'Скачать файл' },
            { id: 'cancel', type: 'cancel' },
          ],
        },
        btnId => {
          if (btnId === 'chat') sendToChat();
          else if (btnId === 'download') triggerDownload();
        }
      );
      return;
    } catch (_) {}
  }
  if (tg && tg.initData) await sendToChat();
  else triggerDownload();
}

async function exportDayExcelSafe(dateStr) {
  const dt = String(dateStr || S.selectedDate || '').trim();
  const urlPath = `/api/export/day.xlsx?date=${encodeURIComponent(dt)}`;
  const fname = `raspisanie_na_${dt || 'day'}.xlsx`;
  const absUrl = new URL(urlPath, window.location.origin).href;
  const triggerDownload = () => {
    if (tg && tg.isVersionAtLeast && tg.isVersionAtLeast('8.0') && typeof tg.downloadFile === 'function') {
      try { tg.downloadFile({ url: absUrl, file_name: fname }); return; } catch (_) {}
    }
    if (tg && typeof tg.openLink === 'function') {
      try { tg.openLink(absUrl); return; } catch (_) {}
    }
    const a = document.createElement('a');
    a.href = urlPath;
    a.download = fname;
    document.body.appendChild(a);
    a.click();
    a.remove();
  };
  const sendToChat = async () => {
    try {
      await api('/api/export/day-to-chat', { method: 'POST', body: JSON.stringify({ date: dt }) });
      toast('✅ Расписание на день отправлено в чат с ботом');
    } catch (e) {
      toast(e.message);
    }
  };
  if (tg && typeof tg.showPopup === 'function') {
    try {
      tg.showPopup(
        {
          title: `Экспорт на ${dt || 'день'}`,
          message: 'Выберите способ получения Excel-файла на день:',
          buttons: [
            { id: 'chat', type: 'default', text: 'Отправить в чат' },
            { id: 'download', type: 'default', text: 'Скачать файл' },
            { id: 'cancel', type: 'cancel' },
          ],
        },
        btnId => {
          if (btnId === 'chat') sendToChat();
          else if (btnId === 'download') triggerDownload();
        }
      );
      return;
    } catch (_) {}
  }
  if (tg && tg.initData) await sendToChat();
  else triggerDownload();
}

async function exportPdfSafe(opts = {}) {
  const mode = opts.mode === 'day' ? 'day' : 'schedule';
  const payload = { mode };
  let pdfUrl = '/api/export/schedule.pdf';
  let fname = 'raspisanie.pdf';
  if (mode === 'day') {
    const dt = String(opts.date || S.selectedDate || '').trim();
    payload.date = dt;
    pdfUrl = `/api/export/day.pdf?date=${encodeURIComponent(dt)}`;
    fname = `raspisanie_na_${dt || 'day'}.pdf`;
  } else if (opts.class_name) {
    payload.class_name = opts.class_name;
    pdfUrl = `/api/export/schedule.pdf?class_name=${encodeURIComponent(opts.class_name)}`;
    fname = `raspisanie_${opts.class_name}.pdf`;
  } else {
    const sh = Number(opts.shift || S.schoolShift || 1);
    payload.shift = sh;
    pdfUrl = `/api/export/schedule.pdf?shift=${encodeURIComponent(String(sh))}`;
    fname = `raspisanie_smena_${sh}.pdf`;
  }

  try {
    const res = await api('/api/export/send-pdf', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    toast(`✅ PDF отправлен в чат (${res.filename || fname})`);
    return;
  } catch (_) {
    // Fallback to authenticated Blob download below
  }

  const headers = { 'X-Pinggy-No-Screen': '1' };
  if (tg && tg.initData) headers['X-Telegram-Init-Data'] = tg.initData;
  const dlRes = await fetch(pdfUrl, { headers });
  if (!dlRes.ok) {
    const errData = await dlRes.json().catch(() => ({}));
    throw new Error(errData.error || `Ошибка выгрузки PDF (HTTP ${dlRes.status})`);
  }
  const blob = await dlRes.blob();
  const blobUrl = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = blobUrl;
  a.download = fname;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(blobUrl), 2000);
  toast('📄 PDF сформирован');
}

async function _downloadAdminXlsxSafe(urlPath, fname) {
  const absUrl = new URL(urlPath, window.location.origin).href;
  const hasInitData = Boolean(tg && tg.initData);
  if (!hasInitData && tg && tg.isVersionAtLeast && tg.isVersionAtLeast('8.0') && typeof tg.downloadFile === 'function') {
    try {
      tg.downloadFile({ url: absUrl, file_name: fname });
      return;
    } catch (_) {}
  }
  const headers = { 'X-Pinggy-No-Screen': '1' };
  if (hasInitData) headers['X-Telegram-Init-Data'] = tg.initData;
  const res = await fetch(urlPath, { headers });
  if (!res.ok) {
    const errData = await res.json().catch(() => ({}));
    throw new Error(errData.error || `Ошибка выгрузки (HTTP ${res.status})`);
  }
  const blob = await res.blob();
  const blobUrl = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = blobUrl;
  a.download = fname;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(blobUrl), 2000);
  toast(`📥 Файл ${fname} скачан`);
}

async function exportKtpTemplateSafe() {
  await _downloadAdminXlsxSafe('/api/admin/ktp/template.xlsx', 'ktp_template.xlsx');
}

async function exportKtpExcelSafe(cls, subj, start, end) {
  const c = String(cls || S.ktpClass || '').trim();
  const s = String(subj || S.ktpSubject || '').trim();
  if (!c || !s) {
    toast('Выберите класс и предмет для выгрузки КТП');
    return;
  }
  const params = new URLSearchParams({ class_name: c, subject: s });
  const sd = String(start || S.ktpStart || '').trim();
  const ed = String(end || S.ktpEnd || '').trim();
  if (sd) params.set('start_date', sd);
  if (ed) params.set('end_date', ed);
  const safeCls = c.replace(/[^a-zA-Z0-9а-яА-Я_-]+/g, '_');
  const safeSubj = s.replace(/[^a-zA-Z0-9а-яА-Я_-]+/g, '_');
  await _downloadAdminXlsxSafe(`/api/admin/ktp/export.xlsx?${params.toString()}`, `ktp_${safeCls}_${safeSubj}.xlsx`);
}

function ensureActionOverlay() {
  let ov = document.getElementById('actionOverlay');
  if (!ov) {
    ov = document.createElement('div');
    ov.id = 'actionOverlay';
    ov.className = 'sheet-overlay';
    ov.style.display = 'none';
    ov.innerHTML = '<div id="actionSheet" class="sheet"></div>';
    document.body.appendChild(ov);
  }
  return ov;
}

function openActionSheet(html) {
  const ov = ensureActionOverlay();
  S.actionOpen = true;
  const sh = document.getElementById('actionSheet');
  if (sh) sh.innerHTML = html;
  ov.style.display = 'flex';
  syncBackButton();
}

function closeActionSheet() {
  S.actionOpen = false;
  const ov = document.getElementById('actionOverlay');
  if (ov) ov.style.display = 'none';
  syncBackButton();
}

function renderFreeRoomsSheetContent(ctx, data, errMsg) {
  const c = ctx || {};
  const grp = Number(c.group) === 2 ? 2 : 1;
  const curRoom = c.is_split && grp === 2 ? (c.room2 || '') : (c.room || '');
  const scope = c.date ? (c.scope || 'day') : 'master';
  const scopeBar = c.date ? `
    <div class="seg" style="margin-bottom:8px">
      <button type="button" class="${scope === 'day' ? 'on' : ''}" data-fr-scope="day">На день (${E(formatDdMm(c.date))})</button>
      <button type="button" class="${scope === 'master' ? 'on' : ''}" data-fr-scope="master">На весь год</button>
    </div>` : '';
  const groupBar = c.is_split ? `
    <div class="seg" style="margin-bottom:8px">
      <button type="button" class="${grp === 1 ? 'on' : ''}" data-fr-group="1">1 группа (каб. ${E(c.room || '—')})</button>
      <button type="button" class="${grp === 2 ? 'on' : ''}" data-fr-group="2">2 группа (каб. ${E(c.room2 || '—')})</button>
    </div>` : '';

  let body = '';
  if (errMsg) {
    body = `<div class="empty" style="margin:8px 0">${E(errMsg)}</div>`;
  } else if (!data) {
    body = `<div class="empty" style="margin:8px 0">Поиск свободных кабинетов…</div>`;
  } else {
    const reqInfo = (data.required_type && data.required_type !== 'general')
      ? `<div class="meta-strip" style="padding:0 0 8px"><span>Профиль: <b style="color:var(--text)">${E(data.required_type_label || data.required_type)}</b>${data.is_hard_specialized ? ' (обязательный)' : ''}</span></div>`
      : '';
    const renderRoomGroup = (title, rooms) => {
      if (!Array.isArray(rooms) || !rooms.length) return '';
      const btns = rooms.map(r => `
        <button type="button" class="pick-item${r.is_current ? ' sel-green' : ''}" style="display:flex;justify-content:space-between;align-items:center;gap:8px;width:100%" data-apply-free-room="${E(r.number)}">
          <span><b>каб. ${E(r.number)}</b> · ${Number(r.floor || 1)} эт. · вмест. ${Number(r.capacity || 1)}</span>
          <span class="room-pill">${E(r.room_type_label || r.room_type || '')}${r.is_current ? ' ✓' : ''}</span>
        </button>`).join('');
      return `
        <div class="section-hdr" style="padding:8px 2px 5px">${E(title)} (${rooms.length})</div>
        <div style="display:flex;flex-direction:column;gap:6px;margin-bottom:6px">${btns}</div>`;
    };
    const groupsHtml =
      renderRoomGroup('Рекомендованные по профилю', data.preferred) +
      renderRoomGroup('Обычные кабинеты', data.regular) +
      renderRoomGroup('Другие профильные', data.other_specialized);
    body = reqInfo + (groupsHtml || `<div class="empty" style="margin:8px 0">Нет свободных кабинетов на этот урок</div>`);
  }

  const jumpBtn = curRoom
    ? `<button type="button" class="btn sec" style="width:100%;justify-content:center;margin-top:10px" data-jump-room-sched="${E(curRoom)}">Открыть расписание кабинета ${E(curRoom)}</button>`
    : '';

  return `
    <div class="sheet-hdr">
      <div>
        <div class="sheet-title">🏫 Свободные кабинеты</div>
        <div class="tch-subj">${E(c.class_name || '')}${c.subject ? ` · ${E(c.subject)}` : ''}${c.slot ? ` · слот ${Number(c.slot)}` : ''}</div>
      </div>
      <button type="button" class="sheet-close" id="actionCloseBtn" aria-label="Закрыть">✕</button>
    </div>
    ${scopeBar}
    ${groupBar}
    <div style="max-height:54vh;overflow-y:auto">${body}</div>
    ${jumpBtn}`;
}

async function loadAndRenderFreeRoomsSheet() {
  const c = S.freeRoomCtx;
  if (!c) return;
  openActionSheet(renderFreeRoomsSheetContent(c, null, ''));
  const grp = Number(c.group) === 2 ? 2 : 1;
  const curRoom = c.is_split && grp === 2 ? (c.room2 || '') : (c.room || '');
  const exclRoom = c.is_split ? (grp === 2 ? (c.room || '') : (c.room2 || '')) : '';
  const params = new URLSearchParams({
    slot: String(Number(c.slot || 1)),
    subject: String(c.subject || ''),
    current_room: String(curRoom || ''),
    exclude_room: String(exclRoom || ''),
  });
  if (c.scope === 'day' && c.date) {
    params.set('date', String(c.date));
  } else {
    params.set('day', String(Number(c.day ?? S.selectedDay ?? 0)));
  }
  try {
    const res = await api(`/api/admin/free-rooms?${params.toString()}`);
    if (S.actionOpen && S.freeRoomCtx) {
      openActionSheet(renderFreeRoomsSheetContent(S.freeRoomCtx, res, ''));
    }
  } catch (e) {
    if (S.actionOpen && S.freeRoomCtx) {
      openActionSheet(renderFreeRoomsSheetContent(S.freeRoomCtx, null, e.message || 'Ошибка загрузки'));
    }
  }
}

async function openFreeRoomsSheet(ctx) {
  const c = Object.assign({}, ctx || {});
  c.scope = c.date ? (c.scope || 'day') : 'master';
  c.group = Number(c.group) === 2 ? 2 : 1;
  S.freeRoomCtx = c;
  await loadAndRenderFreeRoomsSheet();
}

function renderFreeTeachersSheetContent(ctx, data, errMsg) {
  const c = ctx || {};
  const grp = Number(c.group) === 2 ? 2 : 1;
  const curTeacher = c.is_split && grp === 2 ? (c.teacher2 || '') : (c.teacher1 || '');
  const scope = c.date ? (c.scope || 'day') : 'master';
  const scopeBar = c.date ? `
    <div class="seg" style="margin-bottom:8px">
      <button type="button" class="${scope === 'day' ? 'on' : ''}" data-ft-scope="day">На день (${E(formatDdMm(c.date))})</button>
      <button type="button" class="${scope === 'master' ? 'on' : ''}" data-ft-scope="master">На весь год</button>
    </div>` : '';
  const groupBar = c.is_split ? `
    <div class="seg" style="margin-bottom:8px">
      <button type="button" class="${grp === 1 ? 'on' : ''}" data-ft-group="1">1 гр. (${E(c.teacher1 || '—')})</button>
      <button type="button" class="${grp === 2 ? 'on' : ''}" data-ft-group="2">2 гр. (${E(c.teacher2 || '—')})</button>
    </div>` : '';

  let body = '';
  if (errMsg) {
    body = `<div class="empty" style="margin:8px 0">${E(errMsg)}</div>`;
  } else if (!data) {
    body = `<div class="empty" style="margin:8px 0">Поиск свободных учителей…</div>`;
  } else {
    const renderTeacherList = (title, items) => {
      if (!Array.isArray(items) || !items.length) return '';
      const btns = items.map(t => `
        <button type="button" class="pick-item${t.is_current ? ' sel-green' : ''}" style="display:flex;justify-content:space-between;align-items:center;gap:8px;width:100%" data-apply-free-teacher="${E(t.name)}">
          <span><b>${E(t.name)}</b>${t.home_room ? ` · каб. ${E(t.home_room)}` : ''}</span>
          <span class="room-pill">${Number(t.day_load || 0)}/${Number(t.max_hours_per_day || 7)} ур.${t.is_current ? ' ✓' : ''}</span>
        </button>`).join('');
      return `
        <div class="section-hdr" style="padding:8px 2px 5px">${E(title)} (${items.length})</div>
        <div style="display:flex;flex-direction:column;gap:6px;margin-bottom:6px">${btns}</div>`;
    };
    const busy = Array.isArray(data.busy_or_unavailable) ? data.busy_or_unavailable : [];
    const busyHtml = busy.length ? `
      <details style="margin-top:8px">
        <summary style="cursor:pointer;font-size:12.5px;color:var(--subtitle);padding:4px 2px">Занятые / недоступные (${busy.length})</summary>
        <div style="display:flex;flex-direction:column;gap:4px;margin-top:6px">
          ${busy.map(t => `<div class="simple-row" style="padding:6px 8px"><span style="font-size:12.5px"><b>${E(t.name)}</b></span><span class="tch-subj">${E(t.reason || 'Занят')}</span></div>`).join('')}
        </div>
      </details>` : '';
    const listsHtml =
      renderTeacherList('Свободные предметники', data.subject_specialists) +
      renderTeacherList('Другие свободные учителя', data.other_free);
    body = (listsHtml || `<div class="empty" style="margin:8px 0">Нет свободных учителей на этот слот</div>`) + busyHtml;
  }

  const jumpBtn = curTeacher
    ? `<button type="button" class="btn sec" style="width:100%;justify-content:center;margin-top:10px" data-jump-teacher-sched="${E(curTeacher)}">Открыть расписание: ${E(curTeacher)}</button>`
    : '';

  return `
    <div class="sheet-hdr">
      <div>
        <div class="sheet-title">👤 Свободные учителя</div>
        <div class="tch-subj">${E(c.class_name || '')}${c.subject ? ` · ${E(c.subject)}` : ''}${c.slot ? ` · слот ${Number(c.slot)}` : ''}</div>
      </div>
      <button type="button" class="sheet-close" id="actionCloseBtn" aria-label="Закрыть">✕</button>
    </div>
    ${scopeBar}
    ${groupBar}
    <div style="max-height:54vh;overflow-y:auto">${body}</div>
    ${jumpBtn}`;
}

async function loadAndRenderFreeTeachersSheet() {
  const c = S.freeTeacherCtx;
  if (!c) return;
  openActionSheet(renderFreeTeachersSheetContent(c, null, ''));
  const grp = Number(c.group) === 2 ? 2 : 1;
  const curT = c.is_split && grp === 2 ? (c.teacher2 || '') : (c.teacher1 || '');
  const exclT = c.is_split ? (grp === 2 ? (c.teacher1 || '') : (c.teacher2 || '')) : '';
  const scope = c.date ? (c.scope || 'day') : 'master';
  const params = new URLSearchParams({
    slot: String(Number(c.slot || 1)),
    subject: String(c.subject || ''),
    current_teacher: String(curT || ''),
    exclude_teacher: String(exclT || ''),
    scope,
  });
  if (scope === 'day' && c.date) {
    params.set('date', String(c.date));
  } else {
    params.set('day', String(Number(c.day ?? S.selectedDay ?? 0)));
  }
  try {
    const res = await api(`/api/admin/free-teachers?${params.toString()}`);
    if (S.actionOpen && S.freeTeacherCtx) {
      openActionSheet(renderFreeTeachersSheetContent(S.freeTeacherCtx, res, ''));
    }
  } catch (e) {
    if (S.actionOpen && S.freeTeacherCtx) {
      openActionSheet(renderFreeTeachersSheetContent(S.freeTeacherCtx, null, e.message || 'Ошибка загрузки'));
    }
  }
}

async function openFreeTeachersSheet(ctx) {
  const c = Object.assign({}, ctx || {});
  c.scope = c.date ? (c.scope || 'day') : 'master';
  c.group = Number(c.group) === 2 ? 2 : 1;
  S.freeTeacherCtx = c;
  S.freeRoomCtx = null;
  S.quickLessonCtx = null;
  await loadAndRenderFreeTeachersSheet();
}

function renderLessonQuickSheet() {
  const c = S.quickLessonCtx;
  if (!c) return;
  const scope = c.date ? (c.scope || 'day') : 'master';
  const grp = Number(c.group) === 2 ? 2 : 1;
  const dayNames = (S.boot && S.boot.day_short) || ['Пн', 'Вт', 'Ср', 'Чт', 'Пт'];
  const scopeBar = c.date ? `
    <div class="seg" style="margin-bottom:8px">
      <button type="button" class="${scope === 'day' ? 'on' : ''}" data-lq-scope="day">На день (${E(formatDdMm(c.date))})</button>
      <button type="button" class="${scope === 'master' ? 'on' : ''}" data-lq-scope="master">На весь год</button>
    </div>` : '';
  const tabBar = `
    <div class="seg" style="margin-bottom:8px">
      <button type="button" class="${S.quickLessonTab === 'swap' ? 'on' : ''}" data-lq-tab="swap">🔄 Перенос</button>
      <button type="button" class="${S.quickLessonTab === 'teacher' ? 'on' : ''}" data-lq-tab="teacher">👤 Учитель</button>
      <button type="button" class="${S.quickLessonTab === 'room' ? 'on' : ''}" data-lq-tab="room">🚪 Кабинет</button>
    </div>`;
  const groupBar = (c.is_split && S.quickLessonTab !== 'swap') ? `
    <div class="seg" style="margin-bottom:8px">
      <button type="button" class="${grp === 1 ? 'on' : ''}" data-lq-group="1">1 гр.</button>
      <button type="button" class="${grp === 2 ? 'on' : ''}" data-lq-group="2">2 гр.</button>
    </div>` : '';

  let body = '';
  if (S.quickLessonTab === 'swap') {
    const swData = S.quickLessonSwapData;
    if (!swData) {
      body = `<div class="empty" style="margin:8px 0">Загрузка вариантов переноса…</div>`;
    } else if (swData.error) {
      body = `<div class="empty" style="margin:8px 0">${E(swData.error)}</div>`;
    } else {
      const valid = Array.isArray(swData.valid) ? swData.valid : [];
      const invalid = Array.isArray(swData.invalid) ? swData.invalid : [];
      const validHtml = valid.length ? valid.map(v => {
        const dLbl = dayNames[Number(v.day)] || `Д${Number(v.day) + 1}`;
        const loc = Number(v.slot) >= 8 ? `${Number(v.slot) - 7} ур.(2см)` : `${Number(v.slot)} ур.`;
        const rc = (v.room_changes && v.room_changes.length) ? ` · ${v.room_changes.join('; ')}` : '';
        return `
          <button type="button" class="pick-item sel-green" style="display:flex;justify-content:space-between;align-items:center;gap:8px;width:100%" data-lq-exec-swap="1" data-day="${Number(v.day)}" data-slot="${Number(v.slot)}">
            <span><b>${E(dLbl)} · ${E(loc)}</b>${E(rc)}</span>
            <span class="ok-tag">${v.kind === 'move' ? 'Перенести' : 'Поменять'}</span>
          </button>`;
      }).join('') : `<div class="empty" style="margin:6px 0">Нет доступных слотов без конфликтов</div>`;
      const invalidHtml = invalid.length ? `
        <details style="margin-top:8px">
          <summary style="cursor:pointer;font-size:12.5px;color:var(--subtitle);padding:4px 2px">Почему другие слоты недоступны (${invalid.length})</summary>
          <div style="display:flex;flex-direction:column;gap:4px;margin-top:6px">
            ${invalid.map(inv => {
              const dLbl = dayNames[Number(inv.day)] || `Д${Number(inv.day) + 1}`;
              const loc = Number(inv.slot) >= 8 ? `${Number(inv.slot) - 7} ур.(2см)` : `${Number(inv.slot)} ур.`;
              return `<div class="simple-row" style="padding:6px 8px;flex-direction:column;align-items:flex-start;gap:2px"><b style="font-size:12px">${E(dLbl)} · ${E(loc)}</b><span class="tch-subj">${E(inv.reason || 'Конфликт')}</span></div>`;
            }).join('')}
          </div>
        </details>` : '';
      body = `<div style="display:flex;flex-direction:column;gap:6px">${validHtml}</div>${invalidHtml}`;
    }
  } else if (S.quickLessonTab === 'teacher') {
    const td = S.quickLessonTeachersData;
    if (!td) {
      body = `<div class="empty" style="margin:8px 0">Загрузка свободных учителей…</div>`;
    } else if (td.error) {
      body = `<div class="empty" style="margin:8px 0">${E(td.error)}</div>`;
    } else {
      const renderT = (title, list) => (!list || !list.length) ? '' : `
        <div class="section-hdr" style="padding:6px 2px 4px">${E(title)} (${list.length})</div>
        <div style="display:flex;flex-direction:column;gap:5px">${list.map(t => `
          <button type="button" class="pick-item${t.is_current ? ' sel-green' : ''}" style="display:flex;justify-content:space-between;align-items:center;width:100%" data-lq-apply-teacher="${E(t.name)}">
            <span><b>${E(t.name)}</b></span>
            <span class="room-pill">${Number(t.day_load || 0)}/${Number(t.max_hours_per_day || 7)} ур.${t.is_current ? ' ✓' : ''}</span>
          </button>`).join('')}</div>`;
      const busy = Array.isArray(td.busy_or_unavailable) ? td.busy_or_unavailable : [];
      body = (renderT('Свободные предметники', td.subject_specialists) + renderT('Другие свободные', td.other_free)) || `<div class="empty" style="margin:6px 0">Нет свободных учителей</div>`;
      if (busy.length) {
        body += `<details style="margin-top:8px"><summary style="cursor:pointer;font-size:12.5px;color:var(--subtitle)">Занятые (${busy.length})</summary><div style="display:flex;flex-direction:column;gap:4px;margin-top:5px">${busy.map(t => `<div class="simple-row" style="padding:5px 8px"><span style="font-size:12px"><b>${E(t.name)}</b></span><span class="tch-subj">${E(t.reason || '')}</span></div>`).join('')}</div></details>`;
      }
    }
  } else {
    const rd = S.quickLessonRoomsData;
    if (!rd) {
      body = `<div class="empty" style="margin:8px 0">Загрузка свободных кабинетов…</div>`;
    } else if (rd.error) {
      body = `<div class="empty" style="margin:8px 0">${E(rd.error)}</div>`;
    } else {
      const renderR = (title, list) => (!list || !list.length) ? '' : `
        <div class="section-hdr" style="padding:6px 2px 4px">${E(title)} (${list.length})</div>
        <div style="display:flex;flex-direction:column;gap:5px">${list.map(r => `
          <button type="button" class="pick-item${r.is_current ? ' sel-green' : ''}" style="display:flex;justify-content:space-between;align-items:center;width:100%" data-lq-apply-room="${E(r.number)}">
            <span><b>каб. ${E(r.number)}</b> · ${Number(r.floor || 1)} эт.</span>
            <span class="room-pill">${E(r.room_type_label || r.room_type || '')}${r.is_current ? ' ✓' : ''}</span>
          </button>`).join('')}</div>`;
      body = (renderR('Профильные', rd.preferred) + renderR('Обычные', rd.regular) + renderR('Другие', rd.other_specialized)) || `<div class="empty" style="margin:6px 0">Нет свободных кабинетов</div>`;
    }
  }

  openActionSheet(`
    <div class="sheet-hdr">
      <div>
        <div class="sheet-title">⚡ Быстрая правка урока</div>
        <div class="tch-subj">${E(c.class_name || '')}${c.subject ? ` · ${E(c.subject)}` : ''}${c.slot ? ` · слот ${Number(c.slot)}` : ''}</div>
      </div>
      <button type="button" class="sheet-close" id="actionCloseBtn" aria-label="Закрыть">✕</button>
    </div>
    ${scopeBar}
    ${tabBar}
    ${groupBar}
    <div style="max-height:54vh;overflow-y:auto">${body}</div>
  `);
}

async function loadQuickLessonData() {
  const c = S.quickLessonCtx;
  if (!c) return;
  const scope = c.date ? (c.scope || 'day') : 'master';
  const grp = Number(c.group) === 2 ? 2 : 1;
  renderLessonQuickSheet();
  try {
    if (S.quickLessonTab === 'swap') {
      const p = new URLSearchParams({
        class_name: String(c.class_name || ''),
        day: String(Number(c.day ?? S.selectedDay ?? 0)),
        slot: String(Number(c.slot || 1)),
        scope,
      });
      if (scope === 'day' && c.date) p.set('date', String(c.date));
      S.quickLessonSwapData = await api(`/api/admin/schedule/swap-targets?${p.toString()}`);
    } else if (S.quickLessonTab === 'teacher') {
      const curT = c.is_split && grp === 2 ? (c.teacher2 || '') : (c.teacher1 || '');
      const exclT = c.is_split ? (grp === 2 ? (c.teacher1 || '') : (c.teacher2 || '')) : '';
      const p = new URLSearchParams({
        slot: String(Number(c.slot || 1)),
        subject: String(c.subject || ''),
        current_teacher: String(curT),
        exclude_teacher: String(exclT),
        scope,
      });
      if (scope === 'day' && c.date) p.set('date', String(c.date));
      else p.set('day', String(Number(c.day ?? S.selectedDay ?? 0)));
      S.quickLessonTeachersData = await api(`/api/admin/free-teachers?${p.toString()}`);
    } else {
      const curR = c.is_split && grp === 2 ? (c.room2 || '') : (c.room1 || '');
      const exclR = c.is_split ? (grp === 2 ? (c.room1 || '') : (c.room2 || '')) : '';
      const p = new URLSearchParams({
        slot: String(Number(c.slot || 1)),
        subject: String(c.subject || ''),
        current_room: String(curR),
        exclude_room: String(exclR),
      });
      if (scope === 'day' && c.date) p.set('date', String(c.date));
      else p.set('day', String(Number(c.day ?? S.selectedDay ?? 0)));
      S.quickLessonRoomsData = await api(`/api/admin/free-rooms?${p.toString()}`);
    }
  } catch (e) {
    const errObj = { error: e.message || 'Ошибка загрузки' };
    if (S.quickLessonTab === 'swap') S.quickLessonSwapData = errObj;
    else if (S.quickLessonTab === 'teacher') S.quickLessonTeachersData = errObj;
    else S.quickLessonRoomsData = errObj;
  }
  if (S.actionOpen && S.quickLessonCtx) renderLessonQuickSheet();
}

async function openLessonQuickSheet(ctx) {
  const c = Object.assign({}, ctx || {});
  c.scope = c.date ? (c.scope || 'day') : 'master';
  c.group = Number(c.group) === 2 ? 2 : 1;
  S.quickLessonCtx = c;
  S.quickLessonTab = 'swap';
  S.quickLessonSwapData = null;
  S.quickLessonTeachersData = null;
  S.quickLessonRoomsData = null;
  S.freeRoomCtx = null;
  S.freeTeacherCtx = null;
  await loadQuickLessonData();
}

function generateBellSlotsLocal(lessonMin, breakMin, startHhmm, shift2StartHhmm, includeSlot0) {
  const parseMin = (hhmm, fallback) => {
    const m = String(hhmm || '').match(/^(\d{1,2}):(\d{2})$/);
    return m ? (parseInt(m[1], 10) * 60 + parseInt(m[2], 10)) : fallback;
  };
  const fmtMin = mins => {
    const h = Math.floor(mins / 60) % 24;
    const mm = mins % 60;
    return `${String(h).padStart(2, '0')}:${String(mm).padStart(2, '0')}`;
  };
  const lMin = Math.max(10, Math.min(90, Number(lessonMin) || 40));
  const bMin = Math.max(0, Math.min(60, Number(breakMin) ?? 10));
  let cur1 = parseMin(startHhmm, 8 * 60);
  const s2Start = parseMin(shift2StartHhmm, 13 * 60 + 10);
  const byG = {};
  if (includeSlot0) {
    byG[0] = { global_slot: 0, start: fmtMin(cur1), end: fmtMin(cur1 + lMin), shift1_lesson: 0, shift2_lesson: null, note: 'Разговоры о важном' };
    cur1 += lMin + bMin;
  }
  let slot6End = cur1;
  for (let i = 1; i <= 8; i += 1) {
    const end1 = cur1 + lMin;
    if (i === 6) slot6End = end1;
    byG[i] = { global_slot: i, start: fmtMin(cur1), end: fmtMin(end1), shift1_lesson: i, shift2_lesson: null, note: '' };
    cur1 = end1 + bMin;
  }
  let cur2 = Math.max(s2Start, slot6End + bMin);
  for (let j = 0; j <= 6; j += 1) {
    const gs = 7 + j;
    const s2 = fmtMin(cur2);
    const e2 = fmtMin(cur2 + lMin);
    const ex = byG[gs];
    byG[gs] = {
      global_slot: gs,
      start: s2,
      end: e2,
      shift1_lesson: ex ? ex.shift1_lesson : null,
      shift2_lesson: j,
      note: ex ? ex.note : '',
    };
    cur2 += lMin + bMin;
  }
  return byG;
}

function openBellPresetModal(presetOrNull, isClone) {
  const src = presetOrNull || null;
  const cloneMode = Boolean(isClone && src);
  S.bellEditPresetId = (!src || cloneMode || src.is_builtin) ? '' : String(src.id || '');
  const initName = src ? (cloneMode ? `${src.name} (копия)` : (src.name || '')) : '';
  const initDesc = src ? (src.description || '') : '';
  const slotsMap = {};
  if (src && Array.isArray(src.slots)) {
    src.slots.forEach(s => {
      slotsMap[Number(s.global_slot)] = s;
    });
  } else {
    Object.assign(slotsMap, generateBellSlotsLocal(40, 10, '08:00', '13:10', false));
  }
  const hasSlot0 = Boolean(slotsMap[0] && slotsMap[0].start && slotsMap[0].end);

  const slotLabel = gs => {
    if (gs === 0) return '0 ур. (1 см)';
    if (gs >= 1 && gs <= 6) return `${gs} ур. (1 см)`;
    if (gs === 7) return '7 ур. / 0 (2 см)';
    if (gs === 8) return '8 ур. / 1 (2 см)';
    return `${gs - 7} ур. (2 см)`;
  };

  const rowsHtml = Array.from({ length: 14 }, (_, gs) => {
    const sl = slotsMap[gs] || {};
    const s1 = sl.shift1_lesson !== null && sl.shift1_lesson !== undefined ? sl.shift1_lesson : (gs >= 1 && gs <= 8 ? gs : (gs === 0 ? 0 : ''));
    const s2 = sl.shift2_lesson !== null && sl.shift2_lesson !== undefined ? sl.shift2_lesson : (gs >= 7 ? gs - 7 : '');
    const note = sl.note || (gs === 0 ? 'Разговоры о важном' : '');
    return `
      <div style="display:grid;grid-template-columns:108px 1fr 1fr;gap:6px;align-items:center;padding:4px 0;border-bottom:0.5px solid var(--sep)">
        <span style="font-size:12px;font-weight:600;color:var(--subtitle)">${slotLabel(gs)}</span>
        <input class="hig-input" style="height:32px;font-size:13px" type="text" placeholder="08:00" value="${E(sl.start || '')}" data-bp-slot-start="${gs}" data-bp-s1="${E(s1)}" data-bp-s2="${E(s2)}" data-bp-note="${E(note)}" />
        <input class="hig-input" style="height:32px;font-size:13px" type="text" placeholder="08:40" value="${E(sl.end || '')}" data-bp-slot-end="${gs}" />
      </div>`;
  }).join('');

  const title = !src ? '🔔 Новый шаблон звонков' : (cloneMode ? '🔔 Копия шаблона звонков' : '🔔 Редактирование звонков');
  openActionSheet(`
    <div class="sheet-hdr">
      <span class="sheet-title">${title}</span>
      <button type="button" class="sheet-close" id="actionCloseBtn" aria-label="Закрыть">✕</button>
    </div>
    <div class="form-grid">
      <div class="full">
        <label class="field-lbl">Название</label>
        <input id="bpName" class="hig-input" value="${E(initName)}" placeholder="Например: Сокращённые 35 мин" />
      </div>
      <div class="full">
        <label class="field-lbl">Описание (необязательно)</label>
        <input id="bpDesc" class="hig-input" value="${E(initDesc)}" placeholder="Короткая заметка" />
      </div>
    </div>
    <div class="card" style="padding:10px 12px;margin-bottom:10px">
      <div style="font-weight:700;font-size:12.5px;margin-bottom:6px">⚡ Быстрое автозаполнение</div>
      <div class="form-grid" style="margin-bottom:6px">
        <div><label class="field-lbl">Урок (мин)</label><input id="bpLessonMin" class="hig-input" type="number" min="10" max="90" value="40" /></div>
        <div><label class="field-lbl">Перемена (мин)</label><input id="bpBreakMin" class="hig-input" type="number" min="0" max="60" value="10" /></div>
        <div><label class="field-lbl">Старт 1 смены</label><input id="bpStart" class="hig-input" type="text" value="08:00" /></div>
        <div><label class="field-lbl">Старт 2 смены</label><input id="bpShift2Start" class="hig-input" type="text" value="13:10" /></div>
      </div>
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
        <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer">
          <input id="bpSlot0" type="checkbox"${hasSlot0 ? ' checked' : ''} style="width:16px;height:16px;accent-color:var(--accent)" />
          <span>Включить 0-й урок (ВД)</span>
        </label>
        <button type="button" class="btn sec" data-action="bpGenerateSlots">Заполнить слоты</button>
      </div>
    </div>
    <div style="max-height:36vh;overflow-y:auto;margin-bottom:10px">${rowsHtml}</div>
    <div style="display:flex;gap:8px">
      <button type="button" class="btn" style="flex:1;justify-content:center" data-action="saveBellPreset">Сохранить</button>
      <button type="button" class="btn sec" data-action="closeActionSheet">Отмена</button>
    </div>
  `);
}

function openBellDateAssignModal(presetId) {
  const presets = (S.bellsData && Array.isArray(S.bellsData.presets)) ? S.bellsData.presets : [];
  const p = presets.find(x => x.id === presetId);
  const pName = p ? p.name : presetId;
  openActionSheet(`
    <div class="sheet-hdr">
      <span class="sheet-title">📅 Назначить звонки на дату</span>
      <button type="button" class="sheet-close" id="actionCloseBtn" aria-label="Закрыть">✕</button>
    </div>
    <div class="tch-subj" style="margin-bottom:10px">Шаблон: <b style="color:var(--text)">${E(pName)}</b></div>
    <div style="margin-bottom:12px">
      <label class="field-lbl">Дата</label>
      <input id="bpAssignDate" type="date" class="hig-input" value="${E(S.selectedDate || '')}" />
    </div>
    <div style="display:flex;gap:8px;flex-wrap:wrap">
      <button type="button" class="btn" style="flex:1;justify-content:center" data-action="saveBellDateAssign" data-preset-id="${E(presetId)}">Назначить на дату</button>
      <button type="button" class="btn sec" data-action="clearBellDateAssign">Сбросить</button>
    </div>
  `);
}

async function loadKtpData(cls, subj) {
  const c = String(cls || '').trim();
  const s = String(subj || '').trim();
  const params = new URLSearchParams();
  if (c && s) {
    params.set('class_name', c);
    params.set('subject', s);
    params.set('start_date', S.ktpStart || '2026-09-01');
    params.set('end_date', S.ktpEnd || '2027-05-26');
  }
  const qs = params.toString();
  const res = await api('/api/admin/ktp' + (qs ? `?${qs}` : ''));
  S.ktpLoaded = true;
  S.ktpSummary = Array.isArray(res.summary) ? res.summary : [];
  if (c && s) {
    S.ktpData = res;
    if (Array.isArray(res.topics) && res.topics.length) {
      S.ktpText = res.topics
        .map(t => `${t.order_idx}. ${t.topic} | ${t.hours}${t.homework ? ` | ${t.homework}` : ''}`)
        .join('\n');
    } else {
      S.ktpText = '';
    }
  } else {
    S.ktpData = null;
  }
  return res;
}

async function selectSubDate(dateStr) {
  const dt = String(dateStr || '').trim();
  if (!dt) return;
  S.selectedDate = dt;
  resetDayBuilderState();
  S.swapSlots = [];
  S.currentDayQuery = '';
  await loadSubs();
  render();
}

async function openPlannedAbsences() {
  S.tab = 'admin';
  S.yearTab = 'teachers';
  S.yearEditObj = null;
  S.showTeacherPicker = false;
  S.absentDropdownOpen = false;
  document.querySelectorAll('#nav button').forEach(b => b.classList.toggle('on', b.dataset.tab === 'admin'));
  await loadBootstrap();
  await loadYear();
  render();
  setTimeout(() => {
    const el = document.getElementById('plannedAbsencesCard');
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, 60);
}

async function downloadGoogleFormScript() {
  const headers = { 'X-Pinggy-No-Screen': '1' };
  if (tg && tg.initData) headers['X-Telegram-Init-Data'] = tg.initData;
  const res = await fetch('/api/admin/teachers/google-form-script', { headers });
  if (!res.ok) {
    const errData = await res.json().catch(() => ({}));
    throw new Error(errData.error || `HTTP ${res.status}`);
  }
  const text = await res.text();
  let downloaded = false;
  try {
    const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
    const blobUrl = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = blobUrl;
    a.download = 'google_form_teacher_rules.gs';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(blobUrl), 2000);
    downloaded = true;
  } catch (_) {}
  let copied = false;
  if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
    try {
      await navigator.clipboard.writeText(text);
      copied = true;
    } catch (_) {}
  }
  if (downloaded && copied) toast('📜 Скрипт скачан и скопирован в буфер');
  else if (downloaded) toast('📜 Скрипт google_form_teacher_rules.gs скачан');
  else if (copied) toast('📋 Скрипт скопирован в буфер обмена');
  else throw new Error('Не удалось скачать или скопировать скрипт');
}

async function importTeacherRulesCsv() {
  const inp = document.getElementById('rulesCsvFile');
  if (!inp || !inp.files || !inp.files[0]) {
    toast('Выберите CSV-файл с ответами формы');
    return;
  }
  const fd = new FormData();
  fd.append('file', inp.files[0]);
  const headers = { 'X-Pinggy-No-Screen': '1' };
  if (tg && tg.initData) headers['X-Telegram-Init-Data'] = tg.initData;
  const res = await fetch('/api/admin/teachers/import-rules-csv', {
    method: 'POST',
    headers,
    body: fd,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  S.rulesImportResult = data;
  await loadYear();
  await loadBootstrap();
  toast(`✅ Обновлено учителей: ${Number(data.updated_count || 0)}`);
  render();
}

function getCurrentScreenContext() {
  const dayNames = (S.boot && S.boot.day_short) || ['Пн', 'Вт', 'Ср', 'Чт', 'Пт'];
  if (S.tab === 'sched') {
    if (S.mode === 'school') {
      const gTxt = S.schoolGrade ? `${S.schoolGrade} кл.` : 'все параллели';
      const dTxt = S.schoolDay === -1 ? 'Неделя' : (dayNames[S.schoolDay] || '');
      return `Расписание → Вся школа (${S.schoolShift} см., ${gTxt}, ${dTxt})`;
    }
    if (S.mode === 'class') return `Расписание → Класс ${S.selectedClass} (${dayNames[S.selectedDay] || ''})`;
    if (S.mode === 'teacher') return `Расписание → Учитель ${S.selectedTeacher} (${dayNames[S.selectedDay] || ''})`;
    return `Расписание → Кабинет ${S.selectedRoom} (${dayNames[S.selectedDay] || ''})`;
  }
  if (S.tab === 'bells') return `Звонки → ${S.bellsTab}`;
  if (S.tab === 'subs') {
    const dayTabLabels = { subs: 'Сборка', current: 'Текущий день', list: 'Правки', swap: 'Обмен' };
    return `На день → ${S.selectedDate} → ${dayTabLabels[S.daySubTab] || S.daySubTab}`;
  }
  const yearTabLabels = {
    wizard: 'Старт года',
    classes: 'Классы',
    rooms: 'Кабинеты',
    teachers: 'Учителя',
    curriculum: 'Учебный план',
    excel: 'Excel',
    solve: 'Сборка',
  };
  return `Учебный год → ${yearTabLabels[S.yearTab] || S.yearTab}`;
}

async function loadFeedbackItems() {
  try {
    const res = await api('/api/feedback');
    S.feedbackItems = res.items || [];
  } catch (_) {
    S.feedbackItems = [];
  }
}

function closeFeedbackSheet() {
  S.feedbackOpen = false;
  S.fbSubmitting = false;
  const ov = document.getElementById('feedbackOverlay');
  if (ov) ov.style.display = 'none';
  syncBackButton();
}

async function openFeedbackSheet() {
  haptic();
  S.fbSubmitting = false;
  S.fbDraftTitle = '';
  S.fbDraftDetails = '';
  S.feedbackCtx = getCurrentScreenContext();
  S.feedbackOpen = true;
  const ov = document.getElementById('feedbackOverlay');
  if (ov) ov.style.display = 'flex';
  renderFeedbackSheet();
  syncBackButton();
  await loadFeedbackItems();
  if (S.feedbackOpen) {
    if (S.feedbackTab === 'list') {
      renderFeedbackSheet();
    } else {
      const tabBtn = document.querySelector('#feedbackSheet [data-fb-tab="list"]');
      if (tabBtn) tabBtn.textContent = `Заметки (${S.feedbackItems.length})`;
    }
  }
}

function renderFeedbackSheet() {
  const sh = document.getElementById('feedbackSheet');
  if (!sh) return;
  const isAdmin = Boolean(S.boot && S.boot.user && S.boot.user.is_admin);
  const cats = [
    ['feature', '✨ Фича'],
    ['ui', '🎨 UI'],
    ['bug', '🐛 Баг'],
    ['question', '💬 Вопрос'],
  ];
  const prios = [
    ['low', 'Потом'],
    ['normal', 'Важно'],
    ['high', 'Срочно'],
  ];
  const stLabels = { new: 'Новая', planned: 'В плане', done: 'Готово', rejected: 'Закрыто' };
  let body = '';
  if (S.feedbackTab === 'new') {
    const photoPreviewHtml = S.fbPhotoFile ? `
      <div style="display:flex;align-items:center;gap:8px;width:100%">
        ${S.fbPhotoPreviewUrl ? `<img class="fb-photo-thumb" src="${E(S.fbPhotoPreviewUrl)}" alt="Превью фото" />` : ''}
        <span class="tch-subj" style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${E(S.fbPhotoFile.name || 'Фото прикреплено')}</span>
        <button type="button" class="btn-mini" data-action="removeFbPhoto">✕ Убрать</button>
      </div>` : '';
    body = `
      <form id="feedbackForm">
        <div class="field-lbl">Тип заметки</div>
        <div class="tag-pills">${cats.map(([k, lbl]) => `<button type="button" class="tag-pill${S.feedbackCat === k ? ' on' : ''}" data-fb-cat="${k}">${lbl}</button>`).join('')}</div>
        <div class="field-lbl">Приоритет</div>
        <div class="tag-pills">${prios.map(([k, lbl]) => `<button type="button" class="tag-pill${S.feedbackPrio === k ? ' on' : ''}" data-fb-prio="${k}">${lbl}</button>`).join('')}</div>
        <div style="margin-bottom:8px">
          <label class="field-lbl">Где именно / экран (подставляется автоматически)</label>
          <input id="fbCtxInput" class="hig-input" value="${E(S.feedbackCtx)}" placeholder="Экран или раздел" />
        </div>
        <div style="margin-bottom:8px">
          <label class="field-lbl">Что добавить или поправить</label>
          <input id="fbTitleInput" class="hig-input" value="${E(S.fbDraftTitle || '')}" placeholder="Коротко: например, фильтр по этажам" required />
        </div>
        <div style="margin-bottom:8px">
          <label class="field-lbl">Подробности (необязательно)</label>
          <textarea id="fbDetailsInput" class="hig-textarea" placeholder="Как это должно работать и зачем нужно">${E(S.fbDraftDetails || '')}</textarea>
        </div>
        <div class="fb-photo-box">
          <div style="flex:1 1 180px">
            <label class="field-lbl" style="margin-bottom:3px">📷 Скриншот / фото (до 5 МБ, опционально)</label>
            <input id="fbPhotoInput" type="file" accept="image/*" style="width:100%;font-size:12.5px" />
          </div>
          ${photoPreviewHtml}
        </div>
        <button class="btn" style="width:100%;justify-content:center" type="submit"${S.fbSubmitting ? ' disabled' : ''}>${S.fbSubmitting ? 'Сохраняем...' : 'Сохранить заметку'}</button>
      </form>`;
  } else {
    const sendBtn = isAdmin ? `<div style="margin-bottom:10px"><button class="btn sec" style="width:100%;justify-content:center" data-action="sendFeedbackMd">📥 Отчёт в чат (.md)</button></div>` : '';
    const rows = S.feedbackItems.length ? S.feedbackItems.map(it => {
      const stAdm = isAdmin ? `
        <div style="display:flex;gap:4px;flex-wrap:wrap;margin-top:6px">
          ${['new', 'planned', 'done'].map(st => `<button class="jump-btn" style="${it.status === st ? 'background:var(--btn);color:var(--btntxt);border-color:var(--btn)' : ''}" data-fb-status="${st}" data-fb-id="${it.id}">${stLabels[st]}</button>`).join('')}
        </div>` : '';
      const photoBtn = (it.has_photo || it.photo_url)
        ? `<button type="button" class="btn-mini" data-view-fb-photo="${it.id}">🖼 Фото</button>`
        : '';
      return `
        <div class="simple-row" style="flex-direction:column;align-items:stretch;gap:3px">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
            <span style="font-weight:700;font-size:13.5px">#${it.id} · ${E(it.title)}</span>
            <span style="display:inline-flex;align-items:center;gap:5px">${photoBtn}<span class="room-pill">${E(stLabels[it.status] || it.status)}</span></span>
          </div>
          <div class="tch-subj">${E(it.screen_context || '')} · ${E(it.created_at || '')}</div>
          ${it.details ? `<div style="font-size:12.5px;margin-top:2px">${E(it.details)}</div>` : ''}
          ${stAdm}
        </div>`;
    }).join('') : `<div class="empty" style="margin-bottom:0">Пока нет заметок</div>`;
    body = sendBtn + `<div class="card" style="margin-bottom:0;max-height:52vh;overflow-y:auto">${rows}</div>`;
  }

  sh.innerHTML = `
    <div class="sheet-hdr">
      <span class="sheet-title">💡 Идеи и заметки</span>
      <button type="button" class="sheet-close" id="feedbackCloseBtn" aria-label="Закрыть">✕</button>
    </div>
    <div class="seg">
      <button type="button" class="${S.feedbackTab === 'new' ? 'on' : ''}" data-fb-tab="new">Оставить идею</button>
      <button type="button" class="${S.feedbackTab === 'list' ? 'on' : ''}" data-fb-tab="list">Заметки (${S.feedbackItems.length})</button>
    </div>
    ${body}`;
}

function render() {
  const titleEl = document.getElementById('pageTitle');
  if (titleEl) titleEl.textContent = TAB_TITLES[S.tab] || 'Расписание';
  const app = document.getElementById('app');
  const topbarEl = document.querySelector('.topbar');
  const isWide = S.tab === 'sched' && S.mode === 'school';
  app.classList.toggle('wide', isWide);
  if (topbarEl) topbarEl.classList.toggle('wide', isWide);
  if (!S.boot) { app.innerHTML = `<div class="empty">Загрузка…</div>`; syncBackButton(); return; }
  if (S.tab === 'sched') app.innerHTML = renderSched();
  else if (S.tab === 'bells') app.innerHTML = renderBells();
  else if (S.tab === 'subs') app.innerHTML = renderSubs();
  else app.innerHTML = renderAdmin();
  syncBackButton();
}

