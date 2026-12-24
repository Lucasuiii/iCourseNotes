//! Official shared-reader PDF export via hidden WebView2 `ICoreWebView2_7::PrintToPdf`.
//!
//! Reuses `reader/reader.html` (`ICSApp.load(payload, { print: true, ... })`) so exported
//! PDFs share identical KaTeX fonts, figures, handout callouts, margin annotations,
//! transcript appendix, and `@media print` pagination with the live reader.

use serde::{Deserialize, Serialize};
use serde_json::Value;
use tauri::AppHandle;

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct PdfNoteJob {
    pub payload: Value,
    pub options: Value,
    pub output_path: String,
    #[serde(default)]
    pub no_overwrite: bool,
}

#[derive(Debug, Clone, Deserialize)]
pub struct PdfMergeEntry {
    pub note: Value,
    pub payload: Value,
    pub options: Value,
}

#[cfg(target_os = "windows")]
const PRINT_INIT_SCRIPT: &str = r#"
(function () {
  window.__icsPrintSeq = 0;
  function setStatus(v) {
    try { document.title = v; } catch (_) {}
  }
  window.webkit = {
    messageHandlers: {
      ics: {
        postMessage: function (m) {
          if (!m) return;
          if (m.type === 'ready') {
            setStatus('__ICS_READER_READY__');
          } else if (m.type === 'printReady') {
            var waitFonts = (document.fonts && document.fonts.ready)
              ? document.fonts.ready
              : Promise.resolve();
            waitFonts.catch(function () {}).then(function () {
              requestAnimationFrame(function () {
                requestAnimationFrame(function () {
                  window.__icsPrintSeq += 1;
                  setStatus('__ICS_PRINT_READY__:' + window.__icsPrintSeq);
                });
              });
            });
          }
        }
      }
    }
  };
  document.addEventListener('DOMContentLoaded', function () {
    var style = document.createElement('style');
    style.textContent = '@page { size: A4 portrait; margin: 16mm 14mm; }';
    document.head.appendChild(style);
  });
})();
"#;

