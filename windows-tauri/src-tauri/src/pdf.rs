//! Native PDF export via WebView2 `ICoreWebView2_7::PrintToPdf` on Windows.

use tauri::{AppHandle, WebviewWindow};

#[cfg(target_os = "windows")]
pub async fn export_html_to_pdf(
    app: AppHandle,
    _main_window: WebviewWindow,
    html: String,
    output_path: String,
) -> Result<(), String> {
    use std::path::PathBuf;
    use std::time::{SystemTime, UNIX_EPOCH};
    use tauri::{WebviewUrl, WebviewWindowBuilder};
    use tokio::sync::oneshot;

    let stamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|e| e.to_string())?
        .as_millis();
    let label = format!("pdf-export-{stamp}");
    let temp_html = std::env::temp_dir().join(format!("icoursenotes-print-{stamp}.html"));
    std::fs::write(&temp_html, html.as_bytes()).map_err(|e| format!("写入临时 HTML 失败: {e}"))?;

    let target_pdf = PathBuf::from(&output_path);
    if let Some(parent) = target_pdf.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("创建输出目录失败: {e}"))?;
    }

    let url = WebviewUrl::External(
        url::Url::from_file_path(&temp_html)
            .map_err(|_| "临时 HTML 路径无法转换为 URL。".to_string())?,
    );

    let win = WebviewWindowBuilder::new(&app, &label, url)
        .title("iCourseNotes PDF 导出")
        .inner_size(794.0, 1123.0)
        .visible(false)
        .build()
        .map_err(|e| format!("创建导出 WebView2 窗口失败: {e}"))?;

    // Wait briefly for KaTeX/CSS layout inside the hidden WebView2 document.
    tokio::time::sleep(std::time::Duration::from_millis(650)).await;

    let (tx, rx) = oneshot::channel::<Result<(), String>>();
    let tx = std::sync::Arc::new(std::sync::Mutex::new(Some(tx)));
    let out_str = target_pdf.to_string_lossy().to_string();

    let call_res = win.with_webview(move |platform_webview| {
        use webview2_com::Microsoft::Web::WebView2::Win32::{
            ICoreWebView2_7, ICoreWebView2PrintSettings,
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
        let _ = std::fs::remove_file(&temp_html);
        return Err(format!("访问 WebView2 实例失败: {e}"));
    }

    let waited = tokio::time::timeout(std::time::Duration::from_secs(45), rx).await;
    let _ = win.close();
    let _ = std::fs::remove_file(&temp_html);

    match waited {
        Ok(Ok(res)) => res,
        Ok(Err(_)) => Err("PDF 导出回调被中断。".into()),
        Err(_) => Err("PDF 导出超时（45 秒）。".into()),
    }
}

#[cfg(not(target_os = "windows"))]
pub async fn export_html_to_pdf(
    _app: AppHandle,
    _main_window: WebviewWindow,
    _html: String,
    _output_path: String,
) -> Result<(), String> {
    Err("原生 WebView2 PDF 导出仅在 Windows 平台可用。".into())
}
