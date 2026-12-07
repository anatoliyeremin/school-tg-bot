const appEl = document.getElementById('app');

function _clearSwapState() {
  if (typeof clearSwapSelection === 'function') {
    clearSwapSelection();
  } else {
    S.swapSource = null;
    S.swapTargets = null;
  }
}

function _extractFreeRoomCtx(btn) {
  const ds = btn.dataset;
  const cls = ds.frCls || ds.frClass || ds.className || ds.cls || ds.cCls || (S.mode === 'class' ? S.selectedClass : '');
  const dayRaw = ds.frDay ?? ds.day ?? ds.cDay;
  const dayParsed = (dayRaw !== undefined && dayRaw !== '') ? parseInt(dayRaw, 10) : NaN;
  const day = Number.isFinite(dayParsed) ? dayParsed : Number(S.selectedDay ?? 0);
  const slotRaw = ds.frSlot ?? ds.slot ?? ds.gslot ?? ds.cSlot;
  const slotParsed = (slotRaw !== undefined && slotRaw !== '') ? parseInt(slotRaw, 10) : NaN;
  const slot = Number.isFinite(slotParsed) ? slotParsed : 0;
  const room = ds.frRoom || ds.room || '';
  const room2 = ds.frRoom2 || ds.room2 || '';
  const isSplit = ds.frSplit === '1' || ds.frSplit === 'true' || ds.isSplit === '1' || ds.isSplit === 'true' || Boolean(room2);
  const dateRaw = ds.frDate ?? ds.date;
  const date = dateRaw !== undefined ? String(dateRaw) : (S.selectedDate || '');
  const group = parseInt(ds.frGroup || ds.group || '1', 10) || 1;
  const scope = ds.frScope || ds.scope || (date ? 'day' : 'master');
  return {
    day,
    slot,
    class_name: cls,
    subject: ds.frSubj || ds.frSubject || ds.subject || '',
    room,
    room2,
    is_split: isSplit,
    date,
    group,
    scope,
  };
}

function _extractSwapCellCtx(btn) {
  const ds = btn.dataset;
  const cls = ds.swCls || ds.swapClass || ds.className || ds.cls || ds.cCls || (S.mode === 'class' ? S.selectedClass : (S.swapClass || ''));
  const dayRaw = ds.swDay ?? ds.swapDay ?? ds.day ?? ds.cDay;
  const dayParsed = (dayRaw !== undefined && dayRaw !== '') ? parseInt(dayRaw, 10) : NaN;
  const day = Number.isFinite(dayParsed) ? dayParsed : Number(S.selectedDay ?? 0);
  const slotRaw = ds.swSlot ?? ds.swapSlot ?? ds.slot ?? ds.gslot ?? ds.cSlot;
  const slotParsed = (slotRaw !== undefined && slotRaw !== '') ? parseInt(slotRaw, 10) : NaN;
  const slot = Number.isFinite(slotParsed) ? slotParsed : 0;
  const subject = ds.swSubj || ds.swapSubj || ds.swapSubject || ds.subject || '';
  const dateRaw = ds.swDate ?? ds.swapDate ?? ds.date;
  const date = dateRaw !== undefined ? String(dateRaw) : (S.tab === 'subs' ? (S.selectedDate || '') : '');
  const scope = ds.swScope || ds.swapScope || ds.scope || (date ? 'day' : (S.tab === 'subs' ? 'day' : 'master'));
  return { class_name: cls, day, slot, subject, scope, date };
}

function _extractFreeTeacherCtx(btn) {
  const ds = btn.dataset;
  const cls = ds.ftCls || (S.mode === 'class' ? S.selectedClass : '');
  const dayRaw = ds.ftDay ?? ds.day;
  const dayParsed = (dayRaw !== undefined && dayRaw !== '') ? parseInt(dayRaw, 10) : NaN;
  const day = Number.isFinite(dayParsed) ? dayParsed : Number(S.selectedDay ?? 0);
  const slotRaw = ds.ftSlot ?? ds.slot ?? ds.gslot;
  const slotParsed = (slotRaw !== undefined && slotRaw !== '') ? parseInt(slotRaw, 10) : NaN;
  const slot = Number.isFinite(slotParsed) ? slotParsed : 0;
  const dateRaw = ds.ftDate ?? ds.date;
  const date = dateRaw !== undefined ? String(dateRaw) : '';
  const group = parseInt(ds.ftGroup || ds.group || '1', 10) || 1;
  const scope = ds.ftScope || (date ? 'day' : 'master');
  return {
    day,
    slot,
    class_name: cls,
    subject: ds.ftSubj || '',
    teacher1: ds.ftT1 || '',
    teacher2: ds.ftT2 || '',
    is_split: ds.ftSplit === '1' || ds.ftSplit === 'true',
    date,
    group,
    scope,
  };
}

function _extractLessonQuickCtx(btn) {
  const ds = btn.dataset;
  const cls = ds.lqCls || (S.mode === 'class' ? S.selectedClass : '');
  const dayRaw = ds.lqDay ?? ds.day;
  const dayParsed = (dayRaw !== undefined && dayRaw !== '') ? parseInt(dayRaw, 10) : NaN;
  const day = Number.isFinite(dayParsed) ? dayParsed : Number(S.selectedDay ?? 0);
  const slotRaw = ds.lqSlot ?? ds.slot ?? ds.gslot;
  const slotParsed = (slotRaw !== undefined && slotRaw !== '') ? parseInt(slotRaw, 10) : NaN;
  const slot = Number.isFinite(slotParsed) ? slotParsed : 0;
  const dateRaw = ds.lqDate ?? ds.date;
  const date = dateRaw !== undefined ? String(dateRaw) : '';
  const group = parseInt(ds.lqGroup || ds.group || '1', 10) || 1;
  const scope = ds.lqScope || (date ? 'day' : 'master');
  return {
    day,
    slot,
    class_name: cls,
    subject: ds.lqSubj || '',
    teacher1: ds.lqT1 || '',
    teacher2: ds.lqT2 || '',
    room1: ds.lqR1 || '',
    room2: ds.lqR2 || '',
    is_split: ds.lqSplit === '1' || ds.lqSplit === 'true',
    date,
    group,
    scope,
  };
}

function _stepSchoolIso(isoStr, delta) {
  const parts = String(isoStr || '').trim().split('-').map(Number);
  if (parts.length !== 3 || !parts[0] || !parts[1] || !parts[2]) return isoStr;
  const d = new Date(parts[0], parts[1] - 1, parts[2]);
  const dir = delta < 0 ? -1 : 1;
  const knownDates = new Set((S.boot && Array.isArray(S.boot.dates)) ? S.boot.dates : []);
  for (let i = 0; i < 14; i += 1) {
    d.setDate(d.getDate() + dir);
    const cand = _formatLocalIso(d);
    const wd = (d.getDay() + 6) % 7;
    if (wd <= 4 || knownDates.has(cand)) return cand;
  }
  return _formatLocalIso(d);
}

function _isSwapTargetValid(btn, ctx) {
  if (!S.swapSource || !ctx) return false;
  if (btn && btn.classList.contains('swap-valid')) return true;
  if (ctx.class_name !== S.swapSource.class_name) return false;
  const valid = (S.swapTargets && Array.isArray(S.swapTargets.valid)) ? S.swapTargets.valid : [];
  return valid.some(v => Number(v.day) === Number(ctx.day) && Number(v.slot) === Number(ctx.slot));
}

function _applySwapClassesInDom() {
  const src = S.swapSource;
  const valid = (S.swapTargets && Array.isArray(S.swapTargets.valid)) ? S.swapTargets.valid : [];
  const validSet = new Set(valid.map(v => `${Number(v.day)}:${Number(v.slot)}`));
  appEl.querySelectorAll('[data-swap-cell]').forEach(el => {
    const c = _extractSwapCellCtx(el);
    const isSrc = Boolean(src && c.class_name === src.class_name && Number(c.day) === Number(src.day) && Number(c.slot) === Number(src.slot));
    const isSameClass = Boolean(src && c.class_name === src.class_name);
    const isValid = Boolean(src && isSameClass && !isSrc && validSet.has(`${Number(c.day)}:${Number(c.slot)}`));
    const isInvalid = Boolean(src && isSameClass && !isSrc && !isValid);
    el.classList.toggle('swap-src', isSrc);
    el.classList.toggle('swap-valid', isValid);
    el.classList.toggle('swap-invalid', isInvalid);
  });
}

async function _fetchSwapTargets(ctx) {
  const scope = ctx.scope === 'day' ? 'day' : 'master';
  const params = new URLSearchParams({
    class_name: ctx.class_name,
    day: String(Number(ctx.day)),
    slot: String(Number(ctx.slot)),
    scope,
  });
  if (scope === 'day' && ctx.date) params.set('date', ctx.date);
  S.swapTargets = await api(`/api/admin/schedule/swap-targets?${params.toString()}`);
}

async function _executeSwap(src, dst) {
  const scope = src.scope === 'day' ? 'day' : 'master';
  if (scope === 'day') {
    const res = await api('/api/admin/day/swap', {
      method: 'POST',
      body: JSON.stringify({
        date_str: src.date || S.selectedDate,
        class_name: src.class_name,
        slot_a: Number(src.slot),
        slot_b: Number(dst.slot),
      }),
    });
    S.lastDayBuild = null;
    toast((res.messages && res.messages[0]) || '✅ Уроки на день переставлены');
  } else {
    await api('/api/admin/master/swap', {
      method: 'POST',
      body: JSON.stringify({
        class_name: src.class_name,
        day_a: Number(src.day),
        slot_a: Number(src.slot),
        day_b: Number(dst.day),
        slot_b: Number(dst.slot),
      }),
    });
    toast('✅ Уроки переставлены в годовой сетке');
  }
  _clearSwapState();
  await loadCurrentSchedule();
  if (S.tab === 'subs' || S.dayData) await loadSubs().catch(() => null);
  render();
}

