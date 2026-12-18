/* Page interactions: search, export, deletion, three-column subscriptions, and auth setup. */
window.ICS = window.ICS || {};
window.ICS.appFeatures = (() => {
  const S = window.ICS.appState;
  const TERM_COLORS = [
    "term-badge term-badge-0",
    "term-badge term-badge-1",
    "term-badge term-badge-2",
    "term-badge term-badge-3",
    "term-badge term-badge-4",
    "term-badge term-badge-5",
    "term-badge term-badge-6",
  ];

  function methods() {
    return {
      /* ── Export ── */
      getExportableLectures() {
        return (this.lectures || []).filter(lec => !lec.deleted_at && lec.summary && lec.summary.trim());
      },
      openExportDialog(subId) {
        const list = this.getExportableLectures();
        if (!list.length) { this._toast("No summarized lectures to export", "error"); return; }
        this.includeMarks = false;
        this.exportSelection = {};
        list.forEach(lec => { this.exportSelection[lec.sub_id] = !subId || String(lec.sub_id) === String(subId); });
        this.exportDialogOpen = true;
      },
      selectedExportLectures() {
        return this.getExportableLectures().filter(lec => this.exportSelection[lec.sub_id])
          .map(lec => {
            const full = ICS.db.getLecture(lec.sub_id);
            if (!full || full.deleted_at || !full.summary?.trim()) {
              throw new Error("选中的课次数据不可用，请重新加载后再导出：" + (lec.sub_title || lec.sub_id));
            }
            if (full.course_id != null && String(full.course_id) !== String(this.currentCourse?.course_id)) {
              throw new Error("选中的课次与当前课程不一致，请重新加载后再导出");
            }
            return this.includeMarks ? ICS.webMarks.withNotes(full) : full;
          })
          .sort((a, b) => String(a.date || "").localeCompare(String(b.date || "")) || String(a.sub_id).localeCompare(String(b.sub_id)));
      },
      downloadSelectedMarkdown() {
        try {
          ICS.exports.downloadMarkdown(this.currentCourse, this.selectedExportLectures());
          this._toast("已下载笔记；有配图时同时打包图片", "success");
        } catch (e) { this._toast(e.message || "下载失败", "error"); }
      },
      printSelectedPdf() {
        try { ICS.exports.openPrint(this.currentCourse, this.selectedExportLectures()); }
        catch (e) { this._toast(e.message || "无法打开打印预览", "error"); }
      },
      async downloadSeparatePdfs() {
        if (this.downloadingPdfs) return;
        this.downloadingPdfs = true;
        try {
          await ICS.pdfDownloads.download(this.currentCourse, this.selectedExportLectures(),
            message => { this.pdfDownloadProgress = message; });
        } catch (e) { this._toast(e.message || "PDF 生成失败", "error"); }
        finally { this.downloadingPdfs = false; this.pdfDownloadProgress = ""; }
      },
      closeExportDialog() {
        if (this.exportingPdf || this.downloadingPdfs) return;
        this.exportDialogOpen = false;
      },
      isLectureSelected(subId) { return !!this.exportSelection[subId]; },
      toggleLectureSelection(subId, checked) { this.exportSelection[subId] = !!checked; },
      setExportAll(checked) {
        this.getExportableLectures().forEach(lec => { this.exportSelection[lec.sub_id] = !!checked; });
      },
      isExportAllSelected() {
        const list = this.getExportableLectures();
        return list.length > 0 && list.every(lec => this.exportSelection[lec.sub_id]);
      },
      selectedExportCount() {
        return this.getExportableLectures().filter(lec => this.exportSelection[lec.sub_id]).length;
      },
      async exportSelectedToPdf() {
        if (this.offline) return this._toast("离线副本只支持阅读，请先联网刷新", "error");
        if (this.exportingPdf) return;
        const selected = this.getExportableLectures().filter(lec => this.exportSelection[lec.sub_id]);
        if (!selected.length) {
          this._toast("Please select at least one lecture", "error");
          return;
        }
        const creds = S.loadCreds();
        if (!creds?.token) {
          this._toast("此操作需要管理授权，请在设置中填写 GitHub PAT", "error");
          return;
        }
        this.exportingPdf = true;
        try {
          const subIds = selected.map(lec => String(lec.sub_id)).join(",");
          await ICS.github.triggerExportWorkflow(
            this.repoOwner, this.repoName, "main", creds.token,
            this.currentCourse.course_id, "PDF", subIds, creds.dbkey,
          );
          this.exportDialogOpen = false;
          this._toast("已触发后台导出，PDF 将在 1-3 分钟内发送到已配置的收件人", "success");
        } catch (e) {
          this._toast(e?.message || "Export failed", "error");
        } finally {
          this.exportingPdf = false;
        }
      },
      async exportSelectedToClipboard() {
        const selected = this.getExportableLectures().filter(lec => this.exportSelection[lec.sub_id]);
        if (!selected.length) {
          this._toast("请至少选择一节课程", "error");
          return;
        }
        const lines = ["# " + (this.currentCourse?.title || "课程摘要"), ""];
        for (let i = 0; i < selected.length; i++) {
          const lec = selected[i];
          lines.push("## " + (lec.sub_title || "Untitled") + "（" + (lec.date || "") + "）", "");
          if (lec.summary) {
            lines.push("### 摘要", "", this.includeMarks ? ICS.webMarks.withNotes(lec).summary : lec.summary, "");
          }
          lines.push("---", "");
        }
        try {
          await navigator.clipboard.writeText(lines.join("\n"));
          this._toast("已复制 " + selected.length + " 节课的 Markdown 到剪贴板", "success");
        } catch (e) {
          this._toast("复制失败：" + (e?.message || "unknown"), "error");
        }
      },

      /* ── Lecture & Course Deletion ── */
      getDeletableLectures() {
        return (this.lectures || []).filter(lec => lec.sub_id && !lec.deleted_at);
      },
      openDeleteDialog() {
        const list = this.getDeletableLectures();
        if (!list.length) { this._toast("没有可删除的课次", "error"); return; }
        this.deleteSelection = {};
        list.forEach(lec => { this.deleteSelection[lec.sub_id] = false; });
        this.deleteDialogOpen = true;
      },
      closeDeleteDialog() {
        if (this.deletingCourses) return;
        this.deleteDialogOpen = false;
      },
      toggleDeleteLecture(subId, checked) { this.deleteSelection[subId] = !!checked; },
      setDeleteAll(checked) {
        this.getDeletableLectures().forEach(lec => { this.deleteSelection[lec.sub_id] = !!checked; });
      },
      isDeleteAllSelected() {
        const list = this.getDeletableLectures();
        return list.length > 0 && list.every(lec => this.deleteSelection[lec.sub_id]);
      },
      selectedDeleteCount() {
        return this.getDeletableLectures().filter(lec => this.deleteSelection[lec.sub_id]).length;
      },
      async confirmDelete() {
        if (this.offline) return this._toast("离线副本只支持阅读，请先联网刷新", "error");
        if (this.deletingCourses) return;
        const selected = this.getDeletableLectures().filter(lec => this.deleteSelection[lec.sub_id]);
        if (!selected.length) {
          this._toast("请至少选择一节课程", "error");
          return;
        }
        const creds = S.loadCreds();
        if (!creds?.token) {
          this._toast("此操作需要管理授权，请在设置中填写 GitHub PAT", "error");
          return;
        }
        this.deletingCourses = true;
        try {
          const currentCid = this.currentCourse ? String(this.currentCourse.course_id) : null;
          const selectedSubIds = selected.map(l => String(l.sub_id));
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
        const controls = Array.from(event.currentTarget.querySelectorAll("a[href],button:not([disabled])"))
          .filter(element => element.getClientRects().length);
        if (!controls.length) { event.preventDefault(); return; }
        const first = controls[0], last = controls[controls.length - 1];
        if (event.shiftKey && event.target === first) { event.preventDefault(); last.focus(); }
        else if (!event.shiftKey && event.target === last) { event.preventDefault(); first.focus(); }
      },
      async confirmCourseDelete() {
        if (this.offline) return this._toast("离线副本只支持阅读，请先联网刷新", "error");
        if (this.courseDeleteBusy || this.subsSaving || !this.courseDeleteTarget) return;
        const target = this.courseDeleteTarget;
        const cid = target.course_id;
        if (this.courseDeleteRequested.includes(cid)) return;
        const creds = S.loadCreds();
        if (!creds?.token) {
          this.courseDeleteError = "删除课程需要管理授权，请先在设置中填写 GitHub PAT。";
          return;
        }
        this.courseDeleteBusy = true;
        this.courseDeleteError = "";
        let unsubscribed = false;
        let dispatchStarted = false;
        try {
          const saved = S.savedSubscriptionIds(this.repoOwner, this.repoName);
          const remaining = saved.filter(id => id !== cid);
          if (remaining.length !== saved.length) {
            await ICS.github.setCourseIdsSecret(this.repoOwner, this.repoName, creds.token, remaining);
            unsubscribed = true;
            S.cacheSubscriptionIds(this.repoOwner, this.repoName, remaining);
            this.subscribedIds = this.subscribedIds.filter(id => String(id) !== cid);
            this.subsSelLeft = this.subsSelLeft.filter(id => String(id) !== cid);
            this._refreshSubscribedCache();
          }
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
            this.courseDeleteError = (unsubscribed ? "取消订阅已保存。" : "") + "删除未提交成功：" + e.message;
          } else if (dispatchStarted) {
            this.courseDeleteError = (unsubscribed ? "取消订阅已保存。" : "") + "删除请求结果未确认，请查看 Actions；此页面不会重复提交。";
          } else {
            this.courseDeleteError = "取消订阅保存失败或未确认，尚未提交删除：" + (e?.message || "保存失败");
          }
        } finally {
          this.courseDeleteBusy = false;
        }
      },

      /* ── Search ── */
      _searchTimeout: null,
      get searchCourseLabel() {
        if (!this.searchSelectedCourseIds.length) return "全部课程";
        return "已选" + this.searchSelectedCourseIds.length + "门";
      },
      get searchCourseOptionsFiltered() {
        const q = (this.searchCourseFilterQuery || "").trim().toLowerCase();
        const list = this.courses || [];
        if (!q) return list;
        return list.filter(c => {
          const title = String(c?.title || "").toLowerCase();
          const teacher = String(c?.teacher || "").toLowerCase();
          const cid = String(c?.course_id || "").toLowerCase();
          return title.indexOf(q) !== -1 || teacher.indexOf(q) !== -1 || cid.indexOf(q) !== -1;
        });
      },
      toggleSearchCourse(courseId, checked) {
        const cid = String(courseId);
        const s = new Set(this.searchSelectedCourseIds.map(String));
        if (checked) s.add(cid); else s.delete(cid);
        this.searchSelectedCourseIds = Array.from(s);
        this.doSearch();
      },
      doSearch() {
        clearTimeout(this._searchTimeout);
        this._searchTimeout = setTimeout(() => { this._loadSearchResults(1); }, 300);
      },
      _loadSearchResults(page) {
        if (!this.searchQuery.trim()) {
          this.searchResults = [];
          this.searchHasMore = false;
          this.searchPage = 1;
          return;
        }
        const result = ICS.db.searchSummaries(
          this.searchQuery, this.searchSelectedCourseIds, page, 50, this.searchDomains,
        );
        if (page <= 1) this.searchResults = result.results;
        else [].push.apply(this.searchResults, result.results);
        this.searchPage = result.page;
        this.searchHasMore = result.hasMore;
      },
      loadMore() { this._loadSearchResults(this.searchPage + 1); },
      toggleSearchDomain(domain) {
        this.searchDomains = Object.assign({}, this.searchDomains);
        this.searchDomains[domain] = !this.searchDomains[domain];
        this.doSearch();
      },

      /* ── Setup, Cache & Credentials ── */
      async setCacheEnabled(value) {
        this.cacheEnabled = ICS.cipherCache.setEnabled(value);
        if (!value) { this.useOffline = false; await this.clearCipherCache(); }
        else if (!this.cacheEnabled) this._toast("浏览器不允许保存缓存偏好", "error");
      },
      async clearCipherCache() {
        try {
          await ICS.cipherCache.clear();
          this.clearReading();
          if (!this.offline) this.snapshotTime = "";
          this._toast("已清除本机密文缓存", "success");
        } catch { this._toast("无法清除缓存，请检查浏览器存储权限", "error"); }
      },
      async unlockFromForm(event) {
        if (this.setupTesting) return;
        const input = event.currentTarget.elements.namedItem("password");
        if (input) this.setup.dbkey = input.value;
        await this.testAndSave();
      },
      async testAndSave(preferLocal = true) {
        if (this.setupTesting) return;
        this.setupTesting = true;
        this.setupError = "";
        try { await this._loadDB({ ...this.setup }, {fromSetup: true, offline: this.useOffline, preferLocal}); }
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
        this.settingsForm = { ...(S.loadCreds() || {}) };
        this.showSecrets = {};
        this.navigate("settings");
      },
      async saveSettingsAndReload() {
        if (this.marksDirty) { this._toast("请先同步批注再切换设置", "error"); return; }
        this.useOffline = false;
        this.setup = { ...this.settingsForm };
        await this.testAndSave(false);
      },
      clearAllData() {
        if (!confirm(this.marksDirty ? "尚有未同步批注。确认放弃并清除凭据？" : "Clear all saved credentials?")) return;
        this.stopNoteChecks();
        ICS.webMarks?.reset();
        clearTimeout(this._searchTimeout);
        clearTimeout(this._subsFilterTimer);
        clearTimeout(this._deptFilterTimer);
        this._reader?.clear();
        S.clearAllCredentials();
        ICS.db.close();
        Object.assign(this, S.freshSession(), {
          tocDrawerActive: false, tocDrawerOpen: false, view: "setup",
        });
      },

      /* ── Subscriptions Editor ── */
      openSubscriptions() {
        try { this.navigate("subscriptions"); }
        catch (e) { console.error("Subscription navigation failed:", e); return; }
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
        this.subscribedIds = S.savedSubscriptionIds(this.repoOwner, this.repoName);
        S.cacheSubscriptionIds(this.repoOwner, this.repoName, this.subscribedIds);
        this._refreshSubscribedCache();
        this._refreshSingleRunCache();
        this._refreshDeptCache();
        this.rebuildSubsFiltered();
      },
      _refreshSubscribedCache() { this._subsSubscribedCache = ICS.db.getCoursesByIds(this.subscribedIds); },
      _refreshSingleRunCache() { this._subsSingleRunCache = ICS.db.getCoursesByIds(this.singleRunIds); },
      _refreshDeptCache() { this._subsDeptCache = ICS.db.getAllCoursesDepts(this.subsTerms, this.deptSearchQuery); },
      termBadgeClass(term) {
        let idx = 0;
        for (let i = 0; i < term.length; i++) idx = (idx * 31 + term.charCodeAt(i)) | 0;
        return TERM_COLORS[Math.abs(idx) % TERM_COLORS.length];
      },
      get subscribedCourses() { return this._subsSubscribedCache; },
      get singleRunCourses() { return this._subsSingleRunCache; },
      get subsTermLabel() { return !this.subsTerms.length ? "全部学期" : this.subsTerms.length + "个学期"; },
      get subsDeptLabel() { return !this.subsDepts.length ? "全部院系" : this.subsDepts.length + "个院系"; },
      get subsDeptFiltered() { return this._subsDeptCache; },
      onDeptSearchInput() {
        const self = this;
        clearTimeout(this._deptFilterTimer);
        this._deptFilterTimer = setTimeout(() => { self._refreshDeptCache(); }, 150);
      },
      toggleSubsTerm(term, checked) {
        const s = new Set(this.subsTerms);
        if (checked) s.add(term); else s.delete(term);
        this.subsTerms = Array.from(s);
        this._refreshDeptCache();
        this.rebuildSubsFiltered();
      },
      toggleSubsDept(dept, checked) {
        const s = new Set(this.subsDepts);
        if (checked) s.add(dept); else s.delete(dept);
        this.subsDepts = Array.from(s);
        this.rebuildSubsFiltered();
      },
      rebuildSubsFiltered() {
        const self = this;
        clearTimeout(this._subsFilterTimer);
        this._subsFilterTimer = setTimeout(() => {
          const filters = {
            terms: self.subsTerms,
            depts: self.subsDepts,
            title: self.subsSearchTitle,
            teacher: self.subsSearchTeacher,
          };
          self.subsFiltered = ICS.db.searchAllCourses(filters, self.subsLimit);
          self.subsFilteredTotal = ICS.db.countAllCourses(filters);
        }, 150);
      },
      _toggleSel(arr, id, checked) {
        const cid = String(id);
        const s = new Set(arr.map(String));
        if (checked) s.add(cid); else s.delete(cid);
        return Array.from(s);
      },
      toggleSelLeft(id, checked) { this.subsSelLeft = this._toggleSel(this.subsSelLeft, id, checked); },
      toggleSelMiddle(id, checked) { this.subsSelMiddle = this._toggleSel(this.subsSelMiddle, id, checked); },
      toggleSelRight(id, checked) { this.subsSelRight = this._toggleSel(this.subsSelRight, id, checked); },
      moveToSubscribed() {
        const target = new Set(this.subscribedIds.map(String));
        for (let i = 0; i < this.subsSelMiddle.length; i++) target.add(this.subsSelMiddle[i]);
        this.subscribedIds = Array.from(target);
        this.subsSelMiddle = [];
        this._refreshSubscribedCache();
      },
      moveFromSubscribed() {
        const target = new Set(this.subscribedIds.map(String));
        for (let i = 0; i < this.subsSelLeft.length; i++) target.delete(this.subsSelLeft[i]);
        this.subscribedIds = Array.from(target);
        this.subsSelLeft = [];
        this._refreshSubscribedCache();
      },
      moveToSingleRun() {
        const target = new Set(this.singleRunIds.map(String));
        for (let i = 0; i < this.subsSelMiddle.length; i++) target.add(this.subsSelMiddle[i]);
        this.singleRunIds = Array.from(target);
        this.subsSelMiddle = [];
        this._refreshSingleRunCache();
      },
      moveFromSingleRun() {
        const target = new Set(this.singleRunIds.map(String));
        for (let i = 0; i < this.subsSelRight.length; i++) target.delete(this.subsSelRight[i]);
        this.singleRunIds = Array.from(target);
        this.subsSelRight = [];
        this._refreshSingleRunCache();
      },
      async saveSubscriptions() {
        if (this.offline) return this._toast("离线副本只支持阅读，请先联网刷新", "error");
        if (this.subsSaving || this.courseDeleteBusy) return;
        const creds = S.loadCreds();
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
          const written = await ICS.github.setCourseIdsSecret(
            this.repoOwner, this.repoName, creds.token, this.subscribedIds,
          );
          this._toast("已保存 " + written.split(",").filter(Boolean).length + " 门课到 COURSE_IDS secret", "success");
          S.cacheSubscriptionIds(this.repoOwner, this.repoName, this.subscribedIds);
        } catch (e) {
          this.subsError = e?.message || "保存失败";
        } finally {
          this.subsSaving = false;
        }
      },
      async runSingleRunWorkflow() {
        if (this.offline) return this._toast("离线副本只支持阅读，请先联网刷新", "error");
        if (this.singleRunTriggering) return;
        if (!this.singleRunIds.length) {
          this._toast("单次运行列表为空", "error");
          return;
        }
        const creds = S.loadCreds();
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
          this._toast("已触发单次运行，处理 " + this.singleRunIds.length + " 门课。请到 Actions 查看进度", "success");
          this.singleRunIds = [];
          this.subsSelRight = [];
          this._refreshSingleRunCache();
        } catch (e) {
          this.subsError = e?.message || "触发失败";
        } finally {
          this.singleRunTriggering = false;
        }
      },
    };
  }

  return { methods };
})();
