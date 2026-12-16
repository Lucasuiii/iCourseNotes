/**
 * Alpine.js app — all state, routing, and view logic for the iCourse frontend.
 * References ICS.crypto, ICS.github, ICS.db, ICS.render globals.
 */

/* ── Gzip helpers (Compression Streams API) ── */
async function _gunzip(compressedBytes) {
  var ds = new DecompressionStream("gzip");
  var writer = ds.writable.getWriter();
  writer.write(compressedBytes);
  writer.close();
  var chunks = [];
  var reader = ds.readable.getReader();
  while (true) {
    var r = await reader.read();
    if (r.done) break;
    chunks.push(r.value);
  }
  var total = chunks.reduce(function(s, c) { return s + c.length; }, 0);
  var result = new Uint8Array(total);
  var offset = 0;
  for (var i = 0; i < chunks.length; i++) {
    result.set(chunks[i], offset);
    offset += chunks[i].length;
  }
  return result;
}

var _legacyIdbName = "ics_cache_v2";

/* ── Credential helpers (sessionStorage only) ── */
const _LS = "ics_";
const _subscriptionCacheKey = (owner, repo) => _LS + "lastSubscribed:" +
  encodeURIComponent(String(owner).toLowerCase() + "/" + String(repo).toLowerCase());
const _loadCreds = () => { try { return JSON.parse(sessionStorage.getItem(_LS + "creds")); } catch { return null; } };
const _saveCreds = (c) => sessionStorage.setItem(_LS + "creds", JSON.stringify(c));
const _loadSettings = () => { try { return JSON.parse(localStorage.getItem(_LS + "settings")) || {}; } catch { return {}; } };
const _saveSettings = (s) => localStorage.setItem(_LS + "settings", JSON.stringify(s));

function _purgeLegacyPersistentSecrets() {
  try {
    localStorage.removeItem(_LS + "creds");
    localStorage.removeItem(_LS + "indexSha");
    localStorage.removeItem(_LS + "lastSubscribed");
  } catch (e) {}
  try { indexedDB.deleteDatabase(_legacyIdbName); } catch (e) {}
}

function _savedSubscriptionIds(owner, repo) {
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
/* Starred-course IDs are per-browser (localStorage). The school side
   doesn't need to know; the user just wants their favorites pinned to
   the top of their own view. */
const _loadStarred = () => {
  try { return new Set(JSON.parse(localStorage.getItem(_LS + "starred")) || []); }
  catch { return new Set(); }
};
const _saveStarred = (set) => localStorage.setItem(
  _LS + "starred", JSON.stringify(Array.from(set))
);

/* Non-secret reader display preferences (theme, accent, font scale, sidebar state). */
const _VALID_SCALES = [0.92, 1, 1.1, 1.22];
const _VALID_ACCENTS = ["clay", "things", "linear", "perplexity", "bear", "graphite"];
const _ACCENT_OPTIONS = [
  { id: "clay",       label: "赤陶",   light: "#b5532a", dark: "#e8935f" },
  { id: "things",     label: "晴蓝",   light: "#2f6cb0", dark: "#73aae8" },
  { id: "linear",     label: "极光靛", light: "#5e6ad2", dark: "#909bf5" },
  { id: "perplexity", label: "青岚",   light: "#1e7a78", dark: "#5ec4c0" },
  { id: "bear",       label: "绯红",   light: "#b54446", dark: "#e48082" },
  { id: "graphite",   label: "石墨",   light: "#44413c", dark: "#c8c2b6" },
];
const _loadUiPrefs = () => {
  try { return JSON.parse(localStorage.getItem(_LS + "ui")) || {}; }
  catch { return {}; }
};
const _saveUiPrefs = (prefs) => {
  try { localStorage.setItem(_LS + "ui", JSON.stringify(prefs)); } catch {}
};

function _applyThemeToDocument(mode) {
  if (typeof document === "undefined" || !document.documentElement) return;
  if (mode === "light" || mode === "dark") {
    document.documentElement.dataset.theme = mode;
  } else {
    delete document.documentElement.dataset.theme;
  }
}

function _applyAccentToDocument(name) {
  if (typeof document === "undefined" || !document.documentElement) return;
  var next = _VALID_ACCENTS.includes(name) ? name : "clay";
  if (next === "clay") delete document.documentElement.dataset.accent;
  else document.documentElement.dataset.accent = next;
}

function _applyScaleToDocument(scale) {
  if (typeof document === "undefined" || !document.documentElement) return;
  var numeric = _VALID_SCALES.includes(Number(scale)) ? Number(scale) : 1;
  document.documentElement.style.setProperty("--scale", String(numeric));
}

/* Apply saved theme, accent & font scale immediately before Alpine removes x-cloak. */
(function _initSavedAppearance() {
  var prefs = _loadUiPrefs();
  if (prefs.theme === "light" || prefs.theme === "dark") _applyThemeToDocument(prefs.theme);
  if (prefs.accent) _applyAccentToDocument(prefs.accent);
  if (prefs.scale) _applyScaleToDocument(prefs.scale);
})();

/* Editorial course tint palette (matched to macOS NotesScreen.swift). */
const _COURSE_TINTS = [
  "#5c8cd9", "#5cad9e", "#d68c5c", "#9e80d1", "#cc7385", "#8ca866",
];
function _courseTint(courseId) {
  var raw = String(courseId == null ? "" : courseId);
  var num = parseInt(raw, 10);
  if (!Number.isFinite(num)) {
    num = 0;
    for (var i = 0; i < raw.length; i++) num = (num * 31 + raw.charCodeAt(i)) | 0;
  }
  return _COURSE_TINTS[Math.abs(num) % _COURSE_TINTS.length];
}

const _WEEKDAYS = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];
function _extractIsoDate(lec) {
  if (!lec) return "";
  var candidates = [lec.date, lec.sub_title];
  for (var i = 0; i < candidates.length; i++) {
    var m = String(candidates[i] || "").match(/(\d{4})-(\d{1,2})-(\d{1,2})/);
    if (m) {
      return m[1] + "-" + String(m[2]).padStart(2, "0") + "-" + String(m[3]).padStart(2, "0");
    }
  }
  return "";
}
function _weekdayFromIso(iso) {
  if (!iso) return "";
  var d = new Date(iso + "T12:00:00");
  return isNaN(d.getTime()) ? "" : _WEEKDAYS[d.getDay()];
}
function _chineseDate(iso) {
  var p = String(iso || "").split("-");
  return p.length === 3 ? Number(p[1]) + " 月 " + Number(p[2]) + " 日" : String(iso || "");
}
function _lectureSessionLabel(lec) {
  if (!lec) return "";
  var raw = String(lec.sub_title || "").trim();
  var iso = _extractIsoDate(lec);
  if (!iso) return raw;
  return raw.replace(new RegExp("^\\s*" + iso.replace(/-/g, "-0?") + "\\s*"), "").trim();
}

function _relativeTime(iso) {
  if (!iso) return "";
  const d = Date.now() - new Date(iso).getTime();
  const m = Math.floor(d / 60000);
  if (m < 1) return "just now";
  if (m < 60) return m + "m ago";
  const h = Math.floor(m / 60);
  if (h < 24) return h + "h ago";
  const days = Math.floor(h / 24);
  if (days < 30) return days + "d ago";
  return new Date(iso).toLocaleDateString();
}