function _formatLocalIso(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

function _quickCalIso(kind) {
  const now = new Date();
  if (kind === 'tomorrow') {
    now.setDate(now.getDate() + 1);
    return _formatLocalIso(now);
  }
  if (kind === 'next_mon') {
    const wd = (now.getDay() + 6) % 7;
    const delta = 7 - wd;
    now.setDate(now.getDate() + delta);
    return _formatLocalIso(now);
  }
  return _formatLocalIso(now);
}

appEl.addEventListener('change', async ev => {
  const t = ev.target;
  if (t.id === 'classSelect') {
    haptic();
    S.selectedClass = t.value;
    storeSet('st_class', S.selectedClass);
    await loadCurrentSchedule();
    const bodyEl = document.getElementById('schedBody');
    if (bodyEl) bodyEl.innerHTML = buildSchedBodyHtml();
  } else if (t.id === 'teacherSelect') {
    haptic();
    S.selectedTeacher = t.value;
    storeSet('st_teacher', S.selectedTeacher);
    await loadCurrentSchedule();
    const bodyEl = document.getElementById('schedBody');
    if (bodyEl) bodyEl.innerHTML = buildSchedBodyHtml();
  } else if (t.id === 'roomSelect') {
    haptic();
    S.selectedRoom = t.value;
    storeSet('st_room', S.selectedRoom);
    await loadCurrentSchedule();
    const bodyEl = document.getElementById('schedBody');
    if (bodyEl) bodyEl.innerHTML = buildSchedBodyHtml();
  } else if (t.id === 'schoolGradeSelect') {
    haptic();
    S.schoolGrade = parseInt(t.value, 10) || 0;
    await loadCurrentSchedule();
    const bodyEl = document.getElementById('schedBody');
    if (bodyEl) bodyEl.innerHTML = buildSchedBodyHtml();
  } else if (t.id === 'subDateSelect' || t.id === 'dayDatePicker') {
    haptic();
    await selectSubDate(t.value);
  } else if (t.id === 'yearDraftClassSelect') {
    haptic();
    S.yearDraftClass = t.value;
    render();
  } else if (t.id === 'swapClassSelect') {
    haptic();
    S.swapClass = t.value;
    S.swapSlots = [];
    render();
  } else if (t.id === 'calMonthSelect') {
    haptic();
    S.calMonth = parseInt(t.value, 10) || (S.calMonth || 12);
    render();
  } else if (t.id === 'calYearSelect') {
    haptic();
    S.calYear = parseInt(t.value, 10) || (S.calYear || new Date().getFullYear());
    render();
  } else if (t.id === 'dayBellPresetSelect') {
    haptic();
    const presetId = String(t.value || '').trim();
    try {
      await api('/api/admin/bells/date', {
        method: 'POST',
        body: JSON.stringify({ date: S.selectedDate, preset_id: presetId || null }),
      });
      await Promise.all([loadBells(), loadSubs()]);
      toast(presetId ? '🔔 Звонки на день обновлены' : '🔔 Звонки сброшены на стандарт');
      render();
    } catch (e) {
      toast(e.message);
    }
  } else if (t.id === 'ktpClassSelect') {
    haptic();
    S.ktpClass = t.value;
    const curRows = (S.yearData && Array.isArray(S.yearData.curriculum))
      ? S.yearData.curriculum.filter(i => i.class_name === S.ktpClass)
      : [];
    const subjs = [];
    curRows.forEach(i => {
      if (i.subject && String(i.subject).trim()) subjs.push(String(i.subject).trim());
      if (i.subject_2 && String(i.subject_2).trim()) subjs.push(String(i.subject_2).trim());
    });
    if (subjs.length && !subjs.includes(S.ktpSubject)) S.ktpSubject = subjs[0];
    try {
      await loadKtpData(S.ktpClass, S.ktpSubject);
      render();
    } catch (e) {
      toast(e.message);
    }
  } else if (t.id === 'ktpSubjectSelect') {
    haptic();
    S.ktpSubject = t.value;
    try {
      await loadKtpData(S.ktpClass, S.ktpSubject);
      render();
    } catch (e) {
      toast(e.message);
    }
  } else if (t.id === 'ktpStartInput') {
    S.ktpStart = t.value || '2026-09-01';
    try {
      await loadKtpData(S.ktpClass, S.ktpSubject);
      render();
    } catch (e) {
      toast(e.message);
    }
  } else if (t.id === 'ktpEndInput') {
    S.ktpEnd = t.value || '2027-05-26';
    try {
      await loadKtpData(S.ktpClass, S.ktpSubject);
      render();
    } catch (e) {
      toast(e.message);
    }
  }
});

appEl.addEventListener('submit', async ev => {
  const form = ev.target;
  if (form.id === 'plannedAbsenceForm') {
    ev.preventDefault();
    const fd = new FormData(form);
    const teacherName = String(fd.get('teacher_name') || '').trim();
    const dateFrom = String(fd.get('date_from') || '').trim();
    const dateTo = String(fd.get('date_to') || '').trim();
    const reason = String(fd.get('reason') || '').trim();
    if (!teacherName || !dateFrom || !dateTo) {
      toast('Укажите учителя и даты отсутствия');
      return;
    }
    try {
      await api('/api/admin/teacher-absences', {
        method: 'POST',
        body: JSON.stringify({
          action: 'add',
          teacher_name: teacherName,
          date_from: dateFrom,
          date_to: dateTo,
          reason,
        }),
      });
      await loadYear();
      if (S.tab === 'subs' || S.subsData) await loadSubs().catch(() => null);
      toast('🏖 Плановое отсутствие добавлено');
      render();
    } catch (e) {
      toast(e.message);
    }
    return;
  }
  if (form.id !== 'yearEditForm') return;
  ev.preventDefault();
  const fd = new FormData(form);
  const kind = form.dataset.kind;
  let saveMsg = 'Сохранено';
  try {
    if (kind === 'class') {
      await api('/api/admin/year/class', {
        method: 'POST',
        body: JSON.stringify({ action: 'upsert', name: fd.get('name'), student_count: Number(fd.get('student_count') || 25) }),
      });
    } else if (kind === 'room') {
      await api('/api/admin/year/room', {
        method: 'POST',
        body: JSON.stringify({
          action: 'upsert',
          number: fd.get('number'),
          floor: Number(fd.get('floor') || 1),
          room_type: fd.get('room_type'),
          capacity: Number(fd.get('capacity') || 1),
          description: fd.get('description'),
        }),
      });
    } else if (kind === 'teacher') {
      const curDraft = (S.yearEditObj && S.yearEditObj.kind === 'teacher' && S.yearEditObj.data) ? S.yearEditObj.data : {};
      const pDayVal = fd.get('preferred_day_off');
      const pShiftVal = fd.get('preferred_shift');
      await api('/api/admin/year/teacher', {
        method: 'POST',
        body: JSON.stringify({
          action: 'upsert',
          name: fd.get('name'),
          old_name: form.dataset.oldName || '',
          subjects: fd.get('subjects'),
          home_room: fd.get('home_room'),
          homeroom_class: fd.get('homeroom_class'),
          max_hours_per_day: Number(fd.get('max_hours_per_day') || 7),
          max_hours_per_week: fd.get('max_hours_per_week'),
          preferred_day_off: (pDayVal === '' || pDayVal === null) ? null : Number(pDayVal),
          preferred_shift: (pShiftVal === '' || pShiftVal === null) ? null : Number(pShiftVal),
          unavailable_days: Array.isArray(curDraft.unavailable_days) ? curDraft.unavailable_days : [],
          unavailable_slots: Array.isArray(curDraft.unavailable_slots) ? curDraft.unavailable_slots : [],
        }),
      });
    } else if (kind === 'cur') {
      const res = await api('/api/admin/year/curriculum', {
        method: 'POST',
        body: JSON.stringify({
          action: 'upsert',
          id: form.dataset.id ? Number(form.dataset.id) : null,
          class_name: fd.get('class_name'),
          subject: fd.get('subject'),
          subject_2: String(fd.get('subject_2') || '').trim(),
          hours_per_week: Number(fd.get('hours_per_week') || 1),
          teacher_1: fd.get('teacher_1'),
          required_room_1: fd.get('required_room_1'),
          teacher_2: fd.get('teacher_2'),
          required_room_2: fd.get('required_room_2'),
          is_split: fd.get('is_split') === '1',
          is_paired: fd.get('is_paired') === '1',
          create_mirror: Boolean(form.querySelector('[name="create_mirror"]')?.checked),
        }),
      });
      if (res && res.mirror_item) saveMsg = 'Сохранено с зеркальной парой';
    }
    S.yearEditObj = null;
    await loadYear();
    await loadBootstrap();
    toast(saveMsg);
    render();
  } catch (e) {
    toast(e.message);
  }
});

appEl.addEventListener('input', async ev => {
  const t = ev.target;
  if (t.id === 'schedSearch') {
    S.query = t.value;
    const resEl = document.getElementById('selectorResults');
    const clrEl = document.getElementById('clearSearchBtn');
    if (clrEl) clrEl.style.display = S.query ? 'flex' : 'none';
    if (resEl) resEl.innerHTML = buildSelectorHtml();
    if (S.mode === 'class' && S.query.trim()) {
      const q = S.query.trim().toLowerCase();
      const matches = S.boot.classes.filter(c =>
        c.name.toLowerCase().includes(q) || String(c.grade) === q || `${c.shift} смена`.includes(q)
      );
      if (matches.length === 1 && S.selectedClass !== matches[0].name) {
        S.selectedClass = matches[0].name;
        storeSet('st_class', S.selectedClass);
        await loadCurrentSchedule();
        const bodyEl = document.getElementById('schedBody');
        if (bodyEl) bodyEl.innerHTML = buildSchedBodyHtml();
        if (resEl) resEl.innerHTML = buildSelectorHtml();
      }
    } else if (S.mode === 'teacher' && S.query.trim()) {
      const q = S.query.trim().toLowerCase();
      const matches = S.boot.teachers.filter(x =>
        x.name.toLowerCase().includes(q) || (x.subjects || []).some(s => s.toLowerCase().includes(q))
      );
      if (matches.length === 1 && S.selectedTeacher !== matches[0].name) {
        S.selectedTeacher = matches[0].name;
        storeSet('st_teacher', S.selectedTeacher);
        await loadCurrentSchedule();
        const bodyEl = document.getElementById('schedBody');
        if (bodyEl) bodyEl.innerHTML = buildSchedBodyHtml();
        if (resEl) resEl.innerHTML = buildSelectorHtml();
      }
    } else if (S.mode === 'room' && S.query.trim()) {
      const rq = S.query.trim().toLowerCase();
      const matches = S.boot.rooms.filter(r =>
        r.number.toLowerCase().includes(rq)
        || `${r.floor} этаж`.includes(rq)
        || (r.description || '').toLowerCase().includes(rq)
        || (r.room_type || '').toLowerCase().includes(rq)
      );
      if (matches.length === 1 && S.selectedRoom !== matches[0].number) {
        S.selectedRoom = matches[0].number;
        storeSet('st_room', S.selectedRoom);
        await loadCurrentSchedule();
        const bodyEl = document.getElementById('schedBody');
        if (bodyEl) bodyEl.innerHTML = buildSchedBodyHtml();
        if (resEl) resEl.innerHTML = buildSelectorHtml();
      }
    }
  } else if (t.id === 'absentSearch') {
    S.absentQuery = t.value;
    S.absentDropdownOpen = true;
    const el = document.getElementById('absentPickerList');
    if (el) el.innerHTML = buildAbsentPickerHtml();
  } else if (t.id === 'currentDaySearch') {
    S.currentDayQuery = t.value;
    const el = document.getElementById('currentDayLessonsList');
    if (el) el.innerHTML = buildDayCurrentListHtml();
  } else if (t.id === 'yearSearch') {
    S.yearQuery = t.value;
    const el = document.getElementById('yearList');
    if (el) el.innerHTML = buildYearListHtml();
  } else if (t.id === 'ktpTextInput') {
    S.ktpText = t.value;
  }
});

appEl.addEventListener('focusin', ev => {
  if (ev.target && ev.target.id === 'absentSearch') {
    if (!S.absentDropdownOpen) {
      S.absentDropdownOpen = true;
      const el = document.getElementById('absentPickerList');
      if (el) el.innerHTML = buildAbsentPickerHtml();
    }
  }
});

document.addEventListener('click', ev => {
  if (S.showTeacherPicker && S.absentDropdownOpen && !ev.target.closest('#absentAcWrap')) {
    S.absentDropdownOpen = false;
    const el = document.getElementById('absentPickerList');
    if (el) el.innerHTML = buildAbsentPickerHtml();
  }
  if (S.calOpen && !ev.target.closest('#customCalPopup') && !ev.target.closest('#calPickerTrigger') && !ev.target.closest('[data-action="toggleCalPopup"]')) {
    S.calOpen = false;
    render();
  }
});

appEl.addEventListener('click', async ev => {
  const target = ev.target;
  if (target.id === 'absentSearch') {
    if (!S.absentDropdownOpen) {
      S.absentDropdownOpen = true;
      const el = document.getElementById('absentPickerList');
      if (el) el.innerHTML = buildAbsentPickerHtml();
    }
    return;
  }
  if (target.closest('#clearSearchBtn')) {
    S.query = '';
    const inp = document.getElementById('schedSearch');
    if (inp) { inp.value = ''; inp.focus(); }
    const clrEl = document.getElementById('clearSearchBtn');
    if (clrEl) clrEl.style.display = 'none';
    const resEl = document.getElementById('selectorResults');
    if (resEl) resEl.innerHTML = buildSelectorHtml();
    return;
  }

  const frBtn = target.closest('[data-pick-free-room]');
  if (frBtn) {
    ev.stopPropagation();
    haptic();
    try {
      await openFreeRoomsSheet(_extractFreeRoomCtx(frBtn));
    } catch (e) {
      toast(e.message);
    }
    return;
  }

  const ftBtn = target.closest('[data-pick-free-teacher]');
  if (ftBtn) {
    ev.stopPropagation();
    haptic();
    try {
      await openFreeTeachersSheet(_extractFreeTeacherCtx(ftBtn));
    } catch (e) {
      toast(e.message);
    }
    return;
  }

  const lqBtn = target.closest('[data-lesson-quick]');
  if (lqBtn) {
    ev.stopPropagation();
    haptic();
    try {
      await openLessonQuickSheet(_extractLessonQuickCtx(lqBtn));
    } catch (e) {
      toast(e.message);
    }
    return;
  }

  if (S.editMode) {
    const swapBtn = target.closest('[data-swap-cell]');
    if (swapBtn) {
      haptic();
      const ctx = _extractSwapCellCtx(swapBtn);
      try {
        if (!S.swapSource) {
          S.swapSource = ctx;
          S.swapReasonMsg = null;
          await _fetchSwapTargets(ctx);
          render();
        } else if (
          S.swapSource.class_name === ctx.class_name
          && Number(S.swapSource.day) === Number(ctx.day)
          && Number(S.swapSource.slot) === Number(ctx.slot)
        ) {
          _clearSwapState();
          render();
        } else if (_isSwapTargetValid(swapBtn, ctx)) {
          await _executeSwap(S.swapSource, ctx);
        } else if (ctx.class_name === S.swapSource.class_name) {
          const inv = (S.swapTargets && Array.isArray(S.swapTargets.invalid)) ? S.swapTargets.invalid : [];
          const hit = inv.find(x => Number(x.day) === Number(ctx.day) && Number(x.slot) === Number(ctx.slot));
          const reason = swapBtn.dataset.swReason || (hit && hit.reason) || 'Нельзя переставить в этот слот';
          S.swapReasonMsg = { class_name: ctx.class_name, day: ctx.day, slot: ctx.slot, reason };
          toast(reason);
          render();
        } else {
          S.swapSource = ctx;
          S.swapReasonMsg = null;
          await _fetchSwapTargets(ctx);
          render();
        }
      } catch (e) {
        toast(e.message);
      }
      return;
    }
  }

  const calTrig = target.closest('#calPickerTrigger');
  if (calTrig && !calTrig.dataset.action) {
    haptic();
    S.calOpen = !S.calOpen;
    if (S.calOpen && typeof syncCalCursorFromDate === 'function') {
      syncCalCursorFromDate(S.selectedDate);
    }
    render();
    return;
  }

  const btn = target.closest('[data-set-mode],[data-pick-class],[data-pick-teacher],[data-pick-room],[data-pick-day],[data-expand-row],[data-jump-teacher],[data-jump-room],[data-jump-class],[data-school-shift],[data-school-day],[data-toggle-teachers],[data-pick-cell],[data-bells-tab],[data-canteen-shift],[data-subs-shift],[data-pick-sub-date],[data-step-sub-date],[data-cal-pick],[data-cal-quick],[data-bell-default-mon],[data-bell-default-reg],[data-bell-clone],[data-bell-edit],[data-bell-del],[data-bell-assign-date],[data-ktp-pick],[data-toggle-absent],[data-toggle-forbidden],[data-remove-forbidden],[data-remove-cancel-slot],[data-remove-pinned],[data-set-pin-group],[data-current-shift],[data-del-override],[data-pick-manual-teacher],[data-day-sub-tab],[data-day-pick-mode],[data-toggle-day-class],[data-toggle-day-slot],[data-select-cand],[data-swap-slot],[data-year-tab],[data-year-new],[data-year-edit],[data-year-del],[data-toggle-unavail-day],[data-remove-unavail-slot],[data-del-planned-absence],[data-action],[data-step-tables]');
  if (!btn) return;
  const ds = btn.dataset;

  try {
    if (ds.setMode) {
      haptic();
      S.mode = ds.setMode;
      S.query = '';
      storeSet('st_mode', S.mode);
      await loadCurrentSchedule();
      render();
    } else if (ds.schoolShift) {
      haptic();
      S.schoolShift = parseInt(ds.schoolShift, 10);
      S.schoolGrade = 0;
      S.selectedSchoolCell = null;
      await loadCurrentSchedule();
      render();
    } else if (ds.schoolDay !== undefined) {
      haptic();
      S.schoolDay = parseInt(ds.schoolDay, 10);
      S.selectedSchoolCell = null;
      await loadCurrentSchedule();
      const bodyEl = document.getElementById('schedBody');
      if (bodyEl) bodyEl.innerHTML = buildSchedBodyHtml();
      syncBackButton();
    } else if (ds.toggleTeachers) {
      haptic();
      S.schoolShowTeachers = !S.schoolShowTeachers;
      render();
    } else if (ds.pickCell) {
      haptic();
      const dayNum = parseInt(ds.cDay, 10);
      const slotNum = parseInt(ds.cSlot, 10);
      const clsName = ds.cCls;
      const dObj = S.schoolData && S.schoolData.days.find(x => x.day === dayNum);
      const sObj = dObj && dObj.slots.find(x => x.global_slot === slotNum);
      const cell = sObj && sObj.cells[clsName];
      if (cell) {
        S.selectedSchoolCell = {
          day: dayNum,
          dayName: dObj.name,
          globalSlot: slotNum,
          localSlot: sObj.local_slot,
          time: sObj.time,
          className: clsName,
          cell,
        };
        const sc = document.querySelector('.matrix-scroll');
        const sx = sc ? sc.scrollLeft : 0;
        const sy = sc ? sc.scrollTop : 0;
        const bodyEl = document.getElementById('schedBody');
        if (bodyEl) bodyEl.innerHTML = buildSchedBodyHtml();
        const sc2 = document.querySelector('.matrix-scroll');
        if (sc2) { sc2.scrollLeft = sx; sc2.scrollTop = sy; }
        syncBackButton();
      }
    } else if (ds.pickClass) {
      haptic();
      S.selectedClass = ds.pickClass;
      storeSet('st_class', S.selectedClass);
      await loadCurrentSchedule();
      const resEl = document.getElementById('selectorResults');
      const bodyEl = document.getElementById('schedBody');
      if (resEl) resEl.innerHTML = buildSelectorHtml();
      if (bodyEl) bodyEl.innerHTML = buildSchedBodyHtml();
    } else if (ds.pickTeacher) {
      haptic();
      S.selectedTeacher = ds.pickTeacher;
      storeSet('st_teacher', S.selectedTeacher);
      await loadCurrentSchedule();
      const resEl = document.getElementById('selectorResults');
      const bodyEl = document.getElementById('schedBody');
      if (resEl) resEl.innerHTML = buildSelectorHtml();
      if (bodyEl) bodyEl.innerHTML = buildSchedBodyHtml();
    } else if (ds.pickRoom) {
      haptic();
      S.selectedRoom = ds.pickRoom;
      storeSet('st_room', S.selectedRoom);
      await loadCurrentSchedule();
      const resEl = document.getElementById('selectorResults');
      const bodyEl = document.getElementById('schedBody');
      if (resEl) resEl.innerHTML = buildSelectorHtml();
      if (bodyEl) bodyEl.innerHTML = buildSchedBodyHtml();
    } else if (ds.pickDay !== undefined) {
      haptic();
      S.selectedDay = parseInt(ds.pickDay, 10);
      S.expandedIdx = -1;
      if (S.mode === 'room') await loadCurrentSchedule();
      const bodyEl = document.getElementById('schedBody');
      if (bodyEl) bodyEl.innerHTML = buildSchedBodyHtml();
    } else if (ds.expandRow !== undefined) {
      haptic();
      const idx = parseInt(ds.expandRow, 10);
      S.expandedIdx = S.expandedIdx === idx ? -1 : idx;
      const bodyEl = document.getElementById('schedBody');
      if (bodyEl) bodyEl.innerHTML = buildSchedBodyHtml();
      syncBackButton();
    } else if (ds.jumpTeacher) {
      haptic();
      pushHistory();
      S.mode = 'teacher';
      S.query = '';
      S.selectedTeacher = ds.jumpTeacher;
      storeSet('st_mode', 'teacher');
      storeSet('st_teacher', S.selectedTeacher);
      await loadCurrentSchedule();
      render();
    } else if (ds.jumpRoom) {
      haptic();
      pushHistory();
      S.mode = 'room';
      S.query = '';
      S.selectedRoom = ds.jumpRoom;
      storeSet('st_mode', 'room');
      storeSet('st_room', S.selectedRoom);
      await loadCurrentSchedule();
      render();
    } else if (ds.jumpClass) {
      haptic();
      pushHistory();
      S.mode = 'class';
      S.query = '';
      S.selectedClass = ds.jumpClass;
      storeSet('st_mode', 'class');
      storeSet('st_class', S.selectedClass);
      await loadCurrentSchedule();
      render();
    } else if (ds.bellsTab) {
      haptic();
      S.bellsTab = ds.bellsTab;
      render();
    } else if (ds.canteenShift) {
      haptic();
      S.canteenShift = parseInt(ds.canteenShift, 10);
      render();
    } else if (ds.subsShift !== undefined) {
      haptic();
      S.subsShift = parseInt(ds.subsShift, 10);
      render();
    } else if (ds.pickSubDate) {
      haptic();
      await selectSubDate(ds.pickSubDate);
    } else if (ds.stepSubDate !== undefined) {
      haptic();
      const stepDelta = parseInt(ds.stepSubDate, 10) || 1;
      await selectSubDate(_stepSchoolIso(S.selectedDate, stepDelta));
    } else if (ds.toggleAbsent) {
      haptic();
      const res = await api('/api/admin/absence/toggle', {
        method: 'POST',
        body: JSON.stringify({ date_str: S.selectedDate, teacher_name: ds.toggleAbsent }),
      });
      S.absentDropdownOpen = false;
      S.absentQuery = '';
      S.selectedDaySlots = [];
      S.dayCandidates = null;
      S.selectedCandidate = null;
      await loadSubs();
      if (res && res.planned_warning) toast(res.planned_warning);
      render();
    } else if (ds.toggleForbidden) {
      haptic();
      const tName = ds.toggleForbidden;
      const idx = S.forbiddenTeachers.indexOf(tName);
      if (idx >= 0) S.forbiddenTeachers.splice(idx, 1);
      else S.forbiddenTeachers.push(tName);
      S.absentDropdownOpen = false;
      S.absentQuery = '';
      render();
    } else if (ds.removeForbidden) {
      haptic();
      S.forbiddenTeachers = S.forbiddenTeachers.filter(x => x !== ds.removeForbidden);
      render();
    } else if (ds.removeCancelSlot) {
      haptic();
      const clsName = ds.removeCancelSlot;
      const gs = parseInt(ds.gslot, 10);
      S.cancelSlots = S.cancelSlots.filter(c => !(c.class_name === clsName && Number(c.global_slot) === gs));
      render();
    } else if (ds.removePinned) {
      haptic();
      const clsName = ds.removePinned;
      const gs = parseInt(ds.gslot, 10);
      const grp = parseInt(ds.grp || '1', 10);
      S.pinnedSubstitutes = S.pinnedSubstitutes.filter(
        p => !(p.class_name === clsName && Number(p.global_slot) === gs && Number(p.group || 1) === grp)
      );
      render();
    } else if (ds.setPinGroup) {
      haptic();
      S.manualGroup = parseInt(ds.setPinGroup, 10) === 2 ? 2 : 1;
      const dayLessons = (S.dayData && S.dayData.lessons) || [];
      const byKey = new Map(dayLessons.map(l => [`${l.class_name}:${l.global_slot}`, l]));
      const absSet = new Set((S.subsData && S.subsData.absent_teachers) || []);
      S.selectedDaySlots = S.selectedDaySlots.map(sp => {
        const les = byKey.get(`${sp.class_name}:${sp.global_slot}`);
        return les && les.is_split ? Object.assign({}, sp, { group: inferDaySlotGroup(les, absSet) }) : sp;
      });
      S.dayCandidates = null;
      S.selectedCandidate = null;
      render();
    } else if (ds.currentShift !== undefined) {
      haptic();
      S.currentDayShift = parseInt(ds.currentShift, 10) || 0;
      render();
    } else if (ds.delOverride) {
      haptic();
      const clsName = ds.cls;
      const gSlot = parseInt(ds.slot, 10);
      await api('/api/admin/day/override/delete', {
        method: 'POST',
        body: JSON.stringify({ date: S.selectedDate, class_name: clsName, global_slot: gSlot }),
      });
      S.lastDayBuild = null;
      toast('Правка удалена');
      await loadSubs();
      render();
    } else if (ds.pickManualTeacher) {
      haptic();
      S.manualTeacher = S.manualTeacher === ds.pickManualTeacher ? '' : ds.pickManualTeacher;
      S.absentDropdownOpen = false;
      S.absentQuery = '';
      S.selectedDaySlots = [];
      S.dayCandidates = null;
      S.selectedCandidate = null;
      render();
    } else if (ds.daySubTab) {
      haptic();
      S.daySubTab = ds.daySubTab;
      render();
    } else if (ds.dayPickMode) {
      haptic();
      if (['absent', 'forbidden', 'manual'].includes(ds.dayPickMode)) {
        S.dayPickMode = ds.dayPickMode;
      }
      S.selectedDaySlots = [];
      S.dayCandidates = null;
      S.selectedCandidate = null;
      render();
    } else if (ds.toggleDayClass) {
      haptic();
      const cn = ds.toggleDayClass;
      const idx = S.selectedDayClasses.indexOf(cn);
      if (idx >= 0) S.selectedDayClasses.splice(idx, 1);
      else S.selectedDayClasses.push(cn);
      render();
    } else if (ds.toggleDaySlot) {
      haptic();
      const cn = ds.toggleDaySlot;
      const gs = parseInt(ds.gslot, 10);
      const grp = parseInt(ds.grp || '0', 10);
      const pos = S.selectedDaySlots.findIndex(x => x.class_name === cn && x.global_slot === gs);
      if (pos >= 0) S.selectedDaySlots.splice(pos, 1);
      else S.selectedDaySlots.push({ class_name: cn, global_slot: gs, group: grp || null });
      S.dayCandidates = null;
      S.selectedCandidate = null;
      render();
    } else if (ds.action === 'selectAllDaySlots') {
      haptic();
      const dayLessons = (S.dayData && S.dayData.lessons) || [];
      const absSet = new Set((S.subsData && S.subsData.absent_teachers) || []);
      const targets = absSet.size
        ? dayLessons.filter(l => absSet.has(l.teacher_1) || (l.is_split && absSet.has(l.teacher_2)))
        : (S.selectedDayClasses.length ? dayLessons.filter(l => S.selectedDayClasses.includes(l.class_name)) : []);
      S.selectedDaySlots = targets.map(l => ({
        class_name: l.class_name,
        global_slot: l.global_slot,
        group: l.is_split ? inferDaySlotGroup(l, absSet) : null,
      }));
      S.dayCandidates = null;
      S.selectedCandidate = null;
      render();
    } else if (ds.action === 'findCandidates') {
      haptic();
      if (!S.selectedDaySlots.length) { toast('Выберите хотя бы один урок'); return; }
      const grpSet = new Set(S.selectedDaySlots.map(s => s.group).filter(Boolean));
      const reqGroup = grpSet.size === 1 ? Array.from(grpSet)[0] : null;
      S.dayCandidates = await api('/api/admin/day/candidates', {
        method: 'POST',
        body: JSON.stringify({ date_str: S.selectedDate, slots: S.selectedDaySlots, group: reqGroup }),
      });
      S.selectedCandidate = null;
      render();
    } else if (ds.action === 'addCancelSlots') {
      haptic();
      if (!S.selectedDaySlots.length) { toast('Выберите хотя бы один урок'); return; }
      const dayLessons = (S.dayData && S.dayData.lessons) || [];
      const byKey = new Map(dayLessons.map(l => [`${l.class_name}:${l.global_slot}`, l]));
      let added = 0;
      S.selectedDaySlots.forEach(sp => {
        const gs = Number(sp.global_slot);
        if (!S.cancelSlots.some(c => c.class_name === sp.class_name && Number(c.global_slot) === gs)) {
          const les = byKey.get(`${sp.class_name}:${gs}`);
          const localSlot = les ? Number(les.local_slot) : (gs >= 7 ? gs - 7 : gs);
          S.cancelSlots.push({
            class_name: sp.class_name,
            global_slot: gs,
            subject: les ? les.subject : '',
            local_slot: localSlot,
          });
          added += 1;
        }
        S.pinnedSubstitutes = S.pinnedSubstitutes.filter(
          p => !(p.class_name === sp.class_name && Number(p.global_slot) === gs)
        );
      });
      S.selectedDaySlots = [];
      S.dayCandidates = null;
      S.selectedCandidate = null;
      toast(added ? `🚫 Снятий на сборку: ${added}` : 'Выбранные уроки уже добавлены к снятию');
      render();
    } else if (ds.action === 'addPinnedSubstitutes') {
      haptic();
      if (!S.manualTeacher) { toast('Выберите учителя для замены'); return; }
      if (!S.selectedDaySlots.length) { toast('Выберите хотя бы один урок'); return; }
      const dayLessons = (S.dayData && S.dayData.lessons) || [];
      const byKey = new Map(dayLessons.map(l => [`${l.class_name}:${l.global_slot}`, l]));
      const absSet = new Set((S.subsData && S.subsData.absent_teachers) || []);
      S.selectedDaySlots.forEach(sp => {
        const gs = Number(sp.global_slot);
        const les = byKey.get(`${sp.class_name}:${gs}`);
        const grp = les && les.is_split ? inferDaySlotGroup(les, absSet) : (Number(sp.group) || 1);
        const localSlot = les ? Number(les.local_slot) : (gs >= 7 ? gs - 7 : gs);
        S.pinnedSubstitutes = S.pinnedSubstitutes.filter(
          p => !(p.class_name === sp.class_name && Number(p.global_slot) === gs && Number(p.group || 1) === grp)
        );
        S.cancelSlots = S.cancelSlots.filter(
          c => !(c.class_name === sp.class_name && Number(c.global_slot) === gs)
        );
        S.pinnedSubstitutes.push({
          class_name: sp.class_name,
          global_slot: gs,
          group: grp,
          teacher: S.manualTeacher,
          subject: les ? les.subject : '',
          local_slot: localSlot,
        });
      });
      const cnt = S.selectedDaySlots.length;
      S.selectedDaySlots = [];
      S.dayCandidates = null;
      S.selectedCandidate = null;
      toast(`📌 Закреплено на сборку: ${cnt}`);
      render();
    } else if (ds.action === 'applyManualReplace') {
      haptic();
      if (!S.manualTeacher || !S.selectedDaySlots.length) {
        toast('Выберите учителя и уроки для замены');
        return;
      }
      const dayLessons = (S.dayData && S.dayData.lessons) || [];
      const byKey = new Map(dayLessons.map(l => [`${l.class_name}:${l.global_slot}`, l]));
      const absSet = new Set((S.subsData && S.subsData.absent_teachers) || []);
      const slotsPayload = S.selectedDaySlots.map(sp => {
        const les = byKey.get(`${sp.class_name}:${sp.global_slot}`);
        return {
          class_name: sp.class_name,
          global_slot: sp.global_slot,
          group: les && les.is_split ? inferDaySlotGroup(les, absSet) : (sp.group || null),
        };
      });
      const res = await api('/api/admin/day/replace', {
        method: 'POST',
        body: JSON.stringify({
          date_str: S.selectedDate,
          teacher_name: S.manualTeacher,
          slots: slotsPayload,
          reason: 'Ручная замена',
        }),
      });
      S.lastDayBuild = null;
      toast(`Заменено уроков: ${res.applied}`);
      S.selectedDaySlots = [];
      S.dayCandidates = null;
      S.selectedCandidate = null;
      await loadSubs();
      render();
    } else if (ds.action === 'clearManualTeacher') {
      haptic();
      S.manualTeacher = '';
      S.manualGroup = 1;
      S.selectedDaySlots = [];
      S.dayCandidates = null;
      S.selectedCandidate = null;
      render();
    } else if (ds.selectCand) {
      haptic();
      S.selectedCandidate = S.selectedCandidate === ds.selectCand ? null : ds.selectCand;
      render();
    } else if (ds.action === 'confirmReplace') {
      haptic();
      if (!S.selectedCandidate || !S.selectedDaySlots.length) return;
      const slotsToApply = (S.dayCandidates && S.dayCandidates.partial_lessons || [])
        .find(c => c.teacher_name === S.selectedCandidate)?.available_global_slots;
      const filteredSlots = slotsToApply
        ? S.selectedDaySlots.filter(s => slotsToApply.includes(s.global_slot))
        : S.selectedDaySlots;
      const res = await api('/api/admin/day/replace', {
        method: 'POST',
        body: JSON.stringify({
          date_str: S.selectedDate,
          teacher_name: S.selectedCandidate,
          slots: filteredSlots,
          reason: S.dayPickMode === 'manual' ? 'Ручная замена' : 'Замена (болезнь)',
        }),
      });
      S.lastDayBuild = null;
      toast(`Заменено уроков: ${res.applied}`);
      S.selectedDaySlots = [];
      S.dayCandidates = null;
      S.selectedCandidate = null;
      await loadSubs();
      render();
    } else if (ds.action === 'noReplacement') {
      haptic();
      const absTeachers = S.dayPickMode === 'manual' && S.manualTeacher ? [S.manualTeacher] : [];
      const res = await api('/api/admin/day/no-replacement', {
        method: 'POST',
        body: JSON.stringify({
          date_str: S.selectedDate,
          class_names: S.selectedDayClasses,
          absent_teachers: absTeachers,
          slots: S.selectedDaySlots,
        }),
      });
      S.lastDayBuild = null;
      toast(`Применено без замены: ${res.applied}`);
      S.selectedDayClasses = [];
      S.selectedDaySlots = [];
      S.dayCandidates = null;
      await loadSubs();
      render();
    } else if (ds.swapSlot !== undefined) {
      haptic();
      const gs = parseInt(ds.swapSlot, 10);
      const pos = S.swapSlots.indexOf(gs);
      if (pos >= 0) S.swapSlots.splice(pos, 1);
      else {
        if (S.swapSlots.length >= 2) S.swapSlots.shift();
        S.swapSlots.push(gs);
      }
      render();
    } else if (ds.action === 'doSwap') {
      haptic();
      if (S.swapSlots.length !== 2) return;
      const res = await api('/api/admin/day/swap', {
        method: 'POST',
        body: JSON.stringify({
          date_str: S.selectedDate,
          class_name: S.swapClass,
          slot_a: S.swapSlots[0],
          slot_b: S.swapSlots[1],
        }),
      });
      S.lastDayBuild = null;
      toast((res.messages && res.messages[0]) || 'Уроки поменяны местами');
      S.swapSlots = [];
      await loadSubs();
      render();
    } else if (ds.action === 'broadcastSubs') {
      haptic();
      const res = await api('/api/admin/day/broadcast', {
        method: 'POST',
        body: JSON.stringify({ date_str: S.selectedDate }),
      });
      toast(`📢 Разослано: ${res.sent} польз.`);
    } else if (ds.yearTab) {
      haptic();
      S.yearTab = ds.yearTab;
      S.yearEditObj = null;
      if (!S.yearData) await loadYear();
      if (S.yearTab === 'curriculum' && !S.ktpLoaded) {
        await loadKtpData(S.ktpClass, S.ktpSubject).catch(() => null);
      }
      render();
    } else if (ds.yearNew) {
      haptic();
      const initData = ds.yearNew === 'teacher'
        ? { name: '', subjects: [], home_room: '', max_hours_per_day: 7, max_hours_per_week: '', homeroom_class: '', preferred_day_off: '', preferred_shift: '', unavailable_days: [], unavailable_slots: [] }
        : null;
      S.yearEditObj = { kind: ds.yearNew, isNew: true, origName: '', data: initData };
      render();
    } else if (ds.yearEdit) {
      haptic();
      const [kind] = ds.yearEdit.split(':');
      const key = ds.yearEdit.slice(kind.length + 1);
      let obj = null;
      if (kind === 'class') obj = S.yearData.classes.find(x => x.name === key);
      else if (kind === 'room') obj = S.yearData.rooms.find(x => x.number === key);
      else if (kind === 'teacher') obj = S.yearData.teachers.find(x => x.name === key);
      else if (kind === 'cur') obj = S.yearData.curriculum.find(x => String(x.id) === key);
      if (obj) {
        const cloned = JSON.parse(JSON.stringify(obj));
        S.yearEditObj = { kind, isNew: false, origName: kind === 'teacher' ? (obj.name || '') : '', data: cloned };
        render();
        setTimeout(() => {
          const el = document.getElementById('yearEditForm');
          if (el && typeof el.scrollIntoView === 'function') {
            el.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
          }
        }, 40);
      }
    } else if (ds.toggleUnavailDay !== undefined) {
      haptic();
      const dayIdx = parseInt(ds.toggleUnavailDay, 10);
      syncTeacherDraftFromForm();
      if (S.yearEditObj && S.yearEditObj.kind === 'teacher' && S.yearEditObj.data && dayIdx >= 0 && dayIdx <= 4) {
        const days = Array.isArray(S.yearEditObj.data.unavailable_days) ? S.yearEditObj.data.unavailable_days.map(Number) : [];
        const pos = days.indexOf(dayIdx);
        if (pos >= 0) days.splice(pos, 1);
        else days.push(dayIdx);
        days.sort((a, b2) => a - b2);
        S.yearEditObj.data.unavailable_days = days;
        render();
      }
    } else if (ds.removeUnavailSlot) {
      haptic();
      syncTeacherDraftFromForm();
      if (S.yearEditObj && S.yearEditObj.kind === 'teacher' && S.yearEditObj.data) {
        const curSlots = Array.isArray(S.yearEditObj.data.unavailable_slots) ? S.yearEditObj.data.unavailable_slots : [];
        S.yearEditObj.data.unavailable_slots = curSlots.filter(sk => sk !== ds.removeUnavailSlot);
        render();
      }
    } else if (ds.delPlannedAbsence) {
      haptic();
      await api('/api/admin/teacher-absences', {
        method: 'POST',
        body: JSON.stringify({ action: 'delete', id: Number(ds.delPlannedAbsence) }),
      });
      await loadYear();
      if (S.tab === 'subs' || S.subsData) await loadSubs().catch(() => null);
      toast('Отсутствие удалено');
      render();
    } else if (ds.yearDel) {
      haptic();
      const kind = ds.yearDel.split(':')[0];
      const key = ds.yearDel.slice(kind.length + 1);
      if (kind === 'class') await api('/api/admin/year/class', { method: 'POST', body: JSON.stringify({ action: 'delete', name: key }) });
      else if (kind === 'room') await api('/api/admin/year/room', { method: 'POST', body: JSON.stringify({ action: 'delete', number: key }) });
      else if (kind === 'teacher') await api('/api/admin/year/teacher', { method: 'POST', body: JSON.stringify({ action: 'delete', name: key }) });
      else if (kind === 'cur') await api('/api/admin/year/curriculum', { method: 'POST', body: JSON.stringify({ action: 'delete', id: Number(key) }) });
      await loadYear();
      await loadBootstrap();
      toast('Удалено');
      render();
    } else if (ds.action === 'cancelYearEdit') {
      haptic();
      S.yearEditObj = null;
      render();
    } else if (ds.action === 'previewYearExcel') {
      haptic();
      const inp = document.getElementById('yearExcelFile');
      if (!inp || !inp.files || !inp.files[0]) { toast('Выберите .xlsx файл'); return; }
      const file = inp.files[0];
      const b64 = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ''));
        reader.onerror = reject;
        reader.readAsDataURL(file);
      });
      S.yearPreview = await api('/api/admin/year/excel/preview', {
        method: 'POST',
        body: JSON.stringify({ filename: file.name, data_base64: b64 }),
      });
      render();
    } else if (ds.action === 'saveYearExcel') {
      haptic();
      if (!S.yearPreview || !S.yearPreview.preview_id) return;
      await api('/api/admin/year/excel/save', {
        method: 'POST',
        body: JSON.stringify({ preview_id: S.yearPreview.preview_id }),
      });
      S.yearPreview = null;
      await loadYear();
      await loadBootstrap();
      toast('✅ Данные сохранены в базу');
      render();
    } else if (ds.action === 'togglePreserveDays') {
      haptic();
      S.preserveDays = !S.preserveDays;
      render();
    } else if (ds.action === 'toggleSwapHelp') {
      haptic();
      S.swapHelpOpen = !S.swapHelpOpen;
      render();
    } else if (ds.action === 'dismissSwapReason') {
      haptic();
      S.swapReasonMsg = null;
      render();
    } else if (ds.action === 'generateYear') {
      haptic();
      S.solvingNow = true;
      render();
      try {
        const res = await api('/api/admin/year/generate', {
          method: 'POST',
          body: JSON.stringify({ preserve_days: S.preserveDays, preview: true }),
        });
        if (res.preview && res.draft_id) {
          S.yearDraft = res;
          S.yearDraftClass = (Array.isArray(res.classes) && res.classes[0]) || '';
          toast('✅ Черновик собран — проверьте и утвердите');
        } else {
          await loadYear();
          await loadBootstrap();
          const m = res.metrics;
          toast(m ? `✅ Готово (${m.total_lessons} ур., ${m.solve_time_sec}с)` : '✅ Сетка пересчитана');
        }
      } finally {
        S.solvingNow = false;
        render();
      }
    } else if (ds.action === 'applyYearDraft') {
      haptic();
      if (!S.yearDraft || !S.yearDraft.draft_id) return;
      const res = await api('/api/admin/year/generate/apply', {
        method: 'POST',
        body: JSON.stringify({ draft_id: S.yearDraft.draft_id }),
      });
      S.yearDraft = null;
      S.yearDraftClass = '';
      await loadYear();
      await loadBootstrap();
      const m = res.metrics;
      toast(m ? `✅ Утверждено (${m.total_lessons} ур.)` : '✅ Сетка утверждена и сохранена');
      render();
    } else if (ds.action === 'discardYearDraft') {
      haptic();
      if (S.yearDraft && S.yearDraft.draft_id) {
        await api('/api/admin/year/generate/discard', {
          method: 'POST',
          body: JSON.stringify({ draft_id: S.yearDraft.draft_id }),
        }).catch(() => null);
      }
      S.yearDraft = null;
      S.yearDraftClass = '';
      toast('Черновик отклонён');
      render();
    } else if (ds.action === 'exportExcel') {
      haptic();
      await exportExcelSafe();
    } else if (ds.action === 'exportClassPdf') {
      haptic();
      await exportPdfSafe({ mode: 'schedule', class_name: S.selectedClass });
    } else if (ds.action === 'exportSchoolPdf') {
      haptic();
      await exportPdfSafe({ mode: 'schedule', shift: S.schoolShift });
    } else if (ds.action === 'exportDayPdf') {
      haptic();
      await exportPdfSafe({ mode: 'day', date: S.selectedDate });
    } else if (ds.action === 'openPlannedAbsences') {
      haptic();
      await openPlannedAbsences();
    } else if (ds.action === 'addUnavailSlot') {
      haptic();
      const dEl = document.getElementById('unavailSlotDay');
      const sEl = document.getElementById('unavailSlotNum');
      const dVal = dEl ? parseInt(dEl.value, 10) : 0;
      const sVal = sEl ? parseInt(sEl.value, 10) : 1;
      syncTeacherDraftFromForm();
      if (S.yearEditObj && S.yearEditObj.kind === 'teacher' && S.yearEditObj.data) {
        const key = `${dVal}:${sVal}`;
        const slots = Array.isArray(S.yearEditObj.data.unavailable_slots) ? S.yearEditObj.data.unavailable_slots : [];
        if (!slots.includes(key)) {
          slots.push(key);
          slots.sort((a, b2) => {
            const [ad, as] = a.split(':').map(Number);
            const [bd, bs] = b2.split(':').map(Number);
            return ad !== bd ? ad - bd : as - bs;
          });
        }
        S.yearEditObj.data.unavailable_slots = slots;
        render();
      }
    } else if (ds.action === 'downloadGoogleFormScript') {
      haptic();
      await downloadGoogleFormScript();
    } else if (ds.action === 'importRulesCsv') {
      haptic();
      await importTeacherRulesCsv();
    } else if (ds.action === 'exportDayExcel') {
      haptic();
      await exportDayExcelSafe(S.selectedDate);
    } else if (ds.action === 'exportTemplateCurrent') {
      haptic();
      await exportTemplateSafe('current');
    } else if (ds.action === 'exportTemplateEmpty') {
      haptic();
      await exportTemplateSafe('empty');
    } else if (ds.action === 'togglePicker') {
      haptic();
      S.showTeacherPicker = !S.showTeacherPicker;
      if (!S.showTeacherPicker) S.absentDropdownOpen = false;
      render();
    } else if (ds.action === 'buildDaySchedule') {
      haptic();
      toast('Собираю расписание дня…');
      const res = await api('/api/admin/day/build', {
        method: 'POST',
        body: JSON.stringify({
          date: S.selectedDate,
          forbidden_substitutes: S.forbiddenTeachers || [],
          cancel_slots: (S.cancelSlots || []).map(c => ({
            class_name: c.class_name,
            global_slot: Number(c.global_slot),
          })),
          pinned_substitutes: (S.pinnedSubstitutes || []).map(p => ({
            class_name: p.class_name,
            global_slot: Number(p.global_slot),
            group: Number(p.group || 1),
            teacher: p.teacher,
          })),
        }),
      });
      S.lastDayBuild = res;
      S.selectedDaySlots = [];
      S.dayCandidates = null;
      S.selectedCandidate = null;
      await loadSubs();
      const st = res.stats || {};
      toast(`Готово: замен ${st.replaced ?? 0}, переносов ${st.moved ?? 0}`);
      render();
    } else if (ds.action === 'autoSubs') {
      haptic();
      const res = await api('/api/admin/substitutions/auto', { method: 'POST', body: JSON.stringify({ date_str: S.selectedDate }) });
      S.lastDayBuild = null;
      toast(`Применено изменений: ${res.applied}`);
      await loadSubs();
      render();
    } else if (ds.action === 'clearSubs') {
      haptic();
      await api('/api/admin/substitutions/clear', {
        method: 'POST',
        body: JSON.stringify({ date_str: S.selectedDate, scope: 'all' }),
      });
      resetDayBuilderState();
      S.manualTeacher = '';
      S.manualGroup = 1;
      S.swapSlots = [];
      toast('Замены и условия дня сброшены');
      await loadSubs();
      render();
    } else if (ds.action === 'clearShortened') {
      haptic();
      await api('/api/admin/shortened', {
        method: 'POST',
        body: JSON.stringify({ date_str: S.selectedDate, enabled: false }),
      });
      S.lastDayBuild = null;
      toast('Обычный день восстановлен');
      await loadSubs();
      render();
    } else if (ds.action === 'toggleShortened') {
      haptic();
      const enable = ds.enable === 'true';
      await api('/api/admin/shortened', {
        method: 'POST',
        body: JSON.stringify({ date_str: S.selectedDate, enabled: enable, lesson_minutes: 30, max_lessons: 4 }),
      });
      S.lastDayBuild = null;
      toast(enable ? 'Включён сокращённый день 30м/4ур' : 'Обычный день восстановлен');
      await loadSubs();
      render();
    } else if (ds.action === 'toggleSanpin') {
      haptic();
      const res = await api('/api/admin/settings', {
        method: 'POST',
        body: JSON.stringify({ sanpin_enabled: !S.boot.settings.sanpin_enabled }),
      });
      S.boot.settings = res.settings;
      toast('СанПиН обновлён');
      render();
    } else if (ds.action === 'toggleCalPopup') {
      haptic();
      S.calOpen = !S.calOpen;
      if (S.calOpen && typeof syncCalCursorFromDate === 'function') {
        syncCalCursorFromDate(S.selectedDate);
      }
      render();
    } else if (ds.action === 'calPrevMonth') {
      haptic();
      let m = Number(S.calMonth || 12) - 1;
      let y = Number(S.calYear || new Date().getFullYear());
      if (m < 1) { m = 12; y -= 1; }
      S.calMonth = m;
      S.calYear = y;
      render();
    } else if (ds.action === 'calNextMonth') {
      haptic();
      let m = Number(S.calMonth || 12) + 1;
      let y = Number(S.calYear || new Date().getFullYear());
      if (m > 12) { m = 1; y += 1; }
      S.calMonth = m;
      S.calYear = y;
      render();
    } else if (ds.calPick) {
      haptic();
      const iso = ds.calPick;
      S.calOpen = false;
      if (typeof syncCalCursorFromDate === 'function') syncCalCursorFromDate(iso);
      await selectSubDate(iso);
    } else if (ds.calQuick) {
      haptic();
      const iso = _quickCalIso(ds.calQuick);
      S.calOpen = false;
      if (typeof syncCalCursorFromDate === 'function') syncCalCursorFromDate(iso);
      await selectSubDate(iso);
    } else if (ds.action === 'toggleEditMode') {
      haptic();
      S.editMode = !S.editMode;
      _clearSwapState();
      render();
    } else if (ds.action === 'clearSwapSource') {
      haptic();
      _clearSwapState();
      render();
    } else if (ds.bellDefaultMon) {
      haptic();
      await api('/api/admin/bells/default', {
        method: 'POST',
        body: JSON.stringify({ kind: 'mon', preset_id: ds.bellDefaultMon }),
      });
      await loadBells();
      toast('🔔 Шаблон по умолчанию для Пн обновлён');
      render();
    } else if (ds.bellDefaultReg) {
      haptic();
      await api('/api/admin/bells/default', {
        method: 'POST',
        body: JSON.stringify({ kind: 'regular', preset_id: ds.bellDefaultReg }),
      });
      await loadBells();
      toast('🔔 Шаблон по умолчанию для Вт–Пт обновлён');
      render();
    } else if (ds.bellClone) {
      haptic();
      const presets = (S.bellsData && Array.isArray(S.bellsData.presets)) ? S.bellsData.presets : [];
      const p = presets.find(x => x.id === ds.bellClone);
      if (p) openBellPresetModal(p, true);
    } else if (ds.bellEdit) {
      haptic();
      const presets = (S.bellsData && Array.isArray(S.bellsData.presets)) ? S.bellsData.presets : [];
      const p = presets.find(x => x.id === ds.bellEdit);
      if (p) openBellPresetModal(p, false);
    } else if (ds.bellDel) {
      haptic();
      await api('/api/admin/bells/preset/delete', {
        method: 'POST',
        body: JSON.stringify({ id: ds.bellDel }),
      });
      await loadBells();
      toast('🗑 Шаблон звонков удалён');
      render();
    } else if (ds.bellAssignDate) {
      haptic();
      openBellDateAssignModal(ds.bellAssignDate);
    } else if (ds.action === 'newBellPreset') {
      haptic();
      openBellPresetModal(null, false);
    } else if (ds.action === 'toggleKtpCard') {
      haptic();
      S.ktpOpen = !S.ktpOpen;
      if (S.ktpOpen && !S.ktpLoaded) {
        if (typeof getKtpSelectionContext === 'function') {
          const ctx = getKtpSelectionContext();
          if (!S.ktpClass && ctx.cls) S.ktpClass = ctx.cls;
          if (!S.ktpSubject && ctx.subj) S.ktpSubject = ctx.subj;
        }
        await loadKtpData(S.ktpClass, S.ktpSubject).catch(() => null);
      }
      render();
    } else if (ds.action === 'refreshKtp') {
      haptic();
      const cEl = document.getElementById('ktpClassSelect');
      const sEl = document.getElementById('ktpSubjectSelect');
      const stEl = document.getElementById('ktpStartInput');
      const enEl = document.getElementById('ktpEndInput');
      if (cEl) S.ktpClass = cEl.value;
      if (sEl) S.ktpSubject = sEl.value;
      if (stEl && stEl.value) S.ktpStart = stEl.value;
      if (enEl && enEl.value) S.ktpEnd = enEl.value;
      await loadKtpData(S.ktpClass, S.ktpSubject);
      toast('🔄 КТП обновлено');
      render();
    } else if (ds.action === 'importKtp') {
      haptic();
      const cls = String(document.getElementById('ktpClassSelect')?.value || S.ktpClass || '').trim();
      const subj = String(document.getElementById('ktpSubjectSelect')?.value || S.ktpSubject || '').trim();
      const txt = String(document.getElementById('ktpTextInput')?.value || S.ktpText || '');
      const fileInp = document.getElementById('ktpFileInput');
      S.ktpClass = cls;
      S.ktpSubject = subj;
      S.ktpText = txt;
      let res;
      if (fileInp && fileInp.files && fileInp.files[0]) {
        const fd = new FormData();
        fd.append('file', fileInp.files[0]);
        if (cls) fd.append('class_name', cls);
        if (subj) fd.append('subject', subj);
        const headers = { 'X-Pinggy-No-Screen': '1' };
        if (tg && tg.initData) headers['X-Telegram-Init-Data'] = tg.initData;
        const fRes = await fetch('/api/admin/ktp/import', { method: 'POST', headers, body: fd });
        res = await fRes.json().catch(() => ({}));
        if (!fRes.ok) throw new Error(res.error || `HTTP ${fRes.status}`);
        if (Array.isArray(res.groups) && res.groups[0]) {
          S.ktpClass = res.groups[0].class_name || S.ktpClass;
          S.ktpSubject = res.groups[0].subject || S.ktpSubject;
        }
      } else {
        if (!cls || !subj) { toast('Выберите класс и предмет'); return; }
        if (!txt.trim()) { toast('Введите темы КТП или выберите файл'); return; }
        res = await api('/api/admin/ktp/import', {
          method: 'POST',
          body: JSON.stringify({ class_name: cls, subject: subj, text: txt }),
        });
      }
      await loadKtpData(S.ktpClass, S.ktpSubject);
      toast(`✅ Загружено тем: ${Number(res.imported_count || 0)}`);
      render();
    } else if (ds.action === 'exportKtpTemplate') {
      haptic();
      await exportKtpTemplateSafe();
    } else if (ds.action === 'exportKtpExcel') {
      haptic();
      const cls = String(document.getElementById('ktpClassSelect')?.value || S.ktpClass || '').trim();
      const subj = String(document.getElementById('ktpSubjectSelect')?.value || S.ktpSubject || '').trim();
      const sd = String(document.getElementById('ktpStartInput')?.value || S.ktpStart || '2026-09-01').trim();
      const ed = String(document.getElementById('ktpEndInput')?.value || S.ktpEnd || '2027-05-26').trim();
      await exportKtpExcelSafe(cls, subj, sd, ed);
    } else if (ds.action === 'deleteKtp') {
      haptic();
      const cls = String(document.getElementById('ktpClassSelect')?.value || S.ktpClass || '').trim();
      const subj = String(document.getElementById('ktpSubjectSelect')?.value || S.ktpSubject || '').trim();
      if (!cls || !subj) { toast('Выберите класс и предмет'); return; }
      await api('/api/admin/ktp/delete', {
        method: 'POST',
        body: JSON.stringify({ class_name: cls, subject: subj }),
      });
      S.ktpText = '';
      S.ktpData = null;
      await loadKtpData(cls, subj);
      toast('🗑 КТП удалено');
      render();
    } else if (ds.ktpPick) {
      haptic();
      const sep = ds.ktpPick.indexOf('|');
      if (sep >= 0) {
        S.ktpClass = ds.ktpPick.slice(0, sep);
        S.ktpSubject = ds.ktpPick.slice(sep + 1);
        S.ktpOpen = true;
        await loadKtpData(S.ktpClass, S.ktpSubject);
        render();
      }
    } else if (ds.stepTables) {
      haptic();
      const delta = parseInt(ds.stepTables, 10);
      const next = Math.max(1, Math.min(30, S.boot.settings.canteen_tables + delta));
      const res = await api('/api/admin/settings', { method: 'POST', body: JSON.stringify({ canteen_tables: next }) });
      S.boot.settings = res.settings;
      toast(`Столов: ${next}`);
      render();
    }
  } catch (e) {
    toast(e.message);
  }
});

