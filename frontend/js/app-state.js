/* Frontend application state, sessionStorage credential helpers, UI preferences, and editorial formatting. */
window.ICS = window.ICS || {};
window.ICS.appState = (() => {
  const _LS = "ics_";
  const _legacyIdbName = "ics_cache_v2";
  const _subscriptionCacheKey = (owner, repo) => _LS + "lastSubscribed:" +
    encodeURIComponent(String(owner).toLowerCase() + "/" + String(repo).toLowerCase());

  const loadCreds = () => { try { return JSON.parse(sessionStorage.getItem(_LS + "creds")); } catch { return null; } };
  const saveCreds = (c) => sessionStorage.setItem(_LS + "creds", JSON.stringify(c));
  const loadSettings = () => { try { return JSON.parse(localStorage.getItem(_LS + "settings")) || {}; } catch { return {}; } };
  const saveSettings = (s) => localStorage.setItem(_LS + "settings", JSON.stringify(s));

  function purgeLegacyPersistentSecrets() {
    try {
      localStorage.removeItem(_LS + "creds");
      localStorage.removeItem(_LS + "indexSha");
      localStorage.removeItem(_LS + "lastSubscribed");
    } catch (e) {}
    try { indexedDB.deleteDatabase(_legacyIdbName); } catch (e) {}
  }

  function clearAllCredentials() {
    sessionStorage.removeItem(_LS + "creds");
    localStorage.removeItem(_LS + "creds");
    localStorage.removeItem(_LS + "settings");
    localStorage.removeItem(_LS + "lastSubscribed");
    sessionStorage.removeItem(_LS + "lastSubscribed");
    for (const key of Object.keys(sessionStorage)) {
      if (key.startsWith(_LS + "lastSubscribed:")) sessionStorage.removeItem(key);
    }
    try { indexedDB.deleteDatabase(_legacyIdbName); } catch (e) {}
  }

  function savedSubscriptionIds(owner, repo) {
    try {
      const cached = JSON.parse(sessionStorage.getItem(_subscriptionCacheKey(owner, repo)) || "null");
      if (Array.isArray(cached) && cached.every(id =>
        (typeof id === "string" || Number.isSafeInteger(id)) && /^[A-Za-z0-9._:-]+$/.test(String(id)))) {
        return cached.map(String);
      }
    } catch {}
    const canonical = ICS.db.getMeta("subscribed_course_ids");
    const raw = canonical == null ? (ICS.db.getMeta("course_ids") || "") : canonical;
    return raw.split(",").map(id => id.trim()).filter(Boolean);
  }

  function cacheSubscriptionIds(owner, repo, ids) {
    try {
      sessionStorage.setItem(_subscriptionCacheKey(owner, repo), JSON.stringify(ids));
    } catch {}
  }

  const loadStarred = () => {
    try { return new Set(JSON.parse(localStorage.getItem(_LS + "starred")) || []); }
    catch { return new Set(); }
  };
  const saveStarred = (set) => localStorage.setItem(_LS + "starred", JSON.stringify(Array.from(set)));

  const VALID_SCALES = [0.92, 1, 1.1, 1.22];
  const VALID_ACCENTS = ["clay", "things", "linear", "perplexity", "bear", "graphite"];
  const ACCENT_OPTIONS = [
    { id: "clay",       label: "赤陶",   light: "#b5532a", dark: "#e8935f" },
    { id: "things",     label: "晴蓝",   light: "#2f6cb0", dark: "#73aae8" },
    { id: "linear",     label: "极光靛", light: "#5e6ad2", dark: "#909bf5" },
    { id: "perplexity", label: "青岚",   light: "#1e7a78", dark: "#5ec4c0" },
    { id: "bear",       label: "绯红",   light: "#b54446", dark: "#e48082" },
    { id: "graphite",   label: "石墨",   light: "#44413c", dark: "#c8c2b6" },
  ];

  const loadUiPrefs = () => {
    try { return JSON.parse(localStorage.getItem(_LS + "ui")) || {}; }
    catch { return {}; }
  };
  const saveUiPrefs = (prefs) => {
    try { localStorage.setItem(_LS + "ui", JSON.stringify(prefs)); } catch {}
  };

  function applyThemeToDocument(mode) {
    if (typeof document === "undefined" || !document.documentElement) return;
    if (mode === "light" || mode === "dark") {
      document.documentElement.dataset.theme = mode;
    } else {
      delete document.documentElement.dataset.theme;
    }
  }

  function applyAccentToDocument(name) {
    if (typeof document === "undefined" || !document.documentElement) return;
    const next = VALID_ACCENTS.includes(name) ? name : "clay";
    if (next === "clay") delete document.documentElement.dataset.accent;
    else document.documentElement.dataset.accent = next;
  }

  function applyScaleToDocument(scale) {
    if (typeof document === "undefined" || !document.documentElement) return;
    const numeric = VALID_SCALES.includes(Number(scale)) ? Number(scale) : 1;
    document.documentElement.style.setProperty("--scale", String(numeric));
  }

  /* Apply saved theme, accent & font scale immediately before Alpine removes x-cloak. */
  (function _initSavedAppearance() {
    const prefs = loadUiPrefs();
    if (prefs.theme === "light" || prefs.theme === "dark") applyThemeToDocument(prefs.theme);
    if (prefs.accent) applyAccentToDocument(prefs.accent);
    if (prefs.scale) applyScaleToDocument(prefs.scale);
  })();

  const COURSE_TINTS = ["#5c8cd9", "#5cad9e", "#d68c5c", "#9e80d1", "#cc7385", "#8ca866"];
  function courseTint(courseId) {
    const raw = String(courseId == null ? "" : courseId);
    let num = parseInt(raw, 10);
    if (!Number.isFinite(num)) {
      num = 0;
      for (let i = 0; i < raw.length; i++) num = (num * 31 + raw.charCodeAt(i)) | 0;
    }
    return COURSE_TINTS[Math.abs(num) % COURSE_TINTS.length];
  }

  const WEEKDAYS = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];
  function extractIsoDate(lec) {
    if (!lec) return "";
    const candidates = [lec.date, lec.sub_title];
    for (let i = 0; i < candidates.length; i++) {
      const m = String(candidates[i] || "").match(/(\d{4})-(\d{1,2})-(\d{1,2})/);
      if (m) return m[1] + "-" + String(m[2]).padStart(2, "0") + "-" + String(m[3]).padStart(2, "0");
    }
    return "";
  }
  function weekdayFromIso(iso) {
    if (!iso) return "";
    const d = new Date(iso + "T12:00:00");
    return isNaN(d.getTime()) ? "" : WEEKDAYS[d.getDay()];
  }
  function chineseDate(iso) {
    const p = String(iso || "").split("-");
    return p.length === 3 ? Number(p[1]) + " 月 " + Number(p[2]) + " 日" : String(iso || "");
  }
  function lectureSessionLabel(lec) {
    if (!lec) return "";
    const raw = String(lec.sub_title || "").trim();
    const iso = extractIsoDate(lec);
    if (!iso) return raw;
    return raw.replace(new RegExp("^\\s*" + iso.replace(/-/g, "-0?") + "\\s*"), "").trim();
  }
  function relativeTime(iso) {
    if (!iso) return "";
    const d = Date.now() - new Date(iso).getTime();
    const m = Math.floor(d / 60000);
    if (m < 1) return "刚刚";
    if (m < 60) return m + " 分钟前";
    const h = Math.floor(m / 60);
    if (h < 24) return h + " 小时前";
    const days = Math.floor(h / 24);
    if (days < 30) return days + " 天前";
    return new Date(iso).toLocaleDateString();
  }
  function highlightSnippet(text, query, radius) {
    radius = radius || 60;
    if (!text || !query) return "";
    const plain = ICS.render.plainSnippet(text, 99999);
    const idx = plain.toLowerCase().indexOf(query.toLowerCase());
    if (idx === -1) {
      return ICS.render.sanitizeHighlight(
        ICS.render.escapeHtmlText(plain.slice(0, 120) + "..."),
        plain.slice(0, 120) + "...",
      );
    }
    const s = Math.max(0, idx - radius);
    const e = Math.min(plain.length, idx + query.length + radius);
    const snip = (s > 0 ? "..." : "") + plain.slice(s, e) + (e < plain.length ? "..." : "");
    const re = new RegExp("(" + query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + ")", "gi");
    let html = "", offset = 0;
    for (const match of snip.matchAll(re)) {
      html += ICS.render.escapeHtmlText(snip.slice(offset, match.index));
      html += "<mark>" + ICS.render.escapeHtmlText(match[0]) + "</mark>";
      offset = match.index + match[0].length;
    }
    html += ICS.render.escapeHtmlText(snip.slice(offset));
    return ICS.render.sanitizeHighlight(html, snip);
  }
  function formatTimestamp(seconds) {
    const sec = Math.max(0, Math.floor(seconds || 0));
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    const s = sec % 60;
    const pad = n => String(n).padStart(2, "0");
    return h > 0 ? pad(h) + ":" + pad(m) + ":" + pad(s) : pad(m) + ":" + pad(s);
  }

  const freshSession = () => ({
    marksDirty: false, marksEditable: false, marksBusy: false, marksError: false, marksMessage: "", includeMarks: false,
    syncStatus: { notes: null, annotations: null, titles: null },
    notesUpdated: false, checkFailed: false,
    readingFocus: false, managingCourses: false, useOffline: false, offline: false, snapshotTime: "",
    readingScope: "", lastLecture: null, term: "", summaryOpen: false, annotationsHidden: false,
    returnPoint: null, _searchTarget: null,
    view: "loading", error: null, loadingMsg: "",
    toast: null, toastType: "success",
    courses: [], lectures: [],
    currentCourse: null, currentLecture: null,
    currentPptPages: [],
    detailView: "summary",
    searchQuery: "", searchResults: [],
    searchCourseFilterQuery: "", searchSelectedCourseIds: [],
    searchCourseOpen: false,
    searchPage: 1, searchHasMore: false,
    searchDomains: { summary: true, transcript: true, ocr: true },
    cacheEnabled: ICS.cipherCache?.enabled() ?? false,
    setup: { token: "", dbkey: "" },
    setupError: "", setupTesting: false,
    settingsForm: {}, showSecrets: {},
    exportDialogOpen: false, exportSelection: {}, exportingPdf: false, downloadingPdfs: false, pdfDownloadProgress: "",
    deleteDialogOpen: false, deleteSelection: {}, deletingCourses: false,
    courseDeleteTarget: null, courseDeleteBusy: false, courseDeleteError: "",
    courseDeleteRequested: [], courseDeleteTrigger: null,
    _history: [], _historyIndex: 0, _historySession: "",
    allCoursesTerms: [],
    subsTerms: [], subsDepts: [], deptSearchQuery: "",
    subsSearchTitle: "", subsSearchTeacher: "",
    subsTermOpen: false, subsDeptOpen: false,
    subscribedIds: [], singleRunIds: [],
    subsSelLeft: [], subsSelMiddle: [], subsSelRight: [],
    subsFiltered: [], subsFilteredTotal: 0,
    subsLimit: 200,
    _subsSubscribedCache: [], _subsSingleRunCache: [], _subsDeptCache: [],
    _subsFilterTimer: null, _deptFilterTimer: null,
    subsSaving: false, subsError: "",
    singleRunTriggering: false,
    singleRunUseOfficial: true,
    sidebarExpandedCourses: {}, sidebarLecturesMap: {},
    _readerPositions: new Map(),
    draggingCourse: null, courseDropTarget: null, hasManualOrder: false,
  });

  function wideReader() { return window.innerWidth >= 960; }

  function initialUiState() {
    const prefs = loadUiPrefs();
    const wide = wideReader();
    const t = prefs.theme;
    const a = prefs.accent;
    const s = Number(prefs.scale);
    return {
      shellReady: false, shellError: false,
      repoOwner: "",
      repoName: "",
      dataBranch: "data",
      starred: loadStarred(),
      themeMode: (t === "light" || t === "dark") ? t : "system",
      accentMode: VALID_ACCENTS.includes(a) ? a : "clay",
      accentOptions: ACCENT_OPTIONS,
      appearanceMenuOpen: false,
      tocDrawerActive: false,
      tocDrawerOpen: false,
      systemDark: typeof window !== "undefined" && typeof window.matchMedia === "function"
        ? window.matchMedia("(prefers-color-scheme: dark)").matches
        : false,
      readerScale: VALID_SCALES.includes(s) ? s : 1,
      fontMenuOpen: false,
      isWideDesktop: wide,
      sidebarOpen: wide ? (typeof prefs.sidebarOpen === "boolean" ? prefs.sidebarOpen : true) : false,
      _reader: null,
      _appListenersBound: false,
    };
  }

  return {
    wideReader,
    LS_PREFIX: _LS,
    VALID_SCALES,
    VALID_ACCENTS,
    loadCreds,
    saveCreds,
    loadSettings,
    saveSettings,
    purgeLegacyPersistentSecrets,
    clearAllCredentials,
    savedSubscriptionIds,
    cacheSubscriptionIds,
    loadStarred,
    saveStarred,
    loadUiPrefs,
    saveUiPrefs,
    applyThemeToDocument,
    applyAccentToDocument,
    applyScaleToDocument,
    courseTint,
    extractIsoDate,
    weekdayFromIso,
    chineseDate,
    lectureSessionLabel,
    relativeTime,
    highlightSnippet,
    formatTimestamp,
    freshSession,
    initialUiState,
  };
})();

if (typeof window !== "undefined") {
  window._highlightSnippet = window.ICS.appState.highlightSnippet;
}
