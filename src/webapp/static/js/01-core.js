const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
if (tg) {
  try { tg.ready(); tg.expand(); } catch (_) {}
  try { tg.setHeaderColor('secondary_bg_color'); tg.setBackgroundColor('secondary_bg_color'); } catch (_) {}
}

const haptic = () => {
  try { tg && tg.HapticFeedback && tg.HapticFeedback.selectionChanged(); } catch (_) {}
};

const storeGet = k => {
  try { return window.localStorage ? window.localStorage.getItem(k) : null; } catch (_) { return null; }
};
const storeSet = (k, v) => {
  try { if (window.localStorage) window.localStorage.setItem(k, v); } catch (_) {}
};

const E = s => String(s ?? '')
  .replace(/&/g, '&amp;')
  .replace(/</g, '&lt;')
  .replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;')
  .replace(/'/g, '&#39;');
const esc = E;

function isNoReplacementNote(note) {
  const s = String(note || '').toLowerCase();
  return s.includes('без замены') || s.includes('снят') || s.includes('отсутств') || s.includes('отмен');
}

function lessonStatusBadgeHtml(l) {
  if (!l) return '';
  if (isNoReplacementNote(l.substitution_note)) {
    return `<span class="warn-pill" style="background:rgba(255,59,48,.14);color:var(--danger)">Без замены</span>`;
  }
  if (l.is_substituted) {
    return `<span class="warn-pill">Замена</span>`;
  }
  return '';
}

function lessonSubjLabel(l) {
  if (!l) return '';
  const s1 = String(l.subject || '').trim();
  const s2 = String(l.subject_2 || '').trim();
  if (s1 && s2 && s2 !== s1) return `${s1} / ${s2}`;
  return s1 || s2 || '';
}

const CHEVRON_SVG = `<span class="select-chevron"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"/></svg></span>`;
const SEARCH_SVG = `<span class="search-icon"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg></span>`;

function colorForSubject(subj) {
  const s = (subj || '').toLowerCase();
  if (s.includes('разговор') || s.includes('вд')) return '#f59e0b';
  if (s.includes('матем') || s.includes('мат(') || s.includes('алгеб') || s.includes('геомет') || s.includes('вероят')) return '#3b82f6';
  if (s.includes('рус') || s.includes('литерат')) return '#ec4899';
  if (s.includes('ин.яз') || s.includes('англ')) return '#8b5cf6';
  if (s.includes('истор') || s.includes('обществ')) return '#a855f7';
  if (s.includes('физик') || s.includes('хим') || s.includes('биолог') || s.includes('географ')) return '#10b981';
  if (s.includes('информ') || s.includes('программ')) return '#06b6d4';
  if (s.includes('ф/к') || s.includes('физкульт') || s.includes('труд') || s.includes('обзр') || s.includes('музык') || s.includes('изо')) return '#f97316';
  return '#64748b';
}

function splitTimeRange(str) {
  const parts = String(str || '').split(/[–—-]/).map(x => x.trim());
  if (parts.length >= 2) return [parts[0], parts[1]];
  return [str || '', ''];
}

function parseMinutes(hhmm) {
  const m = String(hhmm || '').match(/^(\d{1,2}):(\d{2})$/);
  return m ? (parseInt(m[1], 10) * 60 + parseInt(m[2], 10)) : null;
}

function lessonTimeState(timeStr, dayIdx) {
  const now = new Date();
  const realDay = (now.getDay() + 6) % 7;
  if (dayIdx !== realDay || realDay > 4) return '';
  const [st, en] = splitTimeRange(timeStr);
  const sMin = parseMinutes(st);
  const eMin = parseMinutes(en);
  if (sMin === null || eMin === null) return '';
  const curMin = now.getHours() * 60 + now.getMinutes();
  if (curMin >= sMin && curMin < eMin) return 'now';
  if (curMin >= eMin) return 'past';
  return '';
}

const realTodayIdx = (() => {
  const d = (new Date().getDay() + 6) % 7;
  return d <= 4 ? d : -1;
})();

const S = {
  tab: 'sched',
  boot: null,
  mode: 'class',
  query: '',
  selectedClass: '',
  selectedTeacher: '',
  selectedRoom: '',
  selectedDay: Math.min(4, Math.max(0, (new Date().getDay() + 6) % 7)),
  selectedDate: '',
  schedData: null,
  schoolShift: 1,
  schoolGrade: 0,
  schoolDay: Math.min(4, Math.max(0, (new Date().getDay() + 6) % 7)),
  schoolShowTeachers: true,
  schoolData: null,
  selectedSchoolCell: null,
  history: [],
  expandedIdx: -1,
  bellsTab: 's1',
  canteenShift: 1,
  bellsData: null,
  subsData: null,
  subsShift: 0,
  daySubTab: 'subs', // subs | current | list | swap
  dayData: null,
  lastDayBuild: null,
  dayPickMode: 'absent', // absent | forbidden | manual
  forbiddenTeachers: [],
  cancelSlots: [], // [{class_name, global_slot, subject, local_slot}]
  pinnedSubstitutes: [], // [{class_name, global_slot, group, teacher, subject, local_slot}]
  manualTeacher: '',
  manualGroup: 1,
  currentDayShift: 0,
  currentDayQuery: '',
  selectedDayClasses: [],
  selectedDaySlots: [], // [{class_name, global_slot, group}]
  dayCandidates: null,
  selectedCandidate: null,
  swapClass: '',
  swapSlots: [], // [global_slot_a, global_slot_b]
  showTeacherPicker: false,
  absentDropdownOpen: false,
  absentQuery: '',
  yearData: null,
  yearTab: 'wizard', // wizard | classes | rooms | teachers | curriculum | excel | solve
  yearQuery: '',
  yearEditObj: null,
  yearPreview: null,
  plannedAbsences: [],
  rulesImportResult: null,
  preserveDays: true,
  solvingNow: false,
  editMode: false,
  swapSource: null,
  swapTargets: null,
  swapReasonMsg: null,
  swapHelpOpen: false,
  freeRoomCtx: null,
  freeTeacherCtx: null,
  quickLessonCtx: null,
  quickLessonTab: 'swap',
  quickLessonSwapData: null,
  quickLessonTeachersData: null,
  quickLessonRoomsData: null,
  actionOpen: false,
  yearDraft: null,
  yearDraftClass: '',
  calOpen: false,
  calYear: 2026,
  calMonth: 12,
  bellEditPreset: null,
  ktpOpen: false,
  ktpSummary: [],
  ktpClass: '',
  ktpSubject: '',
  ktpStart: '2026-09-01',
  ktpEnd: '2027-05-26',
  ktpData: null,
  ktpText: '',
  feedbackOpen: false,
  feedbackTab: 'new', // new | list
  feedbackCat: 'feature',
  feedbackPrio: 'normal',
  feedbackCtx: '',
  feedbackItems: [],
  fbSubmitting: false,
  fbPhotoFile: null,
  fbPhotoPreviewUrl: '',
  fbDraftTitle: '',
  fbDraftDetails: '',
};

function isAdminUser() {
  return Boolean(S.boot && (S.boot.is_admin || (S.boot.user && S.boot.user.is_admin)));
}

function syncCalCursorFromDate(iso) {
  const m = String(iso || '').trim().match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) return;
  const y = parseInt(m[1], 10);
  const mo = parseInt(m[2], 10);
  if (Number.isFinite(y) && mo >= 1 && mo <= 12) {
    S.calYear = y;
    S.calMonth = mo;
  }
}