appEl.addEventListener('dragstart', async ev => {
  if (!S.editMode) return;
  const cell = ev.target.closest('[data-swap-cell]');
  if (!cell) return;
  const ctx = _extractSwapCellCtx(cell);
  if (ev.dataTransfer) {
    ev.dataTransfer.effectAllowed = 'move';
    try { ev.dataTransfer.setData('text/plain', `${ctx.class_name}:${ctx.day}:${ctx.slot}`); } catch (_) {}
  }
  const sameSrc = Boolean(
    S.swapSource
    && S.swapSource.class_name === ctx.class_name
    && Number(S.swapSource.day) === Number(ctx.day)
    && Number(S.swapSource.slot) === Number(ctx.slot)
  );
  if (!sameSrc) {
    S.swapSource = ctx;
    S.swapTargets = null;
    cell.classList.add('swap-src');
    try {
      await _fetchSwapTargets(ctx);
      _applySwapClassesInDom();
    } catch (e) {
      toast(e.message);
    }
  }
});

appEl.addEventListener('dragover', ev => {
  if (!S.editMode || !S.swapSource) return;
  const cell = ev.target.closest('[data-swap-cell]');
  if (!cell) return;
  const ctx = _extractSwapCellCtx(cell);
  if (_isSwapTargetValid(cell, ctx)) {
    ev.preventDefault();
    if (ev.dataTransfer) ev.dataTransfer.dropEffect = 'move';
  }
});

