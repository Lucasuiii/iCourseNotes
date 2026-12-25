//! Official shared-reader PDF export via hidden WebView2 `ICoreWebView2_7::PrintToPdf`.
//!
//! Reuses `reader/reader.html` (`ICSApp.load(payload, { print: true, ... })`) so exported
//! PDFs share identical KaTeX fonts, figures, handout callouts, margin annotations,
//! transcript appendix, and `@media print` pagination with the live reader.

#[cfg(any(target_os = "windows", test))]
use std::fs::File;
#[cfg(any(target_os = "windows", test))]
use std::io::Read;
#[cfg(any(target_os = "windows", test))]
use std::path::Path;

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

#[cfg(any(target_os = "windows", test))]
pub(crate) enum PdfRenderSource {
    Note { payload: Value, options: Value },
    AnnotationSummary { items: Value, title: String },
}

#[cfg(target_os = "windows")]
struct PdfRenderTask {
    pub source: PdfRenderSource,
    pub output_path: String,
    pub no_overwrite: bool,
}

#[cfg(any(target_os = "windows", test))]
pub(crate) fn build_render_script(source: &PdfRenderSource) -> Result<String, String> {
    match source {
        PdfRenderSource::Note { payload, options } => {
            let payload_json =
                serde_json::to_string(payload).map_err(|e| format!("序列化笔记数据失败: {e}"))?;
            let mut opts = if options.is_object() {
                options.clone()
            } else {
                serde_json::json!({})
            };
            if let Some(obj) = opts.as_object_mut() {
                obj.insert("print".into(), Value::Bool(true));
            }
            let opts_json =
                serde_json::to_string(&opts).map_err(|e| format!("序列化打印选项失败: {e}"))?;
            Ok(format!("window.ICSApp.load({payload_json}, {opts_json});"))
        }
        PdfRenderSource::AnnotationSummary { items, title } => {
            let items_json =
                serde_json::to_string(items).map_err(|e| format!("序列化批注清单失败: {e}"))?;
            let title_json =
                serde_json::to_string(title).map_err(|e| format!("序列化清单标题失败: {e}"))?;
            Ok(format!(
                "window.ICSApp.loadAnnotationsSummaryForPrint({items_json}, {title_json});"
            ))
        }
    }
}