function clearSwapSelection() {
  S.swapSource = null;
  S.swapTargets = null;
  S.swapReasonMsg = null;
}

function resetDayBuilderState() {
  S.forbiddenTeachers = [];
  S.cancelSlots = [];
  S.pinnedSubstitutes = [];
  S.lastDayBuild = null;
  S.selectedDayClasses = [];
  S.selectedDaySlots = [];
  S.dayCandidates = null;
  S.selectedCandidate = null;
}

function toast(msg) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.display = 'block';
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { el.style.display = 'none'; }, 2200);
}

async function api(path, opts = {}) {
  const headers = Object.assign({ 'X-Pinggy-No-Screen': '1' }, opts.headers || {});
  if (tg && tg.initData) headers['X-Telegram-Init-Data'] = tg.initData;
  if (opts.body && !headers['Content-Type']) headers['Content-Type'] = 'application/json';
  const res = await fetch(path, Object.assign({}, opts, { headers }));
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
  return data;
}

async function loadBootstrap() {
  S.boot = await api('/api/bootstrap');
  const u = S.boot.user || {};
  const badge = document.getElementById('userBadge');
  if (u.is_admin) badge.textContent = 'Админ';
  else if (u.role === 'teacher' && u.teacher_name) badge.textContent = u.teacher_name;
  else if (u.class_name) badge.textContent = u.class_name;
  else badge.textContent = 'Просмотр';

  const navSubs = document.querySelector('#nav button[data-tab="subs"] span');
  const navAdmin = document.querySelector('#nav button[data-tab="admin"] span');
  if (navSubs) navSubs.textContent = u.is_admin ? 'На день' : 'Замены';
  if (navAdmin) navAdmin.textContent = u.is_admin ? 'На год' : 'Панель';

  const urlParams = (() => {
    try { return new URLSearchParams(window.location.search); } catch (_) { return null; }
  })();
  const urlDate = urlParams ? (urlParams.get('date') || '').trim() : '';
  const urlTab = urlParams ? (urlParams.get('tab') || '').trim() : '';
  const urlMode = urlParams ? (urlParams.get('mode') || '').trim() : '';

  if (urlDate) S.selectedDate = urlDate;
  else if (!S.selectedDate && S.boot.dates.length) S.selectedDate = S.boot.dates[0];
  syncCalCursorFromDate(S.selectedDate);

  const savedClass = storeGet('st_class');
  const savedTeacher = storeGet('st_teacher');
  const savedRoom = storeGet('st_room');
  const savedMode = storeGet('st_mode');

  if (!S.selectedClass) {
    if (savedClass && S.boot.classes.some(c => c.name === savedClass)) {
      S.selectedClass = savedClass;
    } else if (u.class_name && S.boot.classes.some(c => c.name === u.class_name)) {
      S.selectedClass = u.class_name;
    } else if (S.boot.classes[0]) {
      S.selectedClass = S.boot.classes[0].name;
    }
  }

  if (!S.selectedTeacher) {
    if (u.teacher_name && S.boot.teachers.some(t => t.name === u.teacher_name)) {
      S.selectedTeacher = u.teacher_name;
    } else if (savedTeacher && S.boot.teachers.some(t => t.name === savedTeacher)) {
      S.selectedTeacher = savedTeacher;
    } else if (S.boot.teachers[0]) {
      S.selectedTeacher = S.boot.teachers[0].name;
    }
  }

  if (!S.selectedRoom) {
    if (savedRoom && S.boot.rooms.some(r => r.number === savedRoom)) {
      S.selectedRoom = savedRoom;
    } else if (S.boot.rooms[0]) {
      S.selectedRoom = S.boot.rooms[0].number;
    }
  }

  if (urlMode === 'school') {
    S.mode = 'school';
  } else if (savedMode && ['class', 'teacher', 'room', 'school'].includes(savedMode)) {
    S.mode = savedMode;
  } else if (u.role === 'teacher' && u.teacher_name) {
    S.mode = 'teacher';
  }
  if (urlTab && ['sched', 'bells', 'subs', 'admin'].includes(urlTab)) {
    S.tab = urlTab;
    document.querySelectorAll('#nav button').forEach(b => b.classList.toggle('on', b.dataset.tab === S.tab));
  }
}