appEl.addEventListener('drop', async ev => {
  if (!S.editMode || !S.swapSource) return;
  const cell = ev.target.closest('[data-swap-cell]');
  if (!cell) return;
  ev.preventDefault();
  const ctx = _extractSwapCellCtx(cell);
  if (
    S.swapSource.class_name === ctx.class_name
    && Number(S.swapSource.day) === Number(ctx.day)
    && Number(S.swapSource.slot) === Number(ctx.slot)
  ) {
    return;
  }
  if (_isSwapTargetValid(cell, ctx)) {
    try {
      await _executeSwap(S.swapSource, ctx);
    } catch (e) {
      toast(e.message);
    }
  } else {
    toast('Нельзя переставить в этот слот');
  }
});

// Touch Drag-and-Drop for Mobile Edit Mode (#25)
let _touchDrag = null;
function _cleanupTouchDrag() {
  if (!_touchDrag) return;
  if (_touchDrag.holdTimer) clearTimeout(_touchDrag.holdTimer);
  if (_touchDrag.dayTimer) clearTimeout(_touchDrag.dayTimer);
  if (_touchDrag.ghostEl && _touchDrag.ghostEl.parentNode) _touchDrag.ghostEl.remove();
  if (_touchDrag.parkedCell && _touchDrag.parkedCell.parentNode) _touchDrag.parkedCell.remove();
  if (_touchDrag.hoverEl) _touchDrag.hoverEl.classList.remove('swap-drop-hover');
  _touchDrag = null;
}

