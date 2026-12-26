/* Navigation, course ordering, sidebar state, appearance controls, and shared reader lifecycle. */
window.ICS = window.ICS || {};
window.ICS.appNavigation = (() => {
  const S = window.ICS.appState;
  const DETAIL_VIEWS = ["summary", "transcript", "ppt"];

  function methods() {
    return {
      get readingPrefix() {
        return S.LS_PREFIX + "reading:" + location.pathname.replace(/\/index\.html$/, "/") + ":";
      },
      get readingKey() {
        return this.readingPrefix + this.readingScope;
      },
      clearReading() {
        this._readerPositions.clear();
        this.lastLecture = null;
        try {
          for (const key of Object.keys(localStorage)) {
            if (key.startsWith(this.readingPrefix)) localStorage.removeItem(key);
          }
        } catch {}
      },
      restoreReading() {
        this.lastLecture = null;
        this.returnPoint = null;
        this._searchTarget = null;
        if (!this.cacheEnabled) return;
        try {
          const rows = JSON.parse(localStorage.getItem(this.readingKey) || "[]");
          for (const [id, index, offset, fraction] of rows) {
            if (!/^data:\d+$/.test(id) || !Number.isInteger(index) ||
                !Number.isFinite(offset) || !(fraction >= 0 && fraction <= 1)) continue;
            this._readerPositions.set(id, {index, offset, fraction});
          }
          const last = [...this._readerPositions.keys()].pop();
          if (last) this.setLastLecture(ICS.db.getLecture(last.slice(5)));
        } catch { /* Local state can be missing or invalid. */ }
      },
      setLastLecture(row) {
        this.lastLecture = row?.summary ? {sub_id:row.sub_id, title:row.sub_title, course:row.course_title} : null;
      },
      savePosition(id, position) {
        if (!position || id !== "data:" + this.currentLecture?.sub_id ||
            this.view !== "detail" || this.detailView !== "summary" || this.summaryOpen) return;
        this._readerPositions.delete(id);
        this._readerPositions.set(id, position);
        if (!this.cacheEnabled || !this.readingScope) return;
        // Never store heading text or notes in browser preferences.
        const rows = [...this._readerPositions].slice(-64).map(([key, p]) => [key, p.index, p.offset, p.fraction]);
        try { localStorage.setItem(this.readingKey, JSON.stringify(rows)); } catch {}
      },
      rememberPosition() {
        if (this.view === "detail" && this.currentLecture && this._reader) {
          this.savePosition("data:" + this.currentLecture.sub_id, this._reader.currentPosition());
        }
      },
      get courseTerms() {
        return this.courseGroups.map(group => group.term);
      },
      get visibleGroups() {
        return this.courseGroups.filter(group => !this.term || group.term === this.term);
      },
      get courseGroups() {
        const groups = new Map();
        for (const course of this.courses) {
          if (!groups.has(course.term)) groups.set(course.term, []);
          groups.get(course.term).push(course);
        }
        return Array.from(groups.keys()).sort().reverse().map(term => ({
          term, label: this.termLabel(term), courses: groups.get(term),
        }));
      },
      termLabel(term) {
        const m = /^(\d{4})-(\d{4})(1|2|暑期)$/.exec(term);
        return m ? m[1] + "–" + m[2] + " " + ({1:"秋季",2:"春季","暑期":"暑期"})[m[3]] : "其他";
      },
      loadCourses(resetTerm = false) {
        this.courses = this._sortCoursesByStar(ICS.db.getCourses());
        const terms = new Map((ICS.db.getCoursesByIds?.(this.courses.map(c => c.course_id)) || [])
          .map(c => [String(c.course_id), c.term]));
        for (const c of this.courses) {
          const known = terms.get(String(c.course_id));
          const date = /^(\d{4})-(\d{2})/.exec(c.last_date || "");
          if (this.termLabel(known) !== "其他") c.term = known;
          else if (date) {
            const month = Number(date[2]), year = Number(date[1]) - Number(month < 8);
            c.term = year + "-" + (year+1) + (month === 1 || month >= 8 ? "1" : "2");
          } else c.term = "0";
        }
        if (resetTerm || (this.term && !this.courseTerms.includes(this.term))) {
          this.term = "";
        }
      },
      markReturnPoint() {
        if (this.view !== "detail" || !this.currentLecture || this.detailView !== "summary" || this.summaryOpen) return;
        this.returnPoint = { id: this.currentLecture.sub_id, position: this._reader.currentPosition(), depth: this._historyIndex };
      },
      returnToReading() {
        const point = this.returnPoint;
        if (!point) return;
        if (point.depth < this._historyIndex) return this.visitHistory(point.depth);
        this.restorePoint(point);
      },
      restorePoint(point) {
        this.returnPoint = null;
        this._readerPositions.set("data:" + point.id, point.position);
        this._go("detail", {subId:point.id, restoring:true});
      },
      openSearch() {
        if (this.view !== "search") {
          this.markReturnPoint();
          this.navigate("search");
        }
        this.$nextTick(() => document.getElementById("note-search")?.focus());
      },
      // Browser history carries only an opaque session marker and cursor.
      // Course IDs, search terms and return points stay in this unlocked tab.
      startNavigation() {
        this._history = [];
        this._historyIndex = 0;
        this._historySession = "";
        if (!this._appListenersBound) return;
        try {
          const session = crypto.randomUUID();
          history.replaceState({session, index:0}, "");
          this._historySession = session;
        } catch { /* Embedded previews can disallow the History API. */ }
      },
      currentRoute() {
        return { view:this.view, courseId:this.currentCourse?.course_id,
          subId:this.currentLecture?.sub_id, search:this._searchTarget };
      },
      navigate(view, params) {
        this._history.length = this._historyIndex;
        this._history.push(this.currentRoute());
        this._historyIndex++;
        if (this._historySession) {
          try { history.pushState({session:this._historySession, index:this._historyIndex}, ""); }
          catch { this._historySession = ""; }
        }
        this._go(view, params);
      },
      visitHistory(index) {
        if (this._historySession && history.state?.session === this._historySession) {
          history.go(index - this._historyIndex);
        } else this.showHistory(index);
      },
      showHistory(index) {
        const route = this._history[index];
        if (!route || index === this._historyIndex) return;
        this._history[this._historyIndex] = this.currentRoute();
        this._historyIndex = index;
        if (route.view === "detail" && this.returnPoint?.depth === index) {
          this.restorePoint(this.returnPoint);
        } else this._go(route.view, route);
      },

      _go(view, params) {
        if (!params?.restoring) this.rememberPosition();
        if (this.view === "detail") window.ICSAnnotations?.closeSummary();
        this.readingFocus = false;
        if (!["detail", "search"].includes(view)) this.returnPoint = null;
        this._searchTarget = params?.search || null;
        if (!this.isWideDesktop) this.sidebarOpen = false;
        params = params || {};
        this.managingCourses = false;
        this.error = null;
        this.fontMenuOpen = false;
        if (view === "courses") {
          this.loadCourses();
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
          const field = this._searchTarget?.field;
          this.detailView = field === "transcript" ? "transcript" : field === "ocr" ? "ppt" : "summary";
          if (this.term && this.currentCourse?.term) this.term = this.currentCourse.term;
          this.setLastLecture(this.currentLecture);
        }
        this.view = view;
        if (view !== "lectures") this.exportDialogOpen = false;
        if (view !== "detail") {
          this.tocDrawerActive = false;
          this.tocDrawerOpen = false;
          this._reader?.clear();
          window.scrollTo(0, 0);
        } else {
          this.$nextTick?.(() => this._loadIntoReader());
        }
      },

      goBack() {
        if (this.summaryOpen) { window.ICSAnnotations.closeSummary(); return; }
        if (this._historyIndex > 0) this.visitHistory(this._historyIndex - 1);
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
        const ranks = new Map();
        for (const id of order) {
          if (typeof id !== "string" && (typeof id !== "number" || !Number.isFinite(id))) continue;
          const key = String(id);
          if (!ranks.has(key)) ranks.set(key, ranks.size);
        }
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
      canMoveCourse(id, target) {
        if (id == null || String(id) === String(target) || this.isStarred(id) !== this.isStarred(target)) return false;
        const find = key => this.courses.find(c => String(c.course_id) === String(key));
        const from = find(id), to = find(target);
        return !!from && !!to && from.term === to.term;
      },
      allowCourseDrop(event, id) {
        if (!this.canMoveCourse(this.draggingCourse, id)) return;
        event.preventDefault();
        this.courseDropTarget = String(id);
      },
      endCourseDrag() {
        this.draggingCourse = this.courseDropTarget = null;
      },
      moveCourse(id, target) {
        this.endCourseDrag();
        if (!this.canMoveCourse(id, target)) return;
        const from = this.courses.findIndex(c => String(c.course_id) === String(id));
        const to = this.courses.findIndex(c => String(c.course_id) === String(target));
        const next = this.courses.slice();
        next.splice(to, 0, next.splice(from, 1)[0]);
        this.courses = next;
        this.hasManualOrder = true;
        try { localStorage.setItem(this._courseOrderKey(), JSON.stringify(next.map(c => String(c.course_id)))); }
        catch { this._toast("顺序仅在本页生效", "error"); }
      },
      resetCourseOrder() {
        try { localStorage.removeItem(this._courseOrderKey()); } catch {}
        this.loadCourses();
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
        if (!DETAIL_VIEWS.includes(mode)) return;
        this.rememberPosition();
        this._searchTarget = null;
        document.querySelectorAll('[data-reader-slot="alt-views"] mark').forEach(el => el.replaceWith(el.textContent));
        this.detailView = mode;
        this.$nextTick?.(() => {
          this._reader?.setOutlineEnabled(this.detailView === "summary");
          if (mode === "summary") {
            this._reader?.openLocation?.({position:this._readerPositions.get("data:" + this.currentLecture.sub_id)});
          } else window.scrollTo(0, 0);
        });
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
              self.savePosition(msg.readerID, msg.position);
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
          // Web renders secondary material in dedicated views, outside the summary.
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
        opts.supplement = this.detailView !== "summary";
        opts.touchSelection = navigator.maxTouchPoints > 0;
        const target = this._searchTarget;
        if (target && this.detailView === "summary") opts.request = {query:target.query, firstMatch:true};
        const prev = this.prevLecture();
        const next = this.nextLecture();
        this._reader.setNeighbors({
          previous: prev ? this.lectureEditorialTitle(prev) : null,
          next: next ? this.lectureEditorialTitle(next) : null,
        });
        this._reader.setOutlineEnabled(this.detailView === "summary");
        this._reader.load(payload, opts);
        if (this.detailView === "summary") {
          this.savePosition(payload.id, opts.position || {index:-1, offset:0, fraction:0});
        } else {
          window.scrollTo(0, 0);
          if (target) this.$nextTick(() => this.locateSupplement(target.query));
        }
      },

      locateSupplement(query) {
        const nodes = document.querySelectorAll(this.detailView === "ppt" ? ".ppt-page-card pre" : ".transcript-prose");
        for (const el of nodes) {
          const text = el.textContent;
          const start = text.toLowerCase().indexOf(query.toLowerCase());
          if (start < 0) continue;
          const mark = document.createElement("mark");
          mark.textContent = text.slice(start, start + query.length);
          el.replaceChildren(text.slice(0,start), mark, text.slice(start + query.length));
          mark.scrollIntoView({block:"center"});
          break;
        }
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
          const wide = S.wideReader();
          if (wide !== self.isWideDesktop) {
            self.isWideDesktop = wide;
            self.sidebarOpen = wide && S.loadUiPrefs().sidebarOpen !== false;
          }
          if (self.view === "detail") self._reader?.layout();
        });
        // Only a deliberate swipe should hide the controls. Programmatic
        // jumps (e.g. search, headings and restoration) also emit scroll.
        let startY = null;
        window.addEventListener("touchstart", event => {
          startY = event.touches.length === 1 && event.target.closest?.("#prose") &&
            !self.tocDrawerOpen && !self.sidebarOpen && !self.fontMenuOpen
            ? event.touches[0].clientY : null;
        }, {passive:true});
        window.addEventListener("touchend", event => {
          if (startY === null || self.view !== "detail" || !event.changedTouches.length) return;
          const distance = startY - event.changedTouches[0].clientY;
          startY = null;
          if (Math.abs(distance) > 36) self.readingFocus = distance > 0 && window.scrollY > 80;
        }, {passive:true});
        window.addEventListener("scroll", () => {
          if (window.scrollY < 50) self.readingFocus = false;
        }, {passive:true});
        window.addEventListener("popstate", event => {
          if (!self._historySession || event.state?.session !== self._historySession) return;
          if (["setup","error","loading"].includes(self.view)) return;
          self.showHistory(event.state.index);
        });
        window.addEventListener("pagehide", () => self.rememberPosition());
        document.addEventListener("visibilitychange", () => { if (document.hidden) self.rememberPosition(); });
        window.addEventListener("keydown", e => {
          if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k" &&
              ["courses","lectures","detail","search"].includes(self.view) &&
              !document.querySelector("dialog[open]") && !self.exportDialogOpen && !self.deleteDialogOpen) {
            e.preventDefault();
            self.openSearch();
          }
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