async function loadCurrentSchedule() {
  S.expandedIdx = -1;
  S.selectedSchoolCell = null;
  if (S.mode !== 'class' && (Number(S.selectedDay) < 0 || Number(S.selectedDay) > 4 || !Number.isFinite(Number(S.selectedDay)))) {
    S.selectedDay = realTodayIdx >= 0 ? realTodayIdx : 0;
  }
  clearSwapSelection();
  if (S.mode === 'school') {
    S.schoolData = await api(
      `/api/schedule/school?shift=${S.schoolShift}&grade=${S.schoolGrade}&day=${S.schoolDay}&date=${encodeURIComponent(S.selectedDate)}`
    );
  } else if (S.mode === 'class' && S.selectedClass) {
    S.schedData = await api(`/api/schedule/class?name=${encodeURIComponent(S.selectedClass)}&date=${encodeURIComponent(S.selectedDate)}`);
  } else if (S.mode === 'teacher' && S.selectedTeacher) {
    S.schedData = await api(`/api/schedule/teacher?name=${encodeURIComponent(S.selectedTeacher)}&date=${encodeURIComponent(S.selectedDate)}`);
  } else if (S.mode === 'room' && S.selectedRoom) {
    S.schedData = await api(`/api/schedule/room?number=${encodeURIComponent(S.selectedRoom)}&day=${S.selectedDay}`);
  } else {
    S.schedData = null;
  }
}

async function loadBells() {
  S.bellsData = await api(`/api/bells?date=${encodeURIComponent(S.selectedDate)}`);
  if (S.bellsData.shortened && S.bellsTab === 's1') S.bellsTab = 'short';
}

async function loadSubs() {
  S.subsData = await api(`/api/substitutions?date=${encodeURIComponent(S.selectedDate)}`);
  if (S.boot && S.boot.user && S.boot.user.is_admin) {
    S.dayData = await api(`/api/admin/day?date=${encodeURIComponent(S.selectedDate)}`).catch(() => null);
    if (!S.swapClass && S.boot.classes.length) S.swapClass = S.boot.classes[0].name;
  }
}

async function loadYear() {
  if (S.boot && S.boot.user && S.boot.user.is_admin) {
    const [yd, pa] = await Promise.all([
      api('/api/admin/year'),
      api('/api/admin/teacher-absences').catch(() => ({ items: [] })),
    ]);
    S.yearData = yd;
    S.plannedAbsences = Array.isArray(pa && pa.items) ? pa.items : [];
  }
}