#[cfg(any(target_os = "windows", test))]
pub(crate) fn validate_pdf_file(path: &Path) -> Result<(), String> {
    let meta = std::fs::metadata(path).map_err(|e| format!("读取导出 PDF 失败: {e}"))?;
    if meta.len() <= 512 {
        return Err(format!("导出 PDF 文件过小或为空: {}", path.display()));
    }
    let mut file = File::open(path).map_err(|e| format!("打开导出 PDF 失败: {e}"))?;
    let mut header = [0u8; 5];
    file.read_exact(&mut header)
        .map_err(|e| format!("读取导出 PDF 文件头失败: {e}"))?;
    if &header != b"%PDF-" {
        return Err(format!("导出 PDF 文件头无效: {}", path.display()));
    }
    Ok(())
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
              // Force synchronous layout and race double-rAF against a timer fallback so
              // hidden/occluded Windows WebView2 windows never stall until timeout.
              try { void document.body.offsetHeight; } catch (_) {}
              var fired = false;
              var emit = function () {
                if (fired) return;
                fired = true;
                window.__icsPrintSeq += 1;
                setStatus('__ICS_PRINT_READY__:' + window.__icsPrintSeq);
              };
              setTimeout(emit, 120);
              requestAnimationFrame(function () {
                requestAnimationFrame(emit);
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
struct WebviewCloseGuard(Option<tauri::WebviewWindow>);

#[cfg(target_os = "windows")]
impl Drop for WebviewCloseGuard {
    fn drop(&mut self) {
        if let Some(win) = self.0.take() {
            let _ = win.close();
        }
    }
}

#[cfg(target_os = "windows")]
struct CleanupFilesGuard(Vec<std::path::PathBuf>);

#[cfg(target_os = "windows")]
impl Drop for CleanupFilesGuard {
    fn drop(&mut self) {
        for path in self.0.drain(..) {
            let _ = std::fs::remove_file(path);
        }
    }
}

#[cfg(target_os = "windows")]
pub async fn export_notes_to_pdfs(
    app: AppHandle,
    jobs: Vec<PdfNoteJob>,
) -> Result<Vec<String>, String> {
    let tasks = jobs
        .into_iter()
        .map(|job| PdfRenderTask {
            source: PdfRenderSource::Note {
                payload: job.payload,
                options: job.options,
            },
            output_path: job.output_path,
            no_overwrite: job.no_overwrite,
        })
        .collect();
    export_render_tasks(app, tasks).await
}

#[cfg(target_os = "windows")]
pub async fn export_annotation_summary_pdf(
    app: AppHandle,
    items: Value,
    title: String,
    output_path: String,
) -> Result<String, String> {
    let mut paths = export_render_tasks(
        app,
        vec![PdfRenderTask {
            source: PdfRenderSource::AnnotationSummary { items, title },
            output_path: output_path.clone(),
            no_overwrite: false,
        }],
    )
    .await?;
    Ok(paths.pop().unwrap_or(output_path))
}

#[cfg(target_os = "windows")]
async fn export_render_tasks(
    app: AppHandle,
    tasks: Vec<PdfRenderTask>,
) -> Result<Vec<String>, String> {
    use std::path::PathBuf;
    use std::sync::atomic::{AtomicU64, Ordering};
    use std::sync::{Arc, Mutex, OnceLock};
    use std::time::{Duration, SystemTime, UNIX_EPOCH};
    use tauri::{WebviewUrl, WebviewWindowBuilder};
    use tokio::sync::{oneshot, watch, Mutex as AsyncMutex};

    static EXPORT_SEQ: AtomicU64 = AtomicU64::new(1);
    static PDF_EXPORT_LOCK: OnceLock<AsyncMutex<()>> = OnceLock::new();

    if tasks.is_empty() {
        return Ok(Vec::new());
    }

    // Serialize WebView2 export sessions so concurrent requests don't spawn competing hidden windows.
    let _export_guard = PDF_EXPORT_LOCK.get_or_init(|| AsyncMutex::new(())).lock().await;

    let stamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|e| e.to_string())?
        .as_nanos();
    let export_id = EXPORT_SEQ.fetch_add(1, Ordering::Relaxed);
    let label = format!("pdf-export-{stamp}-{export_id}");

    // `watch` channel stores the latest title value so wakeups can never be lost between checks.
    let (title_tx, mut title_rx) = watch::channel(String::new());

    let win = WebviewWindowBuilder::new(&app, &label, WebviewUrl::App("reader/reader.html".into()))
        .title("iCourseNotes PDF 导出")
        .inner_size(794.0, 1123.0)
        .visible(false)
        .initialization_script(PRINT_INIT_SCRIPT)
        .on_document_title_changed(move |_w, title| {
            let _ = title_tx.send(title);
        })
        .build()
        .map_err(|e| format!("创建导出 WebView2 窗口失败: {e}"))?;
    // Declare cleanup before win_guard so LIFO drop closes WebView2 (releasing handles) first.
    let mut cleanup_files = CleanupFilesGuard(Vec::new());
    let win_guard = WebviewCloseGuard(Some(win));
    let win = win_guard.0.as_ref().unwrap();

    // Wait for reader.js to finish mounting and emit 'ready'.
    let ready_ok = matches!(
        tokio::time::timeout(
            Duration::from_secs(20),
            title_rx.wait_for(|t| t.as_str() == "__ICS_READER_READY__"),
        )
        .await,
        Ok(Ok(_))
    );
    if !ready_ok {
        return Err("共享阅读器初始化超时（20 秒）。".into());
    }

    let mut exported = Vec::with_capacity(tasks.len());
    let mut seq: u64 = 0;

    for task in tasks {
        seq += 1;
        let expected_title = format!("__ICS_PRINT_READY__:{seq}");
        let raw_target = PathBuf::from(&task.output_path);
        let target_pdf = std::path::absolute(&raw_target)
            .map_err(|e| format!("解析输出路径失败 ({}): {e}", task.output_path))?;
        if task.no_overwrite && target_pdf.exists() {
            return Err(format!("目标文件已存在，已拒绝覆盖：{}", task.output_path));
        }
        if let Some(parent) = target_pdf.parent() {
            if !parent.as_os_str().is_empty() {
                std::fs::create_dir_all(parent).map_err(|e| format!("创建输出目录失败: {e}"))?;
            }
        }
        // Keep temp filename short to avoid hitting Windows MAX_PATH on long lecture titles.
        let temp_pdf = target_pdf.with_file_name(format!(".icn-{export_id}-{seq}.tmp.pdf"));
        cleanup_files.0.push(temp_pdf.clone());

        let script = build_render_script(&task.source)?;
        win.eval(&script)
            .map_err(|e| format!("加载打印内容失败: {e}"))?;

        let print_ok = matches!(
            tokio::time::timeout(
                Duration::from_secs(35),
                title_rx.wait_for(|t| t.as_str() == expected_title),
            )
            .await,
            Ok(Ok(_))
        );
        if !print_ok {
            return Err(format!("等待打印排版完成超时（{}）。", task.output_path));
        }

        let (tx, rx) = oneshot::channel::<Result<(), String>>();
        let tx = Arc::new(Mutex::new(Some(tx)));
        let out_str = temp_pdf.to_string_lossy().to_string();

        win.with_webview(move |platform_webview| {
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
        })
        .map_err(|e| format!("访问 WebView2 实例失败: {e}"))?;

        match tokio::time::timeout(Duration::from_secs(45), rx).await {
            Ok(Ok(Ok(()))) => {}
            Ok(Ok(Err(e))) => return Err(e),
            Ok(Err(_)) => return Err("PDF 导出回调被中断。".into()),
            Err(_) => return Err("PDF 导出超时（45 秒）。".into()),
        }

        validate_pdf_file(&temp_pdf)?;
        if task.no_overwrite && target_pdf.exists() {
            return Err(format!("目标文件已存在，已拒绝覆盖：{}", task.output_path));
        }
        std::fs::rename(&temp_pdf, &target_pdf)
            .map_err(|e| format!("保存导出 PDF 失败: {e}"))?;
        cleanup_files.0.pop();
        exported.push(task.output_path);
    }

    drop(win_guard);
    Ok(exported)
}

#[cfg(not(target_os = "windows"))]
pub async fn export_notes_to_pdfs(
    _app: AppHandle,
    _jobs: Vec<PdfNoteJob>,
) -> Result<Vec<String>, String> {
    Err("原生 WebView2 PDF 导出仅在 Windows 平台可用。".into())
}

#[cfg(not(target_os = "windows"))]
pub async fn export_annotation_summary_pdf(
    _app: AppHandle,
    _items: Value,
    _title: String,
    _output_path: String,
) -> Result<String, String> {
    Err("原生 WebView2 PDF 导出仅在 Windows 平台可用。".into())
}

#[cfg(test)]
mod tests {
    use super::{build_render_script, validate_pdf_file, PdfRenderSource};
    use serde_json::json;
    use std::fs;
    use std::time::{Duration, SystemTime, UNIX_EPOCH};
    use tokio::sync::watch;

    #[test]
    fn validate_pdf_file_checks_size_and_magic_header() {
        let stamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("icn-pdf-test-{stamp}"));
        fs::create_dir_all(&dir).unwrap();

        let valid = dir.join("valid.pdf");
        let mut bytes = b"%PDF-1.7\n".to_vec();
        bytes.resize(1024, b' ');
        fs::write(&valid, &bytes).unwrap();
        assert!(validate_pdf_file(&valid).is_ok());

        let small = dir.join("small.pdf");
        fs::write(&small, b"%PDF-1.7").unwrap();
        assert!(validate_pdf_file(&small).is_err());

        let bad = dir.join("bad.pdf");
        fs::write(&bad, vec![b'X'; 1024]).unwrap();
        assert!(validate_pdf_file(&bad).is_err());

        assert!(validate_pdf_file(&dir.join("missing.pdf")).is_err());
        let _ = fs::remove_dir_all(&dir);
    }

    #[tokio::test]
    async fn watch_channel_never_loses_wakeup_sent_before_wait() {
        let (tx, mut rx) = watch::channel(String::new());
        tx.send("__ICS_READER_READY__".to_string()).unwrap();
        let ready_ok = matches!(
            tokio::time::timeout(
                Duration::from_millis(200),
                rx.wait_for(|t| t.as_str() == "__ICS_READER_READY__"),
            )
            .await,
            Ok(Ok(_))
        );
        assert!(ready_ok);

        tx.send("__ICS_PRINT_READY__:1".to_string()).unwrap();
        let print_ok = matches!(
            tokio::time::timeout(
                Duration::from_millis(200),
                rx.wait_for(|t| t.as_str() == "__ICS_PRINT_READY__:1"),
            )
            .await,
            Ok(Ok(_))
        );
        assert!(print_ok);
    }

    #[test]
    fn build_render_script_handles_note_and_annotation_summary() {
        let note_script = build_render_script(&PdfRenderSource::Note {
            payload: json!({ "id": "local:1", "title": "测试\"引号\"" }),
            options: json!({ "transcript": true, "print": false }),
        })
        .unwrap();
        assert!(note_script.starts_with("window.ICSApp.load("));
        assert!(note_script.ends_with(");"));
        assert!(note_script.contains("\"print\":true"));
        assert!(note_script.contains("\"transcript\":true"));

        let summary_script = build_render_script(&PdfRenderSource::AnnotationSummary {
            items: json!([{ "id": "ann_1", "quote": "最大流 \"最小割\"" }]),
            title: "全部课程 · 标记汇总".into(),
        })
        .unwrap();
        assert!(summary_script.starts_with("window.ICSApp.loadAnnotationsSummaryForPrint("));
        assert!(summary_script.ends_with(");"));
        assert!(summary_script.contains("最大流 \\\"最小割\\\""));
        assert!(summary_script.contains("\"全部课程 · 标记汇总\""));

        let null_opts = build_render_script(&PdfRenderSource::Note {
            payload: json!({ "id": "local:2" }),
            options: serde_json::Value::Null,
        })
        .unwrap();
        assert_eq!(
            null_opts,
            "window.ICSApp.load({\"id\":\"local:2\"}, {\"print\":true});"
        );
    }
}