function _syncFbDraftInputs() {
  const tEl = document.getElementById('fbTitleInput');
  const dEl = document.getElementById('fbDetailsInput');
  const cEl = document.getElementById('fbCtxInput');
  if (tEl) S.fbDraftTitle = tEl.value;
  if (dEl) S.fbDraftDetails = dEl.value;
  if (cEl) S.feedbackCtx = cEl.value;
}

appEl.addEventListener('touchstart', ev => {
  if (!S.editMode || !isAdminUser() || !ev.touches || ev.touches.length !== 1) return;
  if (ev.target.closest('[data-pick-free-room],[data-pick-free-teacher],[data-lesson-quick]')) return;
  const cell = ev.target.closest('[data-swap-cell]');
  if (!cell) return;
  const ctx = _extractSwapCellCtx(cell);
  const t = ev.touches[0];
  const alreadySrc = Boolean(
    S.swapSource
    && S.swapSource.class_name === ctx.class_name
    && Number(S.swapSource.day) === Number(ctx.day)
    && Number(S.swapSource.slot) === Number(ctx.slot)
  );
  if (!ctx.subject && !alreadySrc) return;
  _cleanupTouchDrag();
  const state = {
    cell,
    ctx,
    startX: t.clientX,
    startY: t.clientY,
    ready: alreadySrc,
    active: false,
    ghostEl: null,
    hoverEl: null,
    dayTimer: null,
    hoverDayVal: null,
    holdTimer: null,
  };
  if (!alreadySrc) {
    state.holdTimer = setTimeout(() => {
      if (_touchDrag === state) {
        state.ready = true;
        haptic();
      }
    }, 180);
  }
  _touchDrag = state;
}, { passive: true });

