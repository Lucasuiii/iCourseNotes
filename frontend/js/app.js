/**
 * Alpine.js entry point — composes state, loader, navigation, and feature slices.
 */
document.addEventListener("alpine:init", () => {
  const S = ICS.appState;
  const merge = (target, slice) => {
    if (slice) Object.defineProperties(target, Object.getOwnPropertyDescriptors(slice));
    return target;
  };

  Alpine.data("app", () => {
    const instance = {};
    const minute = 60_000;
    let watch = null, timer;
    function schedule(delay) {
      clearTimeout(timer);
      if (watch && !document.hidden) timer = setTimeout(() => watch?.check(), delay);
    }
    merge(instance, S.freshSession());
    merge(instance, S.initialUiState());
    merge(instance, ICS.appNavigation?.methods());
    merge(instance, ICS.appFeatures?.methods());
    merge(instance, {
      async init() {
        S.purgeLegacyPersistentSecrets();
        this._bindNoteChecks();
        this.useOffline = this.cacheEnabled && !navigator.onLine;
        window.addEventListener("offline", () => {
          if (this.view === "setup" && this.cacheEnabled) this.useOffline = true;
        });
        if ('serviceWorker' in navigator && window.isSecureContext) {
          navigator.serviceWorker.register('./sw.js', {updateViaCache:'none'})
            .then(() => navigator.serviceWorker.ready)
            .then(() => { this.shellReady = true; })
            .catch(() => { this.shellError = true; });
        }
        this._mountReader();
        this._bindAppListeners();
        S.applyThemeToDocument(this.themeMode);
        S.applyScaleToDocument(this.readerScale);
        const detected = ICS.github.detectRepo();
        const settings = S.loadSettings();
        this.repoOwner = settings.owner || (detected?.owner ?? "");
        this.repoName = settings.repo || (detected?.repo ?? "");
        this.dataBranch = settings.branch || "data";
        const creds = S.loadCreds();
        if (!creds) { this.view = "setup"; return; }
        await this._loadDB(creds, {offline: this.useOffline, preferLocal: true});
      },

      _bindNoteChecks() {
        const resume = () => {
          if (!watch || document.hidden) return;
          const age = Date.now() - watch.checked;
          if (age >= 5 * minute || this.checkFailed) void this.checkNotes();
          else schedule(15 * minute - age);
        };
        document.addEventListener("visibilitychange", resume);
        window.addEventListener("pageshow", resume);
        window.addEventListener("online", resume);
      },

      stopNoteChecks() {
        watch = null;
        clearTimeout(timer);
        this.notesUpdated = this.checkFailed = false;
      },

      async checkNotes() {
        const active = watch;
        if (!active || active.busy || document.hidden) return;
        active.busy = true;
        try {
          const manifest = await ICS.github.fetchShardManifest(active.owner, active.repo, active.branch, active.token);
          if (watch !== active) return;
          active.checked = Date.now();
          this.checkFailed = false;
          const changed = active.version !== ICS.appLoader.versionOf(manifest);
          if (changed && !this.notesUpdated && this.view === "detail" && !this.marksDirty) {
            this._toast("笔记有更新，可回到课程页刷新");
          }
          this.notesUpdated = changed;
          this.syncStatus.notes = changed
            ? { ok: true, status: "outdated", message: "笔记有更新" }
            : { ok: true, status: "synced", message: "笔记已同步" };
        } catch {
          if (watch === active) {
            this.checkFailed = true;
            this.syncStatus.notes = { ok: false, status: "failed", message: "暂时无法检查更新" };
          }
        } finally {
          active.busy = false;
          if (watch === active) schedule(15 * minute);
        }
      },

      async _loadDB(creds, {fromSetup = false, offline = false, preferLocal = false} = {}) {
        if (this.marksDirty) { this._toast("请先同步批注再重新加载", "error"); return; }
        this.stopNoteChecks();
        this.rememberPosition();
        ICS.webMarks?.reset();
        this.view = "loading";
        this.error = null;
        const { repoOwner: owner, repoName: repo, dataBranch: branch } = this;
        try {
          const { savedAt, version, local } = await ICS.appLoader.loadDatabase({
            offline, preferLocal,
            owner,
            repo,
            branch,
            creds,
            onProgress: message => { this.loadingMsg = message; },
          });
          this.offline = offline;
          this.useOffline = offline;
          this.snapshotTime = savedAt ? new Date(savedAt).toLocaleString() : "";
          this.syncStatus = { notes: { ok: true, status: offline ? "offline" : local ? "cached" : "synced",
            message: offline ? "离线只读" : local ? "本机副本" : "笔记已同步" } };
          this.startNavigation();
          this._readerPositions.clear();
          this.readingScope = JSON.stringify([owner.toLowerCase(), repo.toLowerCase(), branch]);
          this.restoreReading();
          this.currentCourse = this.currentLecture = null;
          this.lectures = [];
          this.currentPptPages = [];
          this.searchResults = [];
          this.searchQuery = "";
          this.searchSelectedCourseIds = [];
          this.sidebarExpandedCourses = {};
          this.loadCourses(true);
          this.sidebarLecturesMap = {};
          if (fromSetup) {
            S.saveCreds(creds);
            S.saveSettings({ owner, repo, branch });
          }
          this._reader?.clear();
          this.view = "courses";
          void ICS.webMarks?.connect(this, creds, local);
          if (!offline) {
            watch = { check: () => this.checkNotes(), owner, repo, branch, token: creds.token, version, checked: local ? 0 : Date.now() };
            if (local) void this.checkNotes();
            else schedule(15 * minute);
          }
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

      async refresh() {
        const c = S.loadCreds();
        if (c && await this._loadDB(c)) this._toast("已刷新", "success");
      },

      _toast(msg, type) {
        this.toast = msg;
        this.toastType = type || "success";
        setTimeout(() => { this.toast = null; }, 3000);
      },
    });
    return instance;
  });
});