#[cfg(target_os = "windows")]
pub async fn export_notes_to_pdfs(
    app: AppHandle,
    jobs: Vec<PdfNoteJob>,
) -> Result<Vec<String>, String> {
    use std::path::PathBuf;
    use std::sync::{Arc, Mutex};
    use std::time::{Duration, SystemTime, UNIX_EPOCH};
    use tauri::{WebviewUrl, WebviewWindowBuilder};
    use tokio::sync::{oneshot, Notify};

    if jobs.is_empty() {
        return Ok(Vec::new());
    }

    let stamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|e| e.to_string())?
        .as_nanos();
    let label = format!("pdf-export-{stamp}");

    let status = Arc::new(Mutex::new(String::new()));
    let notify = Arc::new(Notify::new());
    let status_for_cb = status.clone();
    let notify_for_cb = notify.clone();

    let win = WebviewWindowBuilder::new(&app, &label, WebviewUrl::App("reader/reader.html".into()))
        .title("iCourseNotes PDF 导出")
        .inner_size(794.0, 1123.0)
        .visible(false)
        .initialization_script(PRINT_INIT_SCRIPT)
        .on_document_title_changed(move |_w, title| {
            if let Ok(mut guard) = status_for_cb.lock() {
                *guard = title;
            }
            notify_for_cb.notify_waiters();
        })
        .build()
        .map_err(|e| format!("创建导出 WebView2 窗口失败: {e}"))?;

    // Wait for reader.js to finish mounting and emit 'ready'.
    let wait_ready = tokio::time::timeout(Duration::from_secs(20), async {
        loop {
            if status.lock().map(|s| s.as_str() == "__ICS_READER_READY__").unwrap_or(false) {
                return;
            }
            notify.notified().await;
        }
    })
    .await;
    if wait_ready.is_err() {
        let _ = win.close();
        return Err("共享阅读器初始化超时（20 秒）。".into());
    }

    let mut exported = Vec::with_capacity(jobs.len());
    let mut seq: u64 = 0;

    for job in jobs {
        seq += 1;
        let expected_title = format!("__ICS_PRINT_READY__:{seq}");
        let target_pdf = PathBuf::from(&job.output_path);
        if job.no_overwrite && target_pdf.exists() {
            let _ = win.close();
            return Err(format!("目标文件已存在，已拒绝覆盖：{}", job.output_path));
        }
        if let Some(parent) = target_pdf.parent() {
            if let Err(e) = std::fs::create_dir_all(parent) {
                let _ = win.close();
                return Err(format!("创建输出目录失败: {e}"));
            }
        }
        let temp_pdf = target_pdf.with_file_name(format!(
            ".{}.part-{stamp}-{seq}.pdf",
            target_pdf
                .file_stem()
                .and_then(|s| s.to_str())
                .unwrap_or("note")
        ));

        let payload_json = match serde_json::to_string(&job.payload) {
            Ok(s) => s,
            Err(e) => {
                let _ = win.close();
                return Err(format!("序列化笔记数据失败: {e}"));
            }
        };
        let mut opts = job.options.clone();
        if let Some(obj) = opts.as_object_mut() {
            obj.insert("print".into(), Value::Bool(true));
        }
        let opts_json = match serde_json::to_string(&opts) {
            Ok(s) => s,
            Err(e) => {
                let _ = win.close();
                return Err(format!("序列化打印选项失败: {e}"));
            }
        };

        let script = format!("window.ICSApp.load({payload_json}, {opts_json});");
        if let Err(e) = win.eval(&script) {
            let _ = win.close();
            return Err(format!("加载打印内容失败: {e}"));
        }

        let wait_print = tokio::time::timeout(Duration::from_secs(35), async {
            loop {
                if status.lock().map(|s| s.as_str() == expected_title).unwrap_or(false) {
                    return;
                }
                notify.notified().await;
            }
        })
        .await;
        if wait_print.is_err() {
            let _ = win.close();
            return Err(format!("等待打印排版完成超时（{}）。", job.output_path));
        }

        let (tx, rx) = oneshot::channel::<Result<(), String>>();
        let tx = Arc::new(Mutex::new(Some(tx)));
        let out_str = temp_pdf.to_string_lossy().to_string();

        let call_res = win.with_webview(move |platform_webview| {
            use webview2_com::Microsoft::Web::WebView2::Win32::{
                ICoreWebView2PrintSettings, ICoreWebView2_7,
            };
            use webview2_com::PrintToPdfCompletedHandler;
            use windows::core::{Interface, HSTRING};

            let tx_inner = tx.clone();
            let finish = move |res: Result<(), String>| {
                if let Ok(mut guard) = tx_inner.lock() {
                    if let Some(sender) = guard.take() {
                        let _ = sender.send(res);
                    }
                }
            };

            let result: Result<(), String> = (|| unsafe {
                let controller = platform_webview.controller();
                let core = controller.CoreWebView2().map_err(|e| e.to_string())?;
                let core7: ICoreWebView2_7 = core.cast().map_err(|e| {
                    format!("当前 WebView2 运行时不支持 PrintToPdf (需较新 Edge WebView2): {e}")
                })?;
                let settings: Option<&ICoreWebView2PrintSettings> = None;
                let handler = PrintToPdfCompletedHandler::create(Box::new(move |status, ok| {
                    if status.is_ok() && ok {
                        finish(Ok(()));
                    } else {
                        finish(Err("WebView2 PrintToPdf 导出未成功。".into()));
                    }
                    Ok(())
                }));
                core7
                    .PrintToPdf(&HSTRING::from(out_str), settings, &handler)
                    .map_err(|e| format!("调用 PrintToPdf 失败: {e}"))?;
                Ok(())
            })();

            if let Err(err) = result {
                if let Ok(mut guard) = tx.lock() {
                    if let Some(sender) = guard.take() {
                        let _ = sender.send(Err(err));
                    }
                }
            }
        });

        if let Err(e) = call_res {
            let _ = win.close();
            return Err(format!("访问 WebView2 实例失败: {e}"));
        }

        match tokio::time::timeout(Duration::from_secs(45), rx).await {
            Ok(Ok(Ok(()))) => {}
            Ok(Ok(Err(e))) => {
                let _ = std::fs::remove_file(&temp_pdf);
                let _ = win.close();
                return Err(e);
            }
            Ok(Err(_)) => {
                let _ = std::fs::remove_file(&temp_pdf);
                let _ = win.close();
                return Err("PDF 导出回调被中断。".into());
            }
            Err(_) => {
                let _ = std::fs::remove_file(&temp_pdf);
                let _ = win.close();
                return Err("PDF 导出超时（45 秒）。".into());
            }
        }

        let header = match std::fs::read(&temp_pdf) {
            Ok(b) => b,
            Err(e) => {
                let _ = std::fs::remove_file(&temp_pdf);
                let _ = win.close();
                return Err(format!("读取导出 PDF 失败: {e}"));
            }
        };
        if header.len() <= 512 || !header.starts_with(b"%PDF-") {
            let _ = std::fs::remove_file(&temp_pdf);
            let _ = win.close();
            return Err(format!("导出 PDF 文件无效: {}", job.output_path));
        }
        if job.no_overwrite && target_pdf.exists() {
            let _ = std::fs::remove_file(&temp_pdf);
            let _ = win.close();
            return Err(format!("目标文件已存在，已拒绝覆盖：{}", job.output_path));
        }
        if let Err(e) = std::fs::rename(&temp_pdf, &target_pdf) {
            let _ = std::fs::remove_file(&temp_pdf);
            let _ = win.close();
            return Err(format!("保存导出 PDF 失败: {e}"));
        }
        exported.push(job.output_path);
    }

    let _ = win.close();
    Ok(exported)
}

#[cfg(not(target_os = "windows"))]
pub async fn export_notes_to_pdfs(
    _app: AppHandle,
    _jobs: Vec<PdfNoteJob>,
) -> Result<Vec<String>, String> {
    Err("原生 WebView2 PDF 导出仅在 Windows 平台可用。".into())
}