document.addEventListener('touchmove', async ev => {
  const st = _touchDrag;
  if (!st || !ev.touches || ev.touches.length !== 1) return;
  const t = ev.touches[0];
  const dx = t.clientX - st.startX;
  const dy = t.clientY - st.startY;
  if (!st.active) {
    if (!st.ready && (dx * dx + dy * dy) > 100) {
      _cleanupTouchDrag();
      return;
    }
    if (!st.ready || (dx * dx + dy * dy) < 144) return;
    st.active = true;
    const g = document.createElement('div');
    g.id = 'swapDragGhost';
    g.className = 'swap-drag-ghost';
    g.textContent = `${st.ctx.class_name} · ${st.ctx.subject || 'Урок'}`;
    document.body.appendChild(g);
    st.ghostEl = g;
    const sameSrc = Boolean(
      S.swapSource
      && S.swapSource.class_name === st.ctx.class_name
      && Number(S.swapSource.day) === Number(st.ctx.day)
      && Number(S.swapSource.slot) === Number(st.ctx.slot)
    );
    if (!sameSrc) {
      S.swapSource = st.ctx;
      S.swapTargets = null;
      S.swapReasonMsg = null;
      _fetchSwapTargets(st.ctx).then(() => {
        if (_touchDrag === st) _applySwapClassesInDom();
      }).catch(() => null);
    }
  }
  ev.preventDefault();
  if (st.ghostEl) {
    st.ghostEl.style.left = `${t.clientX}px`;
    st.ghostEl.style.top = `${t.clientY}px`;
  }
  const elUnder = document.elementFromPoint(t.clientX, t.clientY);
  const dayBtn = elUnder ? elUnder.closest('[data-pick-day]') : null;
  if (dayBtn && S.mode === 'class') {
    const dv = parseInt(dayBtn.dataset.pickDay, 10);
    if (Number.isFinite(dv) && dv !== S.selectedDay && st.hoverDayVal !== dv) {
      if (st.dayTimer) clearTimeout(st.dayTimer);
      st.hoverDayVal = dv;
      st.dayTimer = setTimeout(() => {
        if (_touchDrag === st) {
          S.selectedDay = dv;
          const bodyEl = document.getElementById('schedBody');
          if (bodyEl) {
            if (st.cell && !st.parkedCell && document.body) {
              st.cell.classList.add('sr-only-input');
              document.body.appendChild(st.cell);
              st.parkedCell = st.cell;
            }
            bodyEl.innerHTML = buildSchedBodyHtml();
          }
        }
      }, 360);
    }
  } else if (st.dayTimer) {
    clearTimeout(st.dayTimer);
    st.dayTimer = null;
    st.hoverDayVal = null;
  }
  const targetCell = elUnder ? elUnder.closest('[data-swap-cell]') : null;
  if (st.hoverEl && st.hoverEl !== targetCell) {
    st.hoverEl.classList.remove('swap-drop-hover');
    st.hoverEl = null;
  }
  if (targetCell && targetCell !== st.cell) {
    targetCell.classList.add('swap-drop-hover');
    st.hoverEl = targetCell;
  }
}, { passive: false });