function _highlightSnippet(text, query, radius) {
  radius = radius || 60;
  if (!text || !query) return "";
  const plain = ICS.render.plainSnippet(text, 99999);
  const idx = plain.toLowerCase().indexOf(query.toLowerCase());
  if (idx === -1) return ICS.render.sanitizeHighlight(
    ICS.render.escapeHtmlText(plain.slice(0, 120) + "..."), plain.slice(0, 120) + "...");
  const s = Math.max(0, idx - radius);
  const e = Math.min(plain.length, idx + query.length + radius);
  let snip = (s > 0 ? "..." : "") + plain.slice(s, e) + (e < plain.length ? "..." : "");
  const re = new RegExp("(" + query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + ")", "gi");
  // Match original text, then escape every text segment separately. Escaping
  // before matching would corrupt queries containing <, &, or HTML entities.
  let html = "", offset = 0;
  for (const match of snip.matchAll(re)) {
    html += ICS.render.escapeHtmlText(snip.slice(offset, match.index));
    html += "<mark>" + ICS.render.escapeHtmlText(match[0]) + "</mark>";
    offset = match.index + match[0].length;
  }
  html += ICS.render.escapeHtmlText(snip.slice(offset));
  return ICS.render.sanitizeHighlight(html, snip);
}

function _formatTimestamp(seconds) {
  var sec = Math.max(0, Math.floor(seconds || 0));
  var h = Math.floor(sec / 3600);
  var m = Math.floor((sec % 3600) / 60);
  var s = sec % 60;
  function pad(n) { return String(n).padStart(2, "0"); }
  if (h > 0) return pad(h) + ":" + pad(m) + ":" + pad(s);
  return pad(m) + ":" + pad(s);
}

/* Three-state detail view: summary → transcript → ppt → summary.
   The button label always shows the *next* state so the user can read it
   as an action ("切换到转录"). */
const _DETAIL_VIEW_CYCLE = ["summary", "transcript", "ppt"];
const _DETAIL_VIEW_LABEL = {
  summary: "摘要",
  transcript: "转录",
  ppt: "PPT 识别",
};

/* ── Sharded loading helpers ── */
async function _checkDigest(bytes, expected) {
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  return Array.from(hash, b => b.toString(16).padStart(2, "0")).join("") === expected;
}

async function _fetchShard(owner, repo, entry, meta, cache, token) {
  const expected = meta.sha256;
  if ((cache || expected !== undefined) && !/^[0-9a-f]{64}$/.test(expected || "")) {
    throw new Error("Invalid shard digest for " + entry.name);
  }
  // A blob SHA locates the candidate. Only the fresh, authenticated index can
  // authorize its contents. Corruption falls back to one network fetch.
  const hit = await cache?.read(entry.sha);
  if (hit instanceof Uint8Array && await _checkDigest(hit, expected)) {
    return { bytes: hit, cached: true };
  }
  const bytes = await ICS.github.fetchBlobBytes(owner, repo, entry.sha, token);
  if (expected && !await _checkDigest(bytes, expected)) {
    throw new Error("Shard digest mismatch: " + entry.name);
  }
  return { bytes, cached: false };
}

async function _fetchAndDecryptIndex(owner, repo, indexSha, password, token) {
  var indexEnc = await ICS.github.fetchBlobBytes(owner, repo, indexSha, token);
  var indexBytes = await ICS.crypto.decrypt(
    indexEnc, password, ICS.crypto.NEW_ITERATIONS,
  );
  if (!ICS.crypto.isJsonObj(indexBytes)) {
    throw new Error("Shard index decrypted to non-JSON bytes — wrong key?");
  }
  var index = JSON.parse(new TextDecoder().decode(indexBytes));
  var version = index?.version ?? 0;
  if (!Array.isArray(index?.shards) || !Number.isInteger(version) || version < 0 || version > 5 ||
      (version === 5) !== ICS.crypto.isAuthenticated(indexEnc)) {
    throw new Error("Invalid shard index version or envelope");
  }
  return index;
}

async function _loadFromShardManifest(manifest, index, owner, repo, branch, password, token, progress) {
  const cache = ICS.cipherCache.scope(owner, repo, branch);
  const authenticated = index.version === 5;
  const entries = index.shards.map(meta => {
    const entry = manifest.shards.find(s => s.name === meta.name);
    if (!entry) throw new Error("Shard listed in index but missing from tree: " + meta.name);
    return entry;
  });
  // Bound the download window, not just the number of network requests.
  // Only one inflated SQLite file needs to be held alongside the working DB.
  const pending = [];
  let next = 0, hits = 0;
  function fill() {
    while (next < entries.length && pending.length < 4) {
      const i = next++;
      pending.push(_fetchShard(owner, repo, entries[i], index.shards[i], authenticated ? cache : null, token)
        .catch(error => ({error})));
    }
  }
  fill();
  progress("正在初始化笔记库…");
  await ICS.db.initEmpty();
  for (const [i, entry] of entries.entries()) {
    const count = (i + 1) + "/" + entries.length;
    progress("正在读取分片 " + count + " · 已命中缓存 " + hits + " 个");
    const result = await pending.shift();
    if ("error" in result) throw result.error;
    fill();
    if (result.cached) hits++;
    progress((result.cached ? "正在解密本地缓存 " : "正在解密下载内容 ") + count);
    const compressed = await ICS.crypto.decrypt(
      result.bytes, password, ICS.crypto.NEW_ITERATIONS, authenticated,
    );
    if (!ICS.crypto.isGzip(compressed)) throw new Error("Invalid compressed shard: " + entry.name);
    const write = authenticated && !result.cached ? cache.write(entry.sha, result.bytes) : null;
    const bytes = await _gunzip(compressed);
    progress("正在合并笔记 " + count);
    await ICS.db.attachShard(bytes);
    await write;
  }
  await cache.prune(authenticated ? entries.map(entry => entry.sha) : []);
}

async function _loadFromLegacyBlob(manifest, owner, repo, secrets, token) {
  // Single-file fallback for users still on the pre-shard data branch.
  var encBytes = await ICS.github.fetchBlobBytes(
    owner, repo, manifest.legacy.sha, token,
  );
  var validator = manifest.legacy.compressed
    ? ICS.crypto.isGzip
    : ICS.crypto.isSqlite;
  var decrypted = await ICS.crypto.decrypt(
    encBytes, ICS.crypto.buildStoragePassword(secrets),
    ICS.crypto.NEW_ITERATIONS,
  );
  if (!validator(decrypted)) {
    throw new Error("Database decryption failed validation — wrong DB_ENCRYPTION_KEY?");
  }
  var bytes = decrypted;
  if (manifest.legacy.compressed) {
    bytes = await _gunzip(bytes);
  }
  await ICS.db.initDB(bytes);
}

