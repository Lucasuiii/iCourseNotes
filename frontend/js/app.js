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
    merge(instance, S.freshSession());
    merge(instance, S.initialUiState());
    merge(instance, ICS.appNavigation?.methods());
    merge(instance, ICS.appFeatures?.methods());
    merge(instance, {
      async init() {
        S.purgeLegacyPersistentSecrets();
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
        await this._loadDB(creds, false, this.useOffline);
      },

      async _loadDB(creds, fromSetup = false, offline = false) {
        if (this.marksDirty) { this._toast("请先同步批注再重新加载", "error"); return; }
        this.rememberPosition();
        ICS.webMarks?.reset();
        this.view = "loading";
        this.error = null;
        const { repoOwner: owner, repoName: repo, dataBranch: branch } = this;
        try {
          const savedAt = await ICS.appLoader.loadDatabase({
            offline,
            owner,
            repo,
            branch,
            creds,
            onProgress: message => { this.loadingMsg = message; },
          });
          this.offline = offline;
          this.useOffline = offline;
          this.snapshotTime = savedAt ? new Date(savedAt).toLocaleString() : "";
          this.syncStatus = { notes: { ok: true, status: offline ? "offline" : "synced",
            message: offline ? "离线只读" : "笔记已同步" } };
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
