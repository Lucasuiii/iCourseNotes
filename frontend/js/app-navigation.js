/* Navigation, course ordering, sidebar state, appearance controls, and shared reader lifecycle. */
window.ICS = window.ICS || {};
window.ICS.appNavigation = (() => {
  const S = window.ICS.appState;
  const DETAIL_VIEW_CYCLE = ["summary", "transcript", "ppt"];
  const DETAIL_VIEW_LABEL = { summary: "摘要", transcript: "转录", ppt: "PPT 识别" };

  function methods() {
    return {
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
        } else if (view === "lectures" && params.courseId) {
          this.currentCourse = this.courses.find(x => x.course_id === params.courseId)
            || { course_id: params.courseId, title: "...", teacher: "" };
          this.lectures = ICS.db.getLectures(params.courseId);
          this.sidebarLecturesMap = Object.assign({}, this.sidebarLecturesMap, {
            [String(params.courseId)]: this.lectures,
          });
        } else if (view === "detail" && params.subId) {
          this.currentLecture = ICS.db.getLecture(params.subId);
          this.currentPptPages = this.currentLecture ? ICS.db.getPptPages(this.currentLecture.sub_id) : [];
          if (this.currentLecture) {
            const cid = String(this.currentLecture.course_id);
            if (!this.currentCourse || String(this.currentCourse.course_id) !== cid) {
              this.currentCourse = this.courses.find(x => String(x.course_id) === cid)
                || {
                  course_id: cid,
                  title: this.currentLecture.course_title || "",
                  teacher: this.currentLecture.teacher || "",
                };
              this.lectures = ICS.db.getLectures(cid);
            }
            this.sidebarLecturesMap = Object.assign({}, this.sidebarLecturesMap, { [cid]: this.lectures });
            this.sidebarExpandedCourses = Object.assign({}, this.sidebarExpandedCourses, { [cid]: true });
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

      goBack() {
        const p = this._history.pop();
        if (p) this._go(p.view, { courseId: p.courseId, subId: p.lectureId });
        else this._go("courses");
      },

      openCourse(id) { this.navigate("lectures", { courseId: id }); },
      openLecture(id) { this.navigate("detail", { subId: id }); },

      _currentLectureIndex() {
        if (!this.currentLecture || !this.lectures) return -1;
        return this.lectures.findIndex(l => String(l.sub_id) === String(this.currentLecture.sub_id));
      },
      prevLecture() {
        const i = this._currentLectureIndex();
        return i > 0 ? this.lectures[i - 1] : null;
      },
      nextLecture() {
        const i = this._currentLectureIndex();
        return (i >= 0 && i + 1 < this.lectures.length) ? this.lectures[i + 1] : null;
      },
      gotoPrevLecture() {
        const lec = this.prevLecture();
        if (lec) this._go("detail", { subId: lec.sub_id });
      },
      gotoNextLecture() {
        const lec = this.nextLecture();
        if (lec) this._go("detail", { subId: lec.sub_id });
      },

      _courseOrderKey() {
        return S.LS_PREFIX + "courseOrder:" + JSON.stringify([
          this.repoOwner.toLowerCase(), this.repoName.toLowerCase(), this.dataBranch,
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
          return Number(this.isStarred(second)) - Number(this.isStarred(first))
            || (ranks.get(first) ?? ranks.size) - (ranks.get(second) ?? ranks.size);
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

      isStarred(courseId) {
        return this.starred.has(String(courseId));
      },
      toggleStar(courseId) {
        const cid = String(courseId);
        if (this.starred.has(cid)) this.starred.delete(cid);
        else this.starred.add(cid);
        S.saveStarred(this.starred);
        this.courses = this._sortCoursesByStar(this.courses);
      },

      setDetailView(mode) {
        if (!DETAIL_VIEW_CYCLE.includes(mode)) return;
        this.detailView = mode;
        this.$nextTick?.(() => {
          this._reader?.setOutlineEnabled(this.detailView === "summary");
        });
      },
      cycleDetailView() {
        let idx = DETAIL_VIEW_CYCLE.indexOf(this.detailView);
        if (idx === -1) idx = 0;
        this.setDetailView(DETAIL_VIEW_CYCLE[(idx + 1) % DETAIL_VIEW_CYCLE.length]);
      },
      nextDetailViewLabel() {
        let idx = DETAIL_VIEW_CYCLE.indexOf(this.detailView);
        if (idx === -1) idx = 0;
        const next = DETAIL_VIEW_CYCLE[(idx + 1) % DETAIL_VIEW_CYCLE.length];
        return "切换到" + DETAIL_VIEW_LABEL[next];
      },
      formatPptTimestamp(sec) { return S.formatTimestamp(sec); },

      isDarkTheme() {
        return this.themeMode === "dark" || (this.themeMode === "system" && this.systemDark);
      },
      setThemeMode(mode) {
        this.themeMode = (mode === "light" || mode === "dark") ? mode : "system";
        S.applyThemeToDocument(this.themeMode);
        this._reader?.setTheme(this.themeMode);
        const prefs = S.loadUiPrefs();
        if (this.themeMode === "system") delete prefs.theme;
        else prefs.theme = this.themeMode;
        S.saveUiPrefs(prefs);
      },
      setAccentMode(name) {
        const next = S.VALID_ACCENTS.includes(name) ? name : "clay";
        this.accentMode = next;
        S.applyAccentToDocument(next);
        this._reader?.setAccent(next);
        const prefs = S.loadUiPrefs();
        if (next === "clay") delete prefs.accent;
        else prefs.accent = next;
        S.saveUiPrefs(prefs);
      },
      toggleTheme() {
        this.setThemeMode(this.isDarkTheme() ? "light" : "dark");
      },
      toggleTocDrawer() {
        if (!this.tocDrawerActive) return;
        this._reader?.toggleToc();
      },
      setReaderScale(scale) {
        const numeric = S.VALID_SCALES.includes(Number(scale)) ? Number(scale) : 1;
        this.readerScale = numeric;
        this.fontMenuOpen = false;
        S.applyScaleToDocument(numeric);
        const prefs = S.loadUiPrefs();
        prefs.scale = numeric;
        S.saveUiPrefs(prefs);
        this.$nextTick?.(() => {
          this._reader?.setScale(numeric);
        });
      },

      toggleSidebar() {
        this.sidebarOpen = !this.sidebarOpen;
        if (this.isWideDesktop) {
          const prefs = S.loadUiPrefs();
          prefs.sidebarOpen = this.sidebarOpen;
          S.saveUiPrefs(prefs);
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
        const cid = String(courseId);
        const nextOpen = !this.sidebarExpandedCourses[cid];
        this.sidebarExpandedCourses = Object.assign({}, this.sidebarExpandedCourses, { [cid]: nextOpen });
        if (nextOpen && !this.sidebarLecturesMap[cid] && ICS.db && typeof ICS.db.getLectures === "function") {
          this.sidebarLecturesMap = Object.assign({}, this.sidebarLecturesMap, {
            [cid]: ICS.db.getLectures(courseId),
          });
        }
      },
      sidebarLecturesFor(courseId) {
        const cid = String(courseId);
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

      _mountReader() {
        if (this._reader || typeof window === "undefined" || !window.ICSReader) return;
        const pane = document.getElementById("reader-pane");
        const page = document.getElementById("page");
        const content = document.getElementById("content");
        if (!pane || !page || !content) return;
        const self = this;
        const reader = window.ICSReader.mount({
          pane,
          page,
          content,
          empty: null,
          toc: document.getElementById("toc"),
          tocToggle: document.getElementById("toc-toggle"),
          progress: document.getElementById("progress"),
          hostsTocToggle: true,
          isActive() { return self.view === "detail"; },
          isOutlineEnabled() { return self.view === "detail" && self.detailView === "summary"; },
          onCourseClick() { if (self.currentCourse) self.openCourse(self.currentCourse.course_id); },
          onEvent(msg) {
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
          date: S.extractIsoDate(lec),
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
        const payload = this._toReaderNote(this.currentLecture);
        const opts = ICS.webMarks?.readerOptions
          ? ICS.webMarks.readerOptions(this.currentLecture)
          : { readerID: payload.id, relatedLookup: true, readOnly: true, allAnnotations: [] };
        opts.position = this._readerPositions.get(payload.id) || null;
        const prev = this.prevLecture();
        const next = this.nextLecture();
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
        const self = this;
        if (typeof window.matchMedia === "function") {
          const mq = window.matchMedia("(prefers-color-scheme: dark)");
          const onScheme = e => { self.systemDark = !!e.matches; };
          if (typeof mq.addEventListener === "function") mq.addEventListener("change", onScheme);
        }
        window.addEventListener("resize", () => {
          const wide = window.innerWidth >= 1280;
          if (wide !== self.isWideDesktop) {
            self.isWideDesktop = wide;
            if (!wide) self.sidebarOpen = false;
          }
          if (self.view === "detail") self._reader?.layout();
        });
        window.addEventListener("keydown", e => {
          if (e.key === "Escape") {
            self.fontMenuOpen = false;
            self.appearanceMenuOpen = false;
            if (!self.isWideDesktop && self.sidebarOpen) self.sidebarOpen = false;
            if (self.exportDialogOpen) self.closeExportDialog();
            if (self.deleteDialogOpen) self.closeDeleteDialog();
          }
        });
      },

      courseTint(courseId) { return S.courseTint(courseId); },
      lectureShortDate(lec) {
        const iso = S.extractIsoDate(lec);
        return iso ? S.chineseDate(iso) : (lec?.sub_title || "Untitled");
      },
      lectureWeekday(lec) { return S.weekdayFromIso(S.extractIsoDate(lec)); },
      lectureSession(lec) { return S.lectureSessionLabel(lec); },
      lectureEditorialTitle(lec) {
        if (!lec) return "";
        const iso = S.extractIsoDate(lec);
        const session = S.lectureSessionLabel(lec);
        if (iso) return S.chineseDate(iso) + (session ? "　" + session : "");
        return lec.sub_title || "Untitled";
      },
      snippet(s, n) { return ICS.render.plainSnippet(s, n); },
      searchPreview(el, text, query) {
        if (/[$]|\\[([]/.test(text || "")) ICS.render.mathPreview(el, text, query);
        else el.innerHTML = S.highlightSnippet(text, query);
      },
      relTime(s) { return S.relativeTime(s); },
    };
  }

  return { methods };
})();