document.addEventListener('touchend', async ev => {
  const st = _touchDrag;
  if (!st) return;
  const wasActive = st.active;
  const touch = (ev.changedTouches && ev.changedTouches[0]) ? ev.changedTouches[0] : null;
  _cleanupTouchDrag();
  if (!wasActive || !touch || !S.swapSource) return;
  ev.preventDefault();
  const elUnder = document.elementFromPoint(touch.clientX, touch.clientY);
  const targetCell = elUnder ? elUnder.closest('[data-swap-cell]') : null;
  if (!targetCell) return;
  const dstCtx = _extractSwapCellCtx(targetCell);
  if (
    S.swapSource.class_name === dstCtx.class_name
    && Number(S.swapSource.day) === Number(dstCtx.day)
    && Number(S.swapSource.slot) === Number(dstCtx.slot)
  ) return;
  if (_isSwapTargetValid(targetCell, dstCtx)) {
    try {
      await _executeSwap(S.swapSource, dstCtx);
    } catch (e) {
      toast(e.message);
    }
  } else if (dstCtx.class_name === S.swapSource.class_name) {
    const inv = (S.swapTargets && Array.isArray(S.swapTargets.invalid)) ? S.swapTargets.invalid : [];
    const hit = inv.find(x => Number(x.day) === Number(dstCtx.day) && Number(x.slot) === Number(dstCtx.slot));
    const reason = targetCell.dataset.swReason || (hit && hit.reason) || 'Нельзя переставить в этот слот';
    S.swapReasonMsg = { class_name: dstCtx.class_name, day: dstCtx.day, slot: dstCtx.slot, reason };
    toast(reason);
    render();
  }
});

document.addEventListener('touchcancel', () => { _cleanupTouchDrag(); });

document.querySelectorAll('#nav button').forEach(btn => {
  btn.addEventListener('click', async () => {
    haptic();
    document.querySelectorAll('#nav button').forEach(b => b.classList.remove('on'));
    btn.classList.add('on');
    S.tab = btn.dataset.tab;
    S.history = [];
    S.selectedSchoolCell = null;
    S.showTeacherPicker = false;
    S.absentDropdownOpen = false;
    try {
      if (S.tab === 'sched') await loadCurrentSchedule();
      else if (S.tab === 'bells') await loadBells();
      else if (S.tab === 'subs') {
        await Promise.all([loadSubs(), S.bellsData ? Promise.resolve() : loadBells().catch(() => null)]);
      } else {
        await loadBootstrap();
        await loadYear();
        if (S.tab === 'admin' && S.yearTab === 'curriculum' && !S.ktpLoaded) {
          await loadKtpData(S.ktpClass, S.ktpSubject).catch(() => null);
        }
      }
      render();
    } catch (e) {
      toast(e.message);
    }
  });
});

if (tg && tg.BackButton) {
  try { tg.BackButton.onClick(goBack); } catch (_) {}
}
if (tg && tg.SettingsButton) {
  try {
    tg.SettingsButton.show();
    tg.SettingsButton.onClick(() => { openFeedbackSheet(); });
  } catch (_) {}
}

const COP_HMAO_URL = 'https://cop.admhmao.ru/';
document.getElementById('copOpenBtn')?.addEventListener('click', () => {
  haptic();
  if (tg && typeof tg.openLink === 'function') {
    try { tg.openLink(COP_HMAO_URL); return; } catch (_) {}
  }
  window.open(COP_HMAO_URL, '_blank', 'noopener,noreferrer');
});

document.getElementById('feedbackOpenBtn')?.addEventListener('click', () => { openFeedbackSheet(); });

const fbOverlay = document.getElementById('feedbackOverlay');
if (fbOverlay) {
  fbOverlay.addEventListener('click', async ev => {
    if (ev.target === fbOverlay || ev.target.closest('#feedbackCloseBtn')) {
      closeFeedbackSheet();
      return;
    }
    const b = ev.target.closest('[data-fb-tab],[data-fb-cat],[data-fb-prio],[data-fb-status],[data-view-fb-photo],[data-action="sendFeedbackMd"],[data-action="removeFbPhoto"]');
    if (!b) return;
    haptic();
    const d = b.dataset;
    try {
      if (d.fbTab) {
        S.feedbackTab = d.fbTab;
        if (S.feedbackTab === 'list') await loadFeedbackItems();
        renderFeedbackSheet();
      } else if (d.fbCat) {
        _syncFbDraftInputs();
        S.feedbackCat = d.fbCat;
        renderFeedbackSheet();
      } else if (d.fbPrio) {
        _syncFbDraftInputs();
        S.feedbackPrio = d.fbPrio;
        renderFeedbackSheet();
      } else if (d.fbStatus) {
        await api('/api/admin/feedback/status', {
          method: 'POST',
          body: JSON.stringify({ id: Number(d.fbId), status: d.fbStatus }),
        });
        await loadFeedbackItems();
        renderFeedbackSheet();
      } else if (d.action === 'removeFbPhoto') {
        _syncFbDraftInputs();
        if (S.fbPhotoPreviewUrl && typeof URL !== 'undefined' && typeof URL.revokeObjectURL === 'function') {
          try { URL.revokeObjectURL(S.fbPhotoPreviewUrl); } catch (_) {}
        }
        S.fbPhotoFile = null;
        S.fbPhotoPreviewUrl = '';
        renderFeedbackSheet();
      } else if (d.viewFbPhoto) {
        const headers = { 'X-Pinggy-No-Screen': '1' };
        if (tg && tg.initData) headers['X-Telegram-Init-Data'] = tg.initData;
        const res = await fetch(`/api/feedback/${encodeURIComponent(d.viewFbPhoto)}/photo`, { headers });
        if (!res.ok) throw new Error(`Не удалось загрузить фото (HTTP ${res.status})`);
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        openActionSheet(`
          <div class="sheet-hdr">
            <span class="sheet-title">🖼 Скриншот к заметке #${E(d.viewFbPhoto)}</span>
            <button type="button" class="sheet-close" id="actionCloseBtn" aria-label="Закрыть">✕</button>
          </div>
          <div style="text-align:center"><img src="${E(url)}" alt="Фото заметки" style="max-width:100%;max-height:68vh;border-radius:10px" /></div>
        `);
      } else if (d.action === 'sendFeedbackMd') {
        const res = await api('/api/admin/feedback/send-to-chat', { method: 'POST', body: '{}' });
        toast(`✅ Отправлено в чат (${res.count} шт.)`);
      }
    } catch (e) {
      toast(e.message);
    }
  });

  fbOverlay.addEventListener('reset', ev => {
    if (ev.target.id !== 'feedbackForm') return;
    S.fbSubmitting = false;
    const btn = ev.target.querySelector('button[type="submit"]');
    if (btn) {
      btn.disabled = false;
      btn.textContent = 'Сохранить заметку';
    }
  });

  fbOverlay.addEventListener('submit', async ev => {
    if (ev.target.id !== 'feedbackForm') return;
    ev.preventDefault();
    if (S.fbSubmitting) return;
    const form = ev.target;
    const title = (document.getElementById('fbTitleInput')?.value || '').trim();
    const details = (document.getElementById('fbDetailsInput')?.value || '').trim();
    const ctx = (document.getElementById('fbCtxInput')?.value || '').trim();
    if (!title) { toast('Напишите, что добавить или поправить'); return; }
    const submitBtn = form.querySelector('button[type="submit"]');
    S.fbSubmitting = true;
    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.textContent = 'Сохраняем...';
    }
    try {
      if (S.fbPhotoFile) {
        const fd = new FormData();
        fd.append('category', S.feedbackCat);
        fd.append('priority', S.feedbackPrio);
        fd.append('screen_context', ctx);
        fd.append('title', title);
        fd.append('details', details);
        fd.append('photo', S.fbPhotoFile);
        const headers = { 'X-Pinggy-No-Screen': '1' };
        if (tg && tg.initData) headers['X-Telegram-Init-Data'] = tg.initData;
        const resp = await fetch('/api/feedback', { method: 'POST', headers, body: fd });
        const respData = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(respData.error || `HTTP ${resp.status}`);
        if (S.fbPhotoPreviewUrl && typeof URL !== 'undefined' && typeof URL.revokeObjectURL === 'function') {
          try { URL.revokeObjectURL(S.fbPhotoPreviewUrl); } catch (_) {}
        }
        S.fbPhotoFile = null;
        S.fbPhotoPreviewUrl = '';
      } else {
        await api('/api/feedback', {
          method: 'POST',
          body: JSON.stringify({
            category: S.feedbackCat,
            priority: S.feedbackPrio,
            screen_context: ctx,
            title,
            details,
          }),
        });
      }
      toast('✅ Заметка сохранена');
      S.fbDraftTitle = '';
      S.fbDraftDetails = '';
      S.feedbackTab = 'list';
      await loadFeedbackItems();
      renderFeedbackSheet();
    } catch (e) {
      toast(e.message);
    } finally {
      S.fbSubmitting = false;
      const curForm = document.getElementById('feedbackForm');
      const curBtn = curForm ? curForm.querySelector('button[type="submit"]') : null;
      if (curBtn) {
        curBtn.disabled = false;
        curBtn.textContent = 'Сохранить заметку';
      }
    }
  });

  fbOverlay.addEventListener('change', ev => {
    if (ev.target.id !== 'fbPhotoInput') return;
    _syncFbDraftInputs();
    const f = ev.target.files && ev.target.files[0];
    if (!f) return;
    if (f.size > 5 * 1024 * 1024) {
      toast('Размер фото должен быть не больше 5 МБ');
      ev.target.value = '';
      return;
    }
    if (S.fbPhotoPreviewUrl && typeof URL !== 'undefined' && typeof URL.revokeObjectURL === 'function') {
      try { URL.revokeObjectURL(S.fbPhotoPreviewUrl); } catch (_) {}
    }
    S.fbPhotoFile = f;
    S.fbPhotoPreviewUrl = (typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function') ? URL.createObjectURL(f) : '';
    renderFeedbackSheet();
  });
}