/* ── Alpine app ── */
document.addEventListener("alpine:init", () => {
  // Decrypted data and navigation belong to one unlock session. Preserve
  // the mounted reader and appearance preferences across sign-outs.
  const freshSession = () => ({
    marksDirty: false, marksEditable: false, marksBusy: false, marksError: false, marksMessage: "", includeMarks: false,
    syncStatus: { notes: null, annotations: null, titles: null },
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
    exportDialogOpen: false, exportSelection: {}, exportingPdf: false, downloadingPdfs: false, pdfDownloadProgress: '',
    deleteDialogOpen: false, deleteSelection: {}, deletingCourses: false,
    courseDeleteTarget: null, courseDeleteBusy: false, courseDeleteError: "",
    courseDeleteRequested: [], courseDeleteTrigger: null,
    _history: [],
    /* Subscriptions editor state — three-column layout:
       left (subscribed) | middle (catalog search) | right (single-run).
       The left column persists to GitHub Secret on demand; the right
       column is session-only and cleared after triggering a workflow.
       Columns are driven by SQL queries against the in-memory shard DB
       so we never hold the full 20k-row catalog in JS. */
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
  Alpine.data("app", () => ({
    ...freshSession(),
    repoOwner: "", repoName: "", dataBranch: "data",
    /* Per-browser pinned-courses set, lazily synced to localStorage. */
    starred: _loadStarred(),
    /* Reader appearance & layout state (non-secret UI preferences). */
    themeMode: (function () {
      var t = _loadUiPrefs().theme;
      return (t === "light" || t === "dark") ? t : "system";
    })(),
    accentMode: (function () {
      var a = _loadUiPrefs().accent;
      return _VALID_ACCENTS.includes(a) ? a : "clay";
    })(),
    accentOptions: _ACCENT_OPTIONS,
    appearanceMenuOpen: false,
    tocDrawerActive: false,
    tocDrawerOpen: false,
    systemDark: typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia("(prefers-color-scheme: dark)").matches
      : false,
    readerScale: (function () {
      var s = Number(_loadUiPrefs().scale);
      return _VALID_SCALES.includes(s) ? s : 1;
    })(),
    fontMenuOpen: false,
    isWideDesktop: typeof window !== "undefined" ? window.innerWidth >= 1280 : true,
    sidebarOpen: (function () {
      var prefs = _loadUiPrefs();
      var wide = typeof window !== "undefined" ? window.innerWidth >= 1280 : true;
      if (!wide) return false;
      return typeof prefs.sidebarOpen === "boolean" ? prefs.sidebarOpen : true;
    })(),
    _reader: null,
    _appListenersBound: false,

    async init() {
      _purgeLegacyPersistentSecrets();
      this._mountReader();
      this._bindAppListeners();
      _applyThemeToDocument(this.themeMode);
      _applyScaleToDocument(this.readerScale);
      const detected = ICS.github.detectRepo();
      const s = _loadSettings();
      this.repoOwner = s.owner || (detected?.owner ?? "");
      this.repoName = s.repo || (detected?.repo ?? "");
      this.dataBranch = s.branch || "data";
      const creds = _loadCreds();
      if (!creds) { this.view = "setup"; return; }
      await this._loadDB(creds);
    },

    async _loadDB(creds, fromSetup = false) {
      if (this.marksDirty) { this._toast("请先同步批注再重新加载", "error"); return; }
      ICS.webMarks?.reset();
      this.view = "loading"; this.error = null;
      const {repoOwner: owner, repoName: repo, dataBranch: branch} = this;
      try {
        const password = ICS.crypto.buildStoragePassword(creds);
        this.loadingMsg = "正在检查云端版本…";
        const manifest = await ICS.github.fetchShardManifest(owner, repo, branch, creds.token);
        if (manifest.format === "sharded") {
          this.loadingMsg = "正在验证密钥和笔记索引…";
          const index = await _fetchAndDecryptIndex(owner, repo, manifest.index.sha, password, creds.token);
          await _loadFromShardManifest(manifest, index, owner, repo, branch, password, creds.token,
            message => { this.loadingMsg = message; });
        } else {
          this.loadingMsg = "正在下载并解密旧版数据库…";
          await _loadFromLegacyBlob(manifest, owner, repo, creds, creds.token);
        }

        this.syncStatus = { ...this.syncStatus, notes: { ok: true, status: "synced", message: "笔记已同步" } };
        this.courses = this._sortCoursesByStar(ICS.db.getCourses());
        this.sidebarLecturesMap = {};
        if (fromSetup) {
          _saveCreds(creds);
          _saveSettings({owner, repo, branch});
        }
        this._reader?.clear();
        this.view = "courses";
        void ICS.webMarks?.connect(this, creds);
        return true;
      } catch (e) {
        const message = e.name === "OperationError" ? "解密失败，请检查数据库密钥或重新加载。" : e.message;
        this.syncStatus = { ...this.syncStatus, notes: { ok: false, status: "failed", message } };
        if (fromSetup) this.setupError = message;
        else this.error = message;
        this.view = fromSetup ? "setup" : "error";
        return false;
      }
    },

    async setCacheEnabled(value) {
      this.cacheEnabled = ICS.cipherCache.setEnabled(value);
      if (!value) await this.clearCipherCache();
      else if (!this.cacheEnabled) this._toast("浏览器不允许保存缓存偏好", "error");
    },

    async clearCipherCache() {
      try {
        await ICS.cipherCache.clear();
        this._toast("已清除本机密文缓存", "success");
      } catch { this._toast("无法清除缓存，请检查浏览器存储权限", "error"); }
    },

    navigate(view, params) {
      params = params || {};
      if (this.view === "detail" && this.currentLecture && this._reader) {
        this._readerPositions.set("data:" + this.currentLecture.sub_id, this._reader.currentPosition());
      }
      this._history.push({
        view: this.view, courseId: this.currentCourse?.course_id, lectureId: this.currentLecture?.sub_id,
      });
      this._go(view, params);
    },
    _go(view, params) {
      if (this.view === "detail") window.ICSAnnotations?.closeSummary();
      params = params || {};
      this.error = null;
      this.fontMenuOpen = false;
      if (view === "courses") {
        this.courses = this._sortCoursesByStar(ICS.db.getCourses());
      }
      else if (view === "lectures" && params.courseId) {
        this.currentCourse = this.courses.find(x => x.course_id === params.courseId) || { course_id: params.courseId, title: "...", teacher: "" };
        this.lectures = ICS.db.getLectures(params.courseId);
        this.sidebarLecturesMap = Object.assign({}, this.sidebarLecturesMap, {
          [String(params.courseId)]: this.lectures,
        });
      }
      else if (view === "detail" && params.subId) {
        this.currentLecture = ICS.db.getLecture(params.subId);
        this.currentPptPages = this.currentLecture
          ? ICS.db.getPptPages(this.currentLecture.sub_id)
          : [];
        // Opening from search lands here without a matching course context;
        // load the lecture's own course so prev/next nav + the lectures list
        // (used by _currentLectureIndex) are correct rather than stale/empty.
        if (this.currentLecture) {
          var cid = String(this.currentLecture.course_id);
          if (!this.currentCourse || String(this.currentCourse.course_id) !== cid) {
            this.currentCourse =
              this.courses.find((x) => String(x.course_id) === cid)
              || { course_id: cid,
                   title: this.currentLecture.course_title || "",
                   teacher: this.currentLecture.teacher || "" };
            this.lectures = ICS.db.getLectures(cid);
          }
          this.sidebarLecturesMap = Object.assign({}, this.sidebarLecturesMap, {
            [cid]: this.lectures,
          });
          this.sidebarExpandedCourses = Object.assign({}, this.sidebarExpandedCourses, {
            [cid]: true,
          });
        }
        this.detailView = "summary";
      }
      this.view = view;
      if (view !== "lectures") this.exportDialogOpen = false;
      if (view !== "detail") {
        this.tocDrawerActive = false;
        this.tocDrawerOpen = false;
        this._reader?.clear();
      } else {
        this.$nextTick?.(() => this._loadIntoReader());
      }
    },

    _courseOrderKey() {
      return _LS + "courseOrder:" + JSON.stringify([
        this.repoOwner.toLowerCase(), this.repoName.toLowerCase(), this.dataBranch
      ]);
    },
    _sortCoursesByStar(list) {
      let order = [];
      try {
        const saved = JSON.parse(localStorage.getItem(this._courseOrderKey()));
        if (Array.isArray(saved)) order = saved;
      } catch {}
      const ranks = new Map(order.map((id, i) => [id, i]));
      this.hasManualOrder = list.some(c => ranks.has(String(c.course_id)));
      return list.slice().sort((a, b) => {
        const first = String(a.course_id), second = String(b.course_id);
        return Number(this.isStarred(second)) - Number(this.isStarred(first)) ||
          (ranks.get(first) ?? ranks.size) - (ranks.get(second) ?? ranks.size);
      });
    },
    startCourseDrag(event, id) {
      this.draggingCourse = String(id);
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("application/x-ics-course", "move");
    },
    allowCourseDrop(event, id) {
      const from = this.draggingCourse;
      if (from === null || from === String(id) || this.isStarred(from) !== this.isStarred(id)) return;
      event.preventDefault();
      this.courseDropTarget = String(id);
    },
    endCourseDrag() {
      this.draggingCourse = this.courseDropTarget = null;
    },
    moveCourse(id, target) {
      const from = this.courses.findIndex(c => String(c.course_id) === String(id));
      const to = this.courses.findIndex(c => String(c.course_id) === String(target));
      this.endCourseDrag();
      if (from < 0 || to < 0 || from === to || this.isStarred(id) !== this.isStarred(target)) return;
      const next = this.courses.slice();
      next.splice(to, 0, next.splice(from, 1)[0]);
      this.courses = next;
      this.hasManualOrder = true;
      try { localStorage.setItem(this._courseOrderKey(), JSON.stringify(next.map(c => String(c.course_id)))); }
      catch { this._toast("顺序仅在本页生效", "error"); }
    },
    resetCourseOrder() {
      try { localStorage.removeItem(this._courseOrderKey()); } catch {}
      this.courses = this._sortCoursesByStar(ICS.db.getCourses());
    },
    goBack() {
      const p = this._history.pop();
      if (p) this._go(p.view, { courseId: p.courseId, subId: p.lectureId });
      else this._go("courses");
    },

    openCourse(id) { this.navigate("lectures", { courseId: id }); },
    openLecture(id) { this.navigate("detail", { subId: id }); },

    /* Prev/next within the current course's lecture list.  Lectures are
       ordered chronologically (parsed from sub_title; see db.js
       _lectureOrderKey), matching the lectures view, so "prev" is the
       lecture at index-1 and "next" is at index+1. */
    _currentLectureIndex() {
      if (!this.currentLecture || !this.lectures) return -1;
      return this.lectures.findIndex(
        (l) => String(l.sub_id) === String(this.currentLecture.sub_id)
      );
    },
    prevLecture() {
      var i = this._currentLectureIndex();
      return i > 0 ? this.lectures[i - 1] : null;
    },
    nextLecture() {
      var i = this._currentLectureIndex();
      return (i >= 0 && i + 1 < this.lectures.length)
        ? this.lectures[i + 1] : null;
    },
    gotoPrevLecture() {
      var lec = this.prevLecture();
      if (lec) this._go("detail", { subId: lec.sub_id });
    },
    gotoNextLecture() {
      var lec = this.nextLecture();
      if (lec) this._go("detail", { subId: lec.sub_id });
    },

    /* Star/pin a course.  Per-browser localStorage state; no roundtrip
       to GitHub.  Re-sorts the courses list immediately so the user
       sees the pin take effect without navigating away. */
    isStarred(courseId) {
      return this.starred.has(String(courseId));
    },
    toggleStar(courseId) {
      var cid = String(courseId);
      if (this.starred.has(cid)) this.starred.delete(cid);
      else this.starred.add(cid);
      _saveStarred(this.starred);
      // Reactive refresh — re-sort in place.
      this.courses = this._sortCoursesByStar(this.courses);
    },

    /* Three-state detail viewer.  The button shown to the user always
       advertises the *next* state so the label reads as an action. */
    setDetailView(mode) {
      if (!_DETAIL_VIEW_CYCLE.includes(mode)) return;
      this.detailView = mode;
      this.$nextTick?.(() => {
        this._reader?.setOutlineEnabled(this.detailView === "summary");
      });
    },
    cycleDetailView() {
      var idx = _DETAIL_VIEW_CYCLE.indexOf(this.detailView);
      if (idx === -1) idx = 0;
      this.setDetailView(_DETAIL_VIEW_CYCLE[(idx + 1) % _DETAIL_VIEW_CYCLE.length]);
    },
    nextDetailViewLabel() {
      var idx = _DETAIL_VIEW_CYCLE.indexOf(this.detailView);
      if (idx === -1) idx = 0;
      var next = _DETAIL_VIEW_CYCLE[(idx + 1) % _DETAIL_VIEW_CYCLE.length];
      return "切换到" + _DETAIL_VIEW_LABEL[next];
    },
    formatPptTimestamp(sec) { return _formatTimestamp(sec); },

    /* ── Theme & Font Scale ── */
    isDarkTheme() {
      return this.themeMode === "dark" || (this.themeMode === "system" && this.systemDark);
    },
    setThemeMode(mode) {
      this.themeMode = (mode === "light" || mode === "dark") ? mode : "system";
      _applyThemeToDocument(this.themeMode);
      this._reader?.setTheme(this.themeMode);
      var prefs = _loadUiPrefs();
      if (this.themeMode === "system") delete prefs.theme;
      else prefs.theme = this.themeMode;
      _saveUiPrefs(prefs);
    },
    setAccentMode(name) {
      var next = _VALID_ACCENTS.includes(name) ? name : "clay";
      this.accentMode = next;
      _applyAccentToDocument(next);
      this._reader?.setAccent(next);
      var prefs = _loadUiPrefs();
      if (next === "clay") delete prefs.accent;
      else prefs.accent = next;
      _saveUiPrefs(prefs);
    },
    toggleTheme() {
      this.setThemeMode(this.isDarkTheme() ? "light" : "dark");
    },
    toggleTocDrawer() {
      if (!this.tocDrawerActive) return;
      this._reader?.toggleToc();
    },
    setReaderScale(scale) {
      var numeric = _VALID_SCALES.includes(Number(scale)) ? Number(scale) : 1;
      this.readerScale = numeric;
      this.fontMenuOpen = false;
      _applyScaleToDocument(numeric);
      var prefs = _loadUiPrefs();
      prefs.scale = numeric;
      _saveUiPrefs(prefs);
      this.$nextTick?.(() => {
        this._reader?.setScale(numeric);
      });
    },

    /* ── Collapsible Warm-Paper Sidebar (detail view) ── */
    toggleSidebar() {
      this.sidebarOpen = !this.sidebarOpen;
      if (this.isWideDesktop) {
        var prefs = _loadUiPrefs();
        prefs.sidebarOpen = this.sidebarOpen;
        _saveUiPrefs(prefs);
      }
      this.$nextTick?.(() => {
        this._reader?.layout();
        setTimeout(() => this._reader?.layout(), 220);
      });
    },
    isSidebarCourseExpanded(courseId) {
      return !!this.sidebarExpandedCourses[String(courseId)];
    },
    toggleSidebarCourse(courseId) {
      var cid = String(courseId);
      var nextOpen = !this.sidebarExpandedCourses[cid];
      this.sidebarExpandedCourses = Object.assign({}, this.sidebarExpandedCourses, { [cid]: nextOpen });
      if (nextOpen && !this.sidebarLecturesMap[cid] && ICS.db && typeof ICS.db.getLectures === "function") {
        this.sidebarLecturesMap = Object.assign({}, this.sidebarLecturesMap, {
          [cid]: ICS.db.getLectures(courseId),
        });
      }
    },
    sidebarLecturesFor(courseId) {
      var cid = String(courseId);
      if (this.sidebarLecturesMap[cid]) return this.sidebarLecturesMap[cid];
      if (this.currentCourse && String(this.currentCourse.course_id) === cid) return this.lectures || [];
      return [];
    },
    selectSidebarLecture(lec) {
      if (!lec || lec.state !== "ready") return;
      if (this.currentLecture && String(this.currentLecture.sub_id) === String(lec.sub_id)) {
        if (!this.isWideDesktop) this.sidebarOpen = false;
        return;
      }
      this._go("detail", { subId: lec.sub_id });
      if (!this.isWideDesktop) this.sidebarOpen = false;
    },

    /* ── Shared Reader Mount & Lifecycle ── */
    _mountReader() {
      if (this._reader || typeof window === "undefined" || !window.ICSReader) return;
      var pane = document.getElementById("reader-pane");
      var page = document.getElementById("page");
      var content = document.getElementById("content");
      if (!pane || !page || !content) return;
      var self = this;
      var reader = window.ICSReader.mount({
        pane: pane,
        page: page,
        content: content,
        empty: null,
        toc: document.getElementById("toc"),
        tocToggle: document.getElementById("toc-toggle"),
        progress: document.getElementById("progress"),
        hostsTocToggle: true,
        isActive: function () { return self.view === "detail"; },
        isOutlineEnabled: function () { return self.view === "detail" && self.detailView === "summary"; },
        onCourseClick: function () { if (self.currentCourse) self.openCourse(self.currentCourse.course_id); },
        onEvent: function (msg) {
          if (msg.type === "navigate") {
            if (msg.direction === "previous") self.gotoPrevLecture();
            else if (msg.direction === "next") self.gotoNextLecture();
          } else if (msg.type === "tocDrawer") {
            self.tocDrawerActive = !!msg.active;
            self.tocDrawerOpen = !!msg.open;
          } else if (msg.type === "position" && msg.readerID && msg.position) {
            self._readerPositions.set(msg.readerID, msg.position);
          }
        },
      });
      reader.setAccent(this.accentMode);
      reader.setScale(this.readerScale);
      this._reader = reader;
      window.ICSApp = reader;
    },
    _toReaderNote(lec) {
      if (!lec) return null;
      return {
        id: "data:" + lec.sub_id,
        sub_id: String(lec.sub_id),
        course_id: String(lec.course_id),
        course_title: this.currentCourse?.title || lec.course_title || "课程笔记",
        title: lec.sub_title || "Untitled",
        date: _extractIsoDate(lec),
        teacher: this.currentCourse?.teacher || lec.teacher || "",
        summary: lec.summary || "",
        figures: { status: "complete", figures: lec.summary_figures || [] },
        summary_model: lec.summary_model || "",
        transcript: lec.transcript || "",
        ppt_pages: this.currentPptPages || [],
      };
    },
    _loadIntoReader() {
      this._mountReader();
      if (!this._reader) return;
      if (!this.currentLecture) {
        this._reader.clear();
        return;
      }
      var payload = this._toReaderNote(this.currentLecture);
      var opts = ICS.webMarks?.readerOptions
        ? ICS.webMarks.readerOptions(this.currentLecture)
        : { readerID: payload.id, relatedLookup: true, readOnly: true, allAnnotations: [] };
      opts.position = this._readerPositions.get(payload.id) || null;
      var prev = this.prevLecture();
      var next = this.nextLecture();
      this._reader.setNeighbors({
        previous: prev ? this.lectureEditorialTitle(prev) : null,
        next: next ? this.lectureEditorialTitle(next) : null,
      });
      this._reader.setOutlineEnabled(this.detailView === "summary");
      this._reader.load(payload, opts);
    },
    _bindAppListeners() {
      if (this._appListenersBound || typeof window === "undefined" || typeof document === "undefined") return;
      this._appListenersBound = true;
      var self = this;
      if (typeof window.matchMedia === "function") {
        var mq = window.matchMedia("(prefers-color-scheme: dark)");
        var onScheme = function (e) { self.systemDark = !!e.matches; };
        if (typeof mq.addEventListener === "function") mq.addEventListener("change", onScheme);
      }
      window.addEventListener("resize", function () {
        var wide = window.innerWidth >= 1280;
        if (wide !== self.isWideDesktop) {
          self.isWideDesktop = wide;
          if (!wide) self.sidebarOpen = false;
        }
        if (self.view === "detail") self._reader?.layout();
      });
      window.addEventListener("keydown", function (e) {
        if (e.key === "Escape") {
          self.fontMenuOpen = false;
          self.appearanceMenuOpen = false;
          if (!self.isWideDesktop && self.sidebarOpen) self.sidebarOpen = false;
          if (self.exportDialogOpen) self.closeExportDialog();
          if (self.deleteDialogOpen) self.closeDeleteDialog();
        }
      });
    },

    /* Editorial formatting helpers */
    courseTint(courseId) { return _courseTint(courseId); },
    lectureShortDate(lec) {
      var iso = _extractIsoDate(lec);
      return iso ? _chineseDate(iso) : (lec?.sub_title || "Untitled");
    },
    lectureWeekday(lec) {
      return _weekdayFromIso(_extractIsoDate(lec));
    },
    lectureSession(lec) {
      return _lectureSessionLabel(lec);
    },
    lectureEditorialTitle(lec) {
      if (!lec) return "";
      var iso = _extractIsoDate(lec);
      var session = _lectureSessionLabel(lec);
      if (iso) return _chineseDate(iso) + (session ? "　" + session : "");
      return lec.sub_title || "Untitled";
    },

    getExportableLectures() {
      return (this.lectures || []).filter((lec) => !lec.deleted_at && lec.summary && lec.summary.trim());
    },
    openExportDialog(subId) {
      const list = this.getExportableLectures();
      if (!list.length) { this._toast("No summarized lectures to export", "error"); return; }
      this.includeMarks = false;
      this.exportSelection = {};
      list.forEach((lec) => { this.exportSelection[lec.sub_id] = !subId || String(lec.sub_id) === String(subId); });
      this.exportDialogOpen = true;
    },
    selectedExportLectures() {
      return this.getExportableLectures().filter(lec => this.exportSelection[lec.sub_id])
        .map(lec => {
          const full = ICS.db.getLecture(lec.sub_id);
          if (!full || full.deleted_at || !full.summary?.trim())
            throw new Error('选中的课次数据不可用，请重新加载后再导出：' + (lec.sub_title || lec.sub_id));
          if (full.course_id != null && String(full.course_id) !== String(this.currentCourse?.course_id))
            throw new Error('选中的课次与当前课程不一致，请重新加载后再导出');
          return this.includeMarks ? ICS.webMarks.withNotes(full) : full;
        })
        .sort((a, b) => String(a.date || '').localeCompare(String(b.date || '')) || String(a.sub_id).localeCompare(String(b.sub_id)));
    },
    downloadSelectedMarkdown() {
      try {
        ICS.exports.downloadMarkdown(this.currentCourse, this.selectedExportLectures());
        this._toast('已下载笔记；有配图时同时打包图片', 'success');
      } catch (e) { this._toast(e.message || '下载失败', 'error'); }
    },
    printSelectedPdf() {
      try { ICS.exports.openPrint(this.currentCourse, this.selectedExportLectures()); }
      catch (e) { this._toast(e.message || '无法打开打印预览', 'error'); }
    },
    async downloadSeparatePdfs() {
      if (this.downloadingPdfs) return;
      this.downloadingPdfs = true;
      try {
        await ICS.pdfDownloads.download(this.currentCourse, this.selectedExportLectures(),
          message => { this.pdfDownloadProgress = message; });
      } catch (e) { this._toast(e.message || 'PDF 生成失败', 'error'); }
      finally { this.downloadingPdfs = false; this.pdfDownloadProgress = ''; }
    },
    closeExportDialog() {
      if (this.exportingPdf || this.downloadingPdfs) return;
      this.exportDialogOpen = false;
    },
    isLectureSelected(subId) { return !!this.exportSelection[subId]; },
    toggleLectureSelection(subId, checked) { this.exportSelection[subId] = !!checked; },
    setExportAll(checked) {
      this.getExportableLectures().forEach((lec) => { this.exportSelection[lec.sub_id] = !!checked; });
    },
    isExportAllSelected() {
      const list = this.getExportableLectures();
      return list.length > 0 && list.every((lec) => this.exportSelection[lec.sub_id]);
    },
    selectedExportCount() {
      return this.getExportableLectures().filter((lec) => this.exportSelection[lec.sub_id]).length;
    },
    async exportSelectedToPdf() {
      // Triggers .github/workflows/export.yml via workflow_dispatch.  The
      // workflow runs scripts/export_course.py (WeasyPrint) and emails the
      // PDF to the configured receiver list — same output and same code path as a manual
      // run from the Actions UI.  We dropped the in-browser html2pdf.js
      // approach because the screenshot-based pipeline produced blank PDFs
      // unreliably; routing through Actions reuses the working tech stack.
      if (this.exportingPdf) return;
      const selected = this.getExportableLectures().filter(
        (lec) => this.exportSelection[lec.sub_id]
      );
      if (!selected.length) {
        this._toast("Please select at least one lecture", "error");
        return;
      }
      const creds = _loadCreds();
      if (!creds?.token) {
        this._toast("此操作需要管理授权，请在设置中填写 GitHub PAT", "error");
        return;
      }
      this.exportingPdf = true;
      try {
        const subIds = selected.map((lec) => String(lec.sub_id)).join(",");
        await ICS.github.triggerExportWorkflow(
          this.repoOwner, this.repoName, "main", creds.token,
          this.currentCourse.course_id, "PDF", subIds, creds.dbkey
        );
        this.exportDialogOpen = false;
        this._toast(
          "已触发后台导出，PDF 将在 1-3 分钟内发送到已配置的收件人",
          "success"
        );
      } catch (e) {
        this._toast(e?.message || "Export failed", "error");
      } finally {
        this.exportingPdf = false;
      }
    },

    async exportSelectedToClipboard() {
      // Client-side markdown export: concatenate transcript + summary
      // for selected lectures and copy to clipboard.  No server needed.
      var selected = this.getExportableLectures().filter(
        function (lec) { return this.exportSelection[lec.sub_id]; }, this
      );
      if (!selected.length) {
        this._toast("请至少选择一节课程", "error");
        return;
      }
      var lines = [
        "# " + (this.currentCourse?.title || "课程摘要"),
        "",
      ];
      for (var i = 0; i < selected.length; i++) {
        var lec = selected[i];
        lines.push("## " + (lec.sub_title || "Untitled") + "（" + (lec.date || "") + "）");
        lines.push("");
        if (lec.summary) {
          lines.push("### 摘要");
          lines.push("");
          lines.push(this.includeMarks ? ICS.webMarks.withNotes(lec).summary : lec.summary);
          lines.push("");
        }
        lines.push("---");
        lines.push("");
      }
      try {
        await navigator.clipboard.writeText(lines.join("\n"));
        this._toast(
          "已复制 " + selected.length + " 节课的 Markdown 到剪贴板",
          "success"
        );
      } catch (e) {
        this._toast("复制失败：" + (e?.message || "unknown"), "error");
      }
    },

    getDeletableLectures() {
      return (this.lectures || []).filter((lec) => lec.sub_id && !lec.deleted_at);
    },
    openDeleteDialog() {
      const list = this.getDeletableLectures();
      if (!list.length) { this._toast("没有可删除的课次", "error"); return; }
      this.deleteSelection = {};
      list.forEach((lec) => { this.deleteSelection[lec.sub_id] = false; });
      this.deleteDialogOpen = true;
    },
    closeDeleteDialog() {
      if (this.deletingCourses) return;
      this.deleteDialogOpen = false;
    },
    toggleDeleteLecture(subId, checked) { this.deleteSelection[subId] = !!checked; },
    setDeleteAll(checked) {
      this.getDeletableLectures().forEach((lec) => { this.deleteSelection[lec.sub_id] = !!checked; });
    },
    isDeleteAllSelected() {
      const list = this.getDeletableLectures();
      return list.length > 0 && list.every((lec) => this.deleteSelection[lec.sub_id]);
    },
    selectedDeleteCount() {
      return this.getDeletableLectures().filter((lec) => this.deleteSelection[lec.sub_id]).length;
    },
    async confirmDelete() {
      if (this.deletingCourses) return;
      const selected = this.getDeletableLectures().filter(
        (lec) => this.deleteSelection[lec.sub_id]
      );
      if (!selected.length) {
        this._toast("请至少选择一节课程", "error");
        return;
      }
      const creds = _loadCreds();
      if (!creds?.token) {
        this._toast("此操作需要管理授权，请在设置中填写 GitHub PAT", "error");
        return;
      }
      this.deletingCourses = true;
      try {
        var currentCid = this.currentCourse ? String(this.currentCourse.course_id) : null;
        var selectedSubIds = selected.map(function (l) { return String(l.sub_id); });

        await ICS.github.triggerDeleteWorkflow(
          this.repoOwner, this.repoName, "main", creds.token,
          [currentCid], selectedSubIds, creds.dbkey,
        );
        this.deleteDialogOpen = false;
        this._toast("已触发删除，内容清除后该课次会被永久忽略", "success");
        setTimeout(() => { this._go("courses"); }, 1500);
      } catch (e) {
        this._toast(e?.message || "删除失败", "error");
      } finally {
        this.deletingCourses = false;
      }
    },

    openCourseDeleteDialog(course, trigger) {
      if (this.courseDeleteBusy || this.subsSaving) return;
      const cid = String(course?.course_id || "");
      if (!cid || !this.courses.some(c => String(c.course_id) === cid)) return;
      if (this.courseDeleteRequested.includes(cid)) {
        this._toast("删除请求已提交或结果待确认，请先查看 Actions，再刷新课程列表", "error");
        return;
      }
      this.courseDeleteTarget = { course_id: cid, title: course.title, teacher: course.teacher };
      this.courseDeleteTrigger = trigger || null;
      this.courseDeleteError = "";
      this.$nextTick?.(() => this.$refs.courseDeleteCancel?.focus());
    },
    closeCourseDeleteDialog() {
      if (!this.courseDeleteTarget) return;
      if (!this.courseDeleteBusy) {
        this.courseDeleteTarget = null;
        this.courseDeleteTrigger?.focus();
      }
    },
    trapCourseDeleteFocus(event) {
      const controls = Array.from(event.currentTarget.querySelectorAll('a[href],button:not([disabled])'))
        .filter(element => element.getClientRects().length);
      if (!controls.length) { event.preventDefault(); return; }
      const first = controls[0], last = controls[controls.length - 1];
      if (event.shiftKey && event.target === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && event.target === last) { event.preventDefault(); first.focus(); }
    },
    async confirmCourseDelete() {
      if (this.courseDeleteBusy || this.subsSaving || !this.courseDeleteTarget) return;
      const target = this.courseDeleteTarget;
      const cid = target.course_id;
      if (this.courseDeleteRequested.includes(cid)) return;
      const creds = _loadCreds();
      if (!creds?.token) {
        this.courseDeleteError = "删除课程需要管理授权，请先在设置中填写 GitHub PAT。";
        return;
      }
      this.courseDeleteBusy = true;
      this.courseDeleteError = "";
      let unsubscribed = false;
      let dispatchStarted = false;
      try {
        // Use the saved subscription, not unsaved edits in the subscription editor.
        const saved = _savedSubscriptionIds(this.repoOwner, this.repoName);
        const remaining = saved.filter(id => id !== cid);
        if (remaining.length !== saved.length) {
          await ICS.github.setCourseIdsSecret(this.repoOwner, this.repoName, creds.token, remaining);
          unsubscribed = true;
          try {
            sessionStorage.setItem(_subscriptionCacheKey(this.repoOwner, this.repoName), JSON.stringify(remaining));
          } catch {}
          this.subscribedIds = this.subscribedIds.filter(id => String(id) !== cid);
          this.subsSelLeft = this.subsSelLeft.filter(id => String(id) !== cid);
          this._refreshSubscribedCache();
        }
        // A lost POST response is not permission to dispatch the same deletion again.
        this.courseDeleteRequested = [...this.courseDeleteRequested, cid];
        dispatchStarted = true;
        await ICS.github.triggerDeleteWorkflow(
          this.repoOwner, this.repoName, "main", creds.token, [cid], [], creds.dbkey,
        );
        this.courseDeleteTarget = null;
        this._toast("已提交整门课删除；Actions 完成后刷新首页，课程将移除", "success");
      } catch (e) {
        if (dispatchStarted && ["not_sent", "rejected"].includes(e?.dispatchOutcome)) {
          this.courseDeleteRequested = this.courseDeleteRequested.filter(id => id !== cid);
          this.courseDeleteError = (unsubscribed ? "取消订阅已保存。" : "") +
            "删除未提交成功：" + e.message;
        } else if (dispatchStarted) {
          this.courseDeleteError = (unsubscribed ? "取消订阅已保存。" : "") +
            "删除请求结果未确认，请查看 Actions；此页面不会重复提交。";
        } else {
          this.courseDeleteError = "取消订阅保存失败或未确认，尚未提交删除：" + (e?.message || "保存失败");
        }
      } finally {
        this.courseDeleteBusy = false;
      }
    },

    _searchTimeout: null,
    get searchCourseLabel() {
      if (!this.searchSelectedCourseIds.length) return "全部课程";
      return "已选" + this.searchSelectedCourseIds.length + "门";
    },
    get searchCourseOptionsFiltered() {
      var q = (this.searchCourseFilterQuery || "").trim().toLowerCase();
      var list = this.courses || [];
      if (!q) return list;
      return list.filter(function (c) {
        var title = String(c?.title || "").toLowerCase();
        var teacher = String(c?.teacher || "").toLowerCase();
        var cid = String(c?.course_id || "").toLowerCase();
        return title.indexOf(q) !== -1 || teacher.indexOf(q) !== -1 || cid.indexOf(q) !== -1;
      });
    },
    toggleSearchCourse(courseId, checked) {
      var cid = String(courseId);
      var s = new Set(this.searchSelectedCourseIds.map(String));
      if (checked) s.add(cid); else s.delete(cid);
      this.searchSelectedCourseIds = Array.from(s);
      this.doSearch();
    },
    doSearch() {
      clearTimeout(this._searchTimeout);
      this._searchTimeout = setTimeout(() => {
        this._loadSearchResults(1);
      }, 300);
    },
    _loadSearchResults(page) {
      if (!this.searchQuery.trim()) {
        this.searchResults = [];
        this.searchHasMore = false;
        this.searchPage = 1;
        return;
      }
      var result = ICS.db.searchSummaries(
        this.searchQuery, this.searchSelectedCourseIds,
        page, 50, this.searchDomains,
      );
      if (page <= 1) {
        this.searchResults = result.results;
      } else {
        [].push.apply(this.searchResults, result.results);
      }
      this.searchPage = result.page;
      this.searchHasMore = result.hasMore;
    },
    loadMore() {
      this._loadSearchResults(this.searchPage + 1);
    },
    toggleSearchDomain(domain) {
      this.searchDomains = Object.assign({}, this.searchDomains);
      this.searchDomains[domain] = !this.searchDomains[domain];
      this.doSearch();
    },

    async refresh() {
      const c = _loadCreds();
      if (c && await this._loadDB(c)) this._toast("已刷新", "success");
    },

    async unlockFromForm(event) {
      if (this.setupTesting) return;
      // Password managers may change the input without dispatching an input event.
      // Read the live form value at submission rather than relying only on x-model.
      const input = event.currentTarget.elements.namedItem("password");
      if (input) this.setup.dbkey = input.value;
      await this.testAndSave();
    },

    async testAndSave() {
      if (this.setupTesting) return;
      this.setupTesting = true; this.setupError = "";
      try { await this._loadDB({ ...this.setup }, true); }
      finally { this.setupTesting = false; }
    },

    async unlockWithKeyFile(event) {
      const input = event.target;
      const file = input.files?.[0];
      input.value = "";
      if (!file || this.setupTesting) return;
      this.setupError = "";
      try {
        if (file.size > 4096) throw new Error("请选择只包含数据库密钥的 .key 或 .txt 文件。");
        const key = (await file.text()).trim();
        if (key.length < 32 || key.length > 1024 || /[\r\n]/.test(key) || /^[A-Z_][A-Z_0-9]*\s*=/i.test(key)) {
          throw new Error("密钥文件应只包含一行数据库密钥，不支持 .env 配置文件。");
        }
        this.setup.dbkey = key;
        await this.testAndSave();
      } catch (e) {
        this.setupError = e.message;
      }
    },

    openSettings() {
      this.settingsForm = { ...(_loadCreds() || {}) };
      this.showSecrets = {};
      this.navigate("settings");
    },
    async saveSettingsAndReload() {
      if (this.marksDirty) { this._toast("请先同步批注再切换设置", "error"); return; }
      this.setup = { ...this.settingsForm };
      await this.testAndSave();
    },
    clearAllData() {
      if (!confirm(this.marksDirty ? "尚有未同步批注。确认放弃并清除凭据？" : "Clear all saved credentials?")) return;
      ICS.webMarks?.reset();
      clearTimeout(this._searchTimeout);
      clearTimeout(this._subsFilterTimer);
      clearTimeout(this._deptFilterTimer);
      this._reader?.clear();
      sessionStorage.removeItem(_LS + "creds");
      localStorage.removeItem(_LS + "creds");
      localStorage.removeItem(_LS + "settings");
      localStorage.removeItem(_LS + "lastSubscribed");
      sessionStorage.removeItem(_LS + "lastSubscribed");
      for (var key of Object.keys(sessionStorage)) {
        if (key.startsWith(_LS + "lastSubscribed:")) sessionStorage.removeItem(key);
      }
      ICS.db.close();
      try { indexedDB.deleteDatabase(_legacyIdbName); } catch (e) {}
      Object.assign(this, freshSession(), {
        tocDrawerActive: false, tocDrawerOpen: false, view: "setup",
      });
    },

    // ── Subscriptions editor (three-column) ──────────────────────────
    openSubscriptions() {
      try {
        this._go("subscriptions");
      } catch (e) {
        console.error("_go failed:", e);
        return;
      }

      this.allCoursesTerms = ICS.db.getAllCoursesTerms();
      this.subsTerms = [];
      this.subsDepts = [];
      this.deptSearchQuery = "";
      this.subsSearchTitle = "";
      this.subsSearchTeacher = "";
      this.subsTermOpen = false;
      this.subsDeptOpen = false;
      this.subsFiltered = [];
      this.subsFilteredTotal = 0;
      this.singleRunIds = [];
      this.subsSelLeft = [];
      this.subsSelMiddle = [];
      this.subsSelRight = [];
      this._subsSubscribedCache = [];
      this._subsSingleRunCache = [];
      this._subsDeptCache = [];
      this.subsError = "";

      // Share the saved-list lookup with whole-course removal, including an empty list.
      this.subscribedIds = _savedSubscriptionIds(this.repoOwner, this.repoName);
      var cacheKey = _subscriptionCacheKey(this.repoOwner, this.repoName);
      try {
        sessionStorage.setItem(cacheKey, JSON.stringify(this.subscribedIds));
      } catch {}
      this._refreshSubscribedCache();
      this._refreshSingleRunCache();
      this._refreshDeptCache();
      this.rebuildSubsFiltered();
    },
    // ── Cache refreshers (called explicitly when underlying IDs change) ─
    _refreshSubscribedCache() {
      this._subsSubscribedCache = ICS.db.getCoursesByIds(this.subscribedIds);
    },
    _refreshSingleRunCache() {
      this._subsSingleRunCache = ICS.db.getCoursesByIds(this.singleRunIds);
    },
    _refreshDeptCache() {
      this._subsDeptCache = ICS.db.getAllCoursesDepts(
        this.subsTerms, this.deptSearchQuery,
      );
    },
    // ── Term badge color (cyclic palette for the search results) ─────
    _TERM_COLORS: [
      "term-badge term-badge-0",
      "term-badge term-badge-1",
      "term-badge term-badge-2",
      "term-badge term-badge-3",
      "term-badge term-badge-4",
      "term-badge term-badge-5",
      "term-badge term-badge-6",
    ],
    termBadgeClass(term) {
      var idx = 0;
      for (var i = 0; i < term.length; i++) idx = (idx * 31 + term.charCodeAt(i)) | 0;
      return this._TERM_COLORS[Math.abs(idx) % this._TERM_COLORS.length];
    },
    // ── Column data (plain arrays kept in sync by cache refreshers) ─
    get subscribedCourses() { return this._subsSubscribedCache; },
    get singleRunCourses() { return this._subsSingleRunCache; },
    // ── Dropdown labels ─────────────────────────────────────────────
    get subsTermLabel() {
      if (!this.subsTerms.length) return '全部学期';
      return this.subsTerms.length + '个学期';
    },
    get subsDeptLabel() {
      if (!this.subsDepts.length) return '全部院系';
      return this.subsDepts.length + '个院系';
    },
    get subsDeptFiltered() { return this._subsDeptCache; },
    onDeptSearchInput() {
      // Debounced — typing in the dept search box requeries distinct depts
      // from sqlite filtered by term + substring.
      var self = this;
      clearTimeout(this._deptFilterTimer);
      this._deptFilterTimer = setTimeout(function () {
        self._refreshDeptCache();
      }, 150);
    },
    // ── Toggle multi-select ─────────────────────────────────────────
    toggleSubsTerm(term, checked) {
      var s = new Set(this.subsTerms);
      if (checked) s.add(term); else s.delete(term);
      this.subsTerms = Array.from(s);
      // Term change invalidates both the dept dropdown (term-narrowed)
      // and the middle column (different rows match).
      this._refreshDeptCache();
      this.rebuildSubsFiltered();
    },
    toggleSubsDept(dept, checked) {
      var s = new Set(this.subsDepts);
      if (checked) s.add(dept); else s.delete(dept);
      this.subsDepts = Array.from(s);
      this.rebuildSubsFiltered();
    },
    // ── Filter middle column (debounced SQL query) ───────────────────
    rebuildSubsFiltered() {
      var self = this;
      clearTimeout(this._subsFilterTimer);
      this._subsFilterTimer = setTimeout(function () {
        var filters = {
          terms: self.subsTerms,
          depts: self.subsDepts,
          title: self.subsSearchTitle,
          teacher: self.subsSearchTeacher,
        };
        self.subsFiltered = ICS.db.searchAllCourses(filters, self.subsLimit);
        self.subsFilteredTotal = ICS.db.countAllCourses(filters);
      }, 150);
    },
    // ── Per-column multi-select ──────────────────────────────────────
    _toggleSel(arr, id, checked) {
      var cid = String(id);
      var s = new Set(arr.map(String));
      if (checked) s.add(cid); else s.delete(cid);
      return Array.from(s);
    },
    toggleSelLeft(id, checked) {
      this.subsSelLeft = this._toggleSel(this.subsSelLeft, id, checked);
    },
    toggleSelMiddle(id, checked) {
      this.subsSelMiddle = this._toggleSel(this.subsSelMiddle, id, checked);
    },
    toggleSelRight(id, checked) {
      this.subsSelRight = this._toggleSel(this.subsSelRight, id, checked);
    },
    // ── Triangle-arrow operations ────────────────────────────────────
    moveToSubscribed() {
      var target = new Set(this.subscribedIds.map(String));
      var selected = this.subsSelMiddle;
      for (var i = 0; i < selected.length; i++) target.add(selected[i]);
      this.subscribedIds = Array.from(target);
      this.subsSelMiddle = [];
      this._refreshSubscribedCache();
    },
    moveFromSubscribed() {
      var target = new Set(this.subscribedIds.map(String));
      var selected = this.subsSelLeft;
      for (var i = 0; i < selected.length; i++) target.delete(selected[i]);
      this.subscribedIds = Array.from(target);
      this.subsSelLeft = [];
      this._refreshSubscribedCache();
    },
    moveToSingleRun() {
      var target = new Set(this.singleRunIds.map(String));
      var selected = this.subsSelMiddle;
      for (var i = 0; i < selected.length; i++) target.add(selected[i]);
      this.singleRunIds = Array.from(target);
      this.subsSelMiddle = [];
      this._refreshSingleRunCache();
    },
    moveFromSingleRun() {
      var target = new Set(this.singleRunIds.map(String));
      var selected = this.subsSelRight;
      for (var i = 0; i < selected.length; i++) target.delete(selected[i]);
      this.singleRunIds = Array.from(target);
      this.subsSelRight = [];
      this._refreshSingleRunCache();
    },
    // ── Save left column to GitHub Secret ────────────────────────────
    async saveSubscriptions() {
      if (this.subsSaving || this.courseDeleteBusy) return;
      var creds = _loadCreds();
      if (!creds?.token) {
        this.subsError = "此操作需要管理授权，请在设置中填写 GitHub PAT。";
        return;
      }
      if (!this.repoOwner || !this.repoName) {
        this.subsError = "Repo owner/name 未设置，请到 Settings 配置。";
        return;
      }
      this.subsSaving = true;
      this.subsError = "";
      try {
        var written = await ICS.github.setCourseIdsSecret(
          this.repoOwner, this.repoName, creds.token, this.subscribedIds,
        );
        this._toast(
          "已保存 " + written.split(",").filter(Boolean).length + " 门课到 COURSE_IDS secret",
          "success",
        );
        try {
          sessionStorage.setItem(
            _subscriptionCacheKey(this.repoOwner, this.repoName),
            JSON.stringify(this.subscribedIds),
          );
        } catch {}
      } catch (e) {
        this.subsError = e?.message || "保存失败";
      } finally {
        this.subsSaving = false;
      }
    },
    // ── Single-run (right column) ────────────────────────────────────
    async runSingleRunWorkflow() {
      if (this.singleRunTriggering) return;
      if (!this.singleRunIds.length) {
        this._toast("单次运行列表为空", "error");
        return;
      }
      var creds = _loadCreds();
      if (!creds?.token) {
        this.subsError = "此操作需要管理授权，请在设置中填写 GitHub PAT。";
        return;
      }
      this.singleRunTriggering = true;
      this.subsError = "";
      try {
        await ICS.github.triggerSingleRunWorkflow(
          this.repoOwner, this.repoName, "main", creds.token,
          this.singleRunIds, this.singleRunUseOfficial, creds.dbkey,
        );
        this._toast(
          "已触发单次运行，处理 " + this.singleRunIds.length + " 门课。请到 Actions 查看进度",
          "success",
        );
        // Clear the basket
        this.singleRunIds = [];
        this.subsSelRight = [];
        this._refreshSingleRunCache();
      } catch (e) {
        this.subsError = e?.message || "触发失败";
      } finally {
        this.singleRunTriggering = false;
      }
    },

    _toast(msg, type) {
      this.toast = msg; this.toastType = type || "success";
      setTimeout(() => { this.toast = null; }, 3000);
    },

    snippet(s, n) { return ICS.render.plainSnippet(s, n); },
    searchPreview(el, text, query) {
      if (/[$]|\\[([]/.test(text || "")) ICS.render.mathPreview(el, text, query);
      else el.innerHTML = _highlightSnippet(text, query);
    },
    relTime(s) { return _relativeTime(s); },
  }));
});
