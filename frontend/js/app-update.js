/* Shell updates are separate from data sync. Only the requesting tab reloads. */
window.ICS = window.ICS || {};
ICS.appUpdate = (() => {
  function methods() {
    let registration, timer, lastCheck = 0, replaced = false;

    return {
      updateReady: false, updateLater: false, applyingUpdate: false,

      async bindUpdates() {
        const sw = navigator.serviceWorker;
        if (!sw || !window.isSecureContext) return;
        try {
          registration = await sw.register('./sw.js', { updateViaCache: 'none' });
          lastCheck = Date.now();
          let controlled = !!sw.controller;
          sw.addEventListener('controllerchange', () => {
            if (!controlled) { controlled = true; return; } // Initial install.
            replaced = this.updateReady = true;
            if (this.applyingUpdate) this.applyUpdate();
          });
          const observe = () => {
            const worker = registration.installing;
            const inspect = () => {
              if (sw.controller && (registration.waiting || worker?.state === 'installed')) {
                this.updateReady = true;
              }
            };
            worker?.addEventListener('statechange', inspect);
            inspect();
          };
          registration.addEventListener('updatefound', observe);
          observe();

          const check = () => {
            if (document.hidden || !navigator.onLine || this.updateReady || this.offline ||
                Date.now() - lastCheck < 5 * 60_000) return;
            lastCheck = Date.now();
            registration.update().catch(() => { lastCheck = 0; });
          };
          document.addEventListener('visibilitychange', check);
          window.addEventListener('pageshow', check);
          window.addEventListener('online', check);
          setInterval(check, 15 * 60_000);
          await sw.ready;
          this.shellReady = true;
        } catch { this.shellError = true; }
      },

      applyUpdate() {
        clearTimeout(timer);
        this.applyingUpdate = false;
        if (this.marksDirty || this.marksBusy || document.querySelector('.ics-ann-dialog[open]')) {
          return this._toast('请先完成并同步批注，再更新应用', 'error');
        }
        if (this.setupTesting || this.view === 'loading' || this.courseDeleteBusy || this.deletingCourses ||
            this.subsSaving || this.singleRunTriggering || this.exportingPdf || this.downloadingPdfs) {
          return this._toast('请等当前操作完成后再更新', 'error');
        }
        if (replaced) {
          this.rememberPosition();
          window.location.reload();
          return;
        }
        const waiting = registration?.waiting;
        if (!waiting) return this._toast('新版尚未就绪，请稍后重试', 'error');
        this.applyingUpdate = true;
        timer = setTimeout(() => {
          this.applyingUpdate = false;
          this._toast('更新超时，请重试', 'error');
        }, 15000);
        waiting.postMessage('activate-update');
      },
    };
  }
  return { methods };
})();