const actionOv = typeof ensureActionOverlay === 'function' ? ensureActionOverlay() : document.getElementById('actionOverlay');
if (actionOv) {
  actionOv.addEventListener('click', async ev => {
    if (ev.target === actionOv || ev.target.closest('#actionCloseBtn') || ev.target.closest('[data-action="closeActionSheet"]')) {
      closeActionSheet();
      return;
    }
    const b = ev.target.closest('[data-fr-scope],[data-fr-group],[data-apply-free-room],[data-jump-room-sched],[data-ft-scope],[data-ft-group],[data-apply-free-teacher],[data-jump-teacher-sched],[data-lq-scope],[data-lq-tab],[data-lq-group],[data-lq-exec-swap],[data-lq-apply-teacher],[data-lq-apply-room],[data-action]');
    if (!b) return;
    haptic();
    const d = b.dataset;
    try {
      if (d.frScope) {
        if (S.freeRoomCtx) {
          S.freeRoomCtx.scope = d.frScope;
          await loadAndRenderFreeRoomsSheet();
        }
      } else if (d.frGroup) {
        if (S.freeRoomCtx) {
          S.freeRoomCtx.group = parseInt(d.frGroup, 10) === 2 ? 2 : 1;
          await loadAndRenderFreeRoomsSheet();
        }
      } else if (d.applyFreeRoom) {
        const c = S.freeRoomCtx;
        if (!c) return;
        const newRoom = d.applyFreeRoom;
        const scope = c.scope || (c.date ? 'day' : 'master');
        const body = {
          scope,
          class_name: c.class_name,
          global_slot: Number(c.slot),
        };
        if (scope === 'day') body.date = c.date || S.selectedDate;
        else body.day = Number(c.day);
        if (c.is_split && Number(c.group) === 2) body.new_room_2 = newRoom;
        else body.new_room_1 = newRoom;
        await api('/api/admin/schedule/change-room', {
          method: 'POST',
          body: JSON.stringify(body),
        });
        closeActionSheet();
        toast(`🏫 Кабинет изменён на ${newRoom}`);
        await loadCurrentSchedule();
        if (S.tab === 'subs' || S.dayData) await loadSubs().catch(() => null);
        render();
      } else if (d.jumpRoomSched) {
        const roomNum = d.jumpRoomSched;
        closeActionSheet();
        pushHistory();
        S.tab = 'sched';
        document.querySelectorAll('#nav button').forEach(nb => nb.classList.toggle('on', nb.dataset.tab === 'sched'));
        S.mode = 'room';
        S.query = '';
        S.selectedRoom = roomNum;
        storeSet('st_mode', 'room');
        storeSet('st_room', roomNum);
        await loadCurrentSchedule();
        render();
      } else if (d.ftScope) {
        if (S.freeTeacherCtx) {
          S.freeTeacherCtx.scope = d.ftScope;
          await loadAndRenderFreeTeachersSheet();
        }
      } else if (d.ftGroup) {
        if (S.freeTeacherCtx) {
          S.freeTeacherCtx.group = parseInt(d.ftGroup, 10) === 2 ? 2 : 1;
          await loadAndRenderFreeTeachersSheet();
        }
      } else if (d.applyFreeTeacher) {
        const c = S.freeTeacherCtx;
        if (!c) return;
        const newT = d.applyFreeTeacher;
        const scope = c.scope || (c.date ? 'day' : 'master');
        const body = { scope, class_name: c.class_name, global_slot: Number(c.slot), group: Number(c.group) || 1 };
        if (scope === 'day') body.date = c.date || S.selectedDate;
        else body.day = Number(c.day);
        if (c.is_split && Number(c.group) === 2) body.new_teacher_2 = newT;
        else body.new_teacher_1 = newT;
        await api('/api/admin/schedule/change-teacher', { method: 'POST', body: JSON.stringify(body) });
        closeActionSheet();
        toast(`👤 Учитель изменён: ${newT}`);
        await loadCurrentSchedule();
        if (S.tab === 'subs' || S.dayData) await loadSubs().catch(() => null);
        render();
      } else if (d.jumpTeacherSched) {
        const tName = d.jumpTeacherSched;
        closeActionSheet();
        pushHistory();
        S.tab = 'sched';
        document.querySelectorAll('#nav button').forEach(nb => nb.classList.toggle('on', nb.dataset.tab === 'sched'));
        S.mode = 'teacher';
        S.query = '';
        S.selectedTeacher = tName;
        storeSet('st_mode', 'teacher');
        storeSet('st_teacher', tName);
        await loadCurrentSchedule();
        render();
      } else if (d.lqScope) {
        if (S.quickLessonCtx) {
          S.quickLessonCtx.scope = d.lqScope;
          S.quickLessonSwapData = null;
          S.quickLessonTeachersData = null;
          S.quickLessonRoomsData = null;
          await loadQuickLessonData();
        }
      } else if (d.lqTab) {
        if (S.quickLessonCtx) {
          S.quickLessonTab = d.lqTab;
          await loadQuickLessonData();
        }
      } else if (d.lqGroup) {
        if (S.quickLessonCtx) {
          S.quickLessonCtx.group = parseInt(d.lqGroup, 10) === 2 ? 2 : 1;
          S.quickLessonTeachersData = null;
          S.quickLessonRoomsData = null;
          await loadQuickLessonData();
        }
      } else if (d.lqExecSwap) {
        const c = S.quickLessonCtx;
        if (!c) return;
        const scope = c.scope || (c.date ? 'day' : 'master');
        const dstDay = Number(d.day);
        const dstSlot = Number(d.slot);
        closeActionSheet();
        await _executeSwap(
          { class_name: c.class_name, day: Number(c.day), slot: Number(c.slot), scope, date: c.date || '' },
          { class_name: c.class_name, day: dstDay, slot: dstSlot, scope, date: c.date || '' }
        );
      } else if (d.lqApplyTeacher) {
        const c = S.quickLessonCtx;
        if (!c) return;
        const newT = d.lqApplyTeacher;
        const scope = c.scope || (c.date ? 'day' : 'master');
        const body = { scope, class_name: c.class_name, global_slot: Number(c.slot), group: Number(c.group) || 1 };
        if (scope === 'day') body.date = c.date || S.selectedDate;
        else body.day = Number(c.day);
        if (c.is_split && Number(c.group) === 2) body.new_teacher_2 = newT;
        else body.new_teacher_1 = newT;
        await api('/api/admin/schedule/change-teacher', { method: 'POST', body: JSON.stringify(body) });
        closeActionSheet();
        toast(`👤 Учитель изменён: ${newT}`);
        await loadCurrentSchedule();
        if (S.tab === 'subs' || S.dayData) await loadSubs().catch(() => null);
        render();
      } else if (d.lqApplyRoom) {
        const c = S.quickLessonCtx;
        if (!c) return;
        const newRoom = d.lqApplyRoom;
        const scope = c.scope || (c.date ? 'day' : 'master');
        const body = { scope, class_name: c.class_name, global_slot: Number(c.slot) };
        if (scope === 'day') body.date = c.date || S.selectedDate;
        else body.day = Number(c.day);
        if (c.is_split && Number(c.group) === 2) body.new_room_2 = newRoom;
        else body.new_room_1 = newRoom;
        await api('/api/admin/schedule/change-room', { method: 'POST', body: JSON.stringify(body) });
        closeActionSheet();
        toast(`🏫 Кабинет изменён на ${newRoom}`);
        await loadCurrentSchedule();
        if (S.tab === 'subs' || S.dayData) await loadSubs().catch(() => null);
        render();
      } else if (d.action === 'bpGenerateSlots') {
        const lMin = Number(document.getElementById('bpLessonMin')?.value || 40);
        const bMin = Number(document.getElementById('bpBreakMin')?.value || 10);
        const st1 = String(document.getElementById('bpStart')?.value || '08:00').trim();
        const st2 = String(document.getElementById('bpShift2Start')?.value || '13:10').trim();
        const inc0 = Boolean(document.getElementById('bpSlot0')?.checked);
        const generated = generateBellSlotsLocal(lMin, bMin, st1, st2, inc0);
        for (let gs = 0; gs <= 13; gs += 1) {
          const sInp = actionOv.querySelector(`[data-bp-slot-start="${gs}"]`);
          const eInp = actionOv.querySelector(`[data-bp-slot-end="${gs}"]`);
          const item = generated[gs];
          if (sInp) sInp.value = item ? item.start : '';
          if (eInp) eInp.value = item ? item.end : '';
        }
        toast('⏱ Слоты заполнены');
      } else if (d.action === 'saveBellPreset') {
        const name = String(document.getElementById('bpName')?.value || '').trim();
        const description = String(document.getElementById('bpDesc')?.value || '').trim();
        if (!name) { toast('Укажите название шаблона'); return; }
        const slots = [];
        for (let gs = 0; gs <= 13; gs += 1) {
          const sInp = actionOv.querySelector(`[data-bp-slot-start="${gs}"]`);
          const eInp = actionOv.querySelector(`[data-bp-slot-end="${gs}"]`);
          const startVal = String(sInp?.value || '').trim();
          const endVal = String(eInp?.value || '').trim();
          if (!startVal || !endVal) continue;
          const s1Raw = sInp?.dataset?.bpS1 ?? '';
          const s2Raw = sInp?.dataset?.bpS2 ?? '';
          const s1 = s1Raw !== '' ? Number(s1Raw) : (gs >= 0 && gs <= 8 ? gs : null);
          const s2 = s2Raw !== '' ? Number(s2Raw) : (gs >= 7 && gs <= 13 ? gs - 7 : null);
          const note = sInp?.dataset?.bpNote || '';
          slots.push({
            global_slot: gs,
            start: startVal,
            end: endVal,
            shift1_lesson: s1,
            shift2_lesson: s2,
            note,
          });
        }
        if (!slots.length) { toast('Заполните хотя бы один слот звонков'); return; }
        await api('/api/admin/bells/preset', {
          method: 'POST',
          body: JSON.stringify({
            id: S.bellEditPresetId || undefined,
            name,
            description,
            slots,
          }),
        });
        closeActionSheet();
        await loadBells();
        toast('✅ Шаблон звонков сохранён');
        render();
      } else if (d.action === 'saveBellDateAssign') {
        const dt = String(document.getElementById('bpAssignDate')?.value || '').trim();
        if (!dt) { toast('Выберите дату'); return; }
        await api('/api/admin/bells/date', {
          method: 'POST',
          body: JSON.stringify({ date: dt, preset_id: d.presetId }),
        });
        closeActionSheet();
        if (dt === S.selectedDate) await Promise.all([loadBells(), loadSubs().catch(() => null)]);
        toast(`📅 Звонки назначены на ${formatDdMm(dt)}`);
        render();
      } else if (d.action === 'clearBellDateAssign') {
        const dt = String(document.getElementById('bpAssignDate')?.value || '').trim();
        if (!dt) { toast('Выберите дату'); return; }
        await api('/api/admin/bells/date', {
          method: 'POST',
          body: JSON.stringify({ date: dt, preset_id: null }),
        });
        closeActionSheet();
        if (dt === S.selectedDate) await Promise.all([loadBells(), loadSubs().catch(() => null)]);
        toast(`📅 Назначение на ${formatDdMm(dt)} сброшено`);
        render();
      }
    } catch (e) {
      toast(e.message);
    }
  });
}

(async function init() {
  try {
    await loadBootstrap();
    if (S.tab === 'sched') await loadCurrentSchedule();
    else if (S.tab === 'bells') await loadBells();
    else if (S.tab === 'subs') {
      await Promise.all([loadSubs(), S.bellsData ? Promise.resolve() : loadBells().catch(() => null)]);
    } else {
      await loadYear();
      if (S.tab === 'admin' && S.yearTab === 'curriculum' && !S.ktpLoaded) {
        await loadKtpData(S.ktpClass, S.ktpSubject).catch(() => null);
      }
    }
    render();
  } catch (e) {
    appEl.innerHTML = `<div class="empty">Ошибка загрузки: ${E(e.message)}</div>`;
  }
})();
