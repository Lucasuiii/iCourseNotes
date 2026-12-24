pub mod bridge;
pub mod commands;
pub mod pdf;
pub mod window;

use std::path::PathBuf;
use std::sync::Arc;
use tauri::{Manager, RunEvent};

use bridge::PythonBridge;

pub struct AppState {
    pub bridge: Arc<PythonBridge>,
}

fn parse_cli_args() -> (Option<PathBuf>, Option<PathBuf>) {
    let mut workspace = None;
    let mut smoke_pdf = None;
    let mut args = std::env::args().skip(1);
    while let Some(arg) = args.next() {
        if arg == "--workspace" {
            workspace = args.next().map(PathBuf::from);
        } else if let Some(rest) = arg.strip_prefix("--workspace=") {
            workspace = Some(PathBuf::from(rest));
        } else if arg == "--smoke-test" {
            smoke_pdf = args.next().map(PathBuf::from);
        } else if let Some(rest) = arg.strip_prefix("--smoke-test=") {
            smoke_pdf = Some(PathBuf::from(rest));
        }
    }
    (workspace, smoke_pdf)
}

async fn run_smoke_test(
    app: tauri::AppHandle,
    win: tauri::WebviewWindow,
    bridge: Arc<PythonBridge>,
    pdf_path: PathBuf,
) -> Result<serde_json::Value, String> {
    use serde_json::json;

    let ping = bridge.call("rpc.ping", json!({})).await?;
    let info = bridge.call("rpc.info", json!({})).await?;
    let settings = bridge.call("settings.get", json!({})).await?;
    let notes = bridge.call("notes.list", json!({})).await?;
    let first_note_id = notes
        .as_array()
        .and_then(|arr| arr.first())
        .and_then(|item| item.get("id"))
        .and_then(|v| v.as_str())
        .map(|s| s.to_string());
    let read_ok = if let Some(ref nid) = first_note_id {
        let note = bridge.call("notes.read", json!({ "note_id": nid })).await?;
        note.get("summary").is_some()
    } else {
        false
    };

    let sample_html = r#"<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>iCourseNotes Smoke Test</title>
<style>body{font-family:"Microsoft YaHei",sans-serif;padding:32px;color:#222;}h1{font-size:20px;}</style>
</head>
<body>
<h1>iCourseNotes Windows Tauri 烟雾测试</h1>
<p>合成笔记导出验证：最大流最小割定理 &amp; 矩阵谱分解。</p>
<p>A = Q &Lambda; Q<sup>T</sup></p>
</body>
</html>"#;
    pdf::export_html_to_pdf(app, win, sample_html.to_string(), pdf_path.to_string_lossy().to_string()).await?;

    let bytes = std::fs::read(&pdf_path).map_err(|e| format!("读取导出 PDF 失败: {e}"))?;
    if bytes.len() <= 1024 || !bytes.starts_with(b"%PDF-") {
        return Err(format!("导出 PDF 无效 (size={} bytes)", bytes.len()));
    }

    Ok(json!({
        "ok": true,
        "pong": ping.get("pong").and_then(|v| v.as_bool()).unwrap_or(false),
        "python": PythonBridge::resolve_python_path().to_string_lossy(),
        "repo_root": PythonBridge::resolve_repo_root_path().map(|p| p.to_string_lossy().to_string()),
        "rpc_python": info.get("python"),
        "has_settings": settings.is_object(),
        "note_count": notes.as_array().map(|a| a.len()).unwrap_or(0),
        "first_note_id": first_note_id,
        "read_ok": read_ok,
        "pdf_path": pdf_path.to_string_lossy(),
        "pdf_bytes": bytes.len(),
    }))
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let (workspace, smoke_pdf) = parse_cli_args();
    let bridge = Arc::new(PythonBridge::new(workspace));
    let bridge_for_setup = bridge.clone();
    let bridge_for_exit = bridge.clone();

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .manage(AppState { bridge })
        .setup(move |app| {
            if let Some(win) = app.get_webview_window("main") {
                if let Some(pdf_path) = smoke_pdf.clone() {
                    let _ = win.hide();
                    let handle = app.handle().clone();
                    let bridge_task = bridge_for_setup.clone();
                    tauri::async_runtime::spawn(async move {
                        let outcome = run_smoke_test(handle.clone(), win, bridge_task.clone(), pdf_path).await;
                        bridge_task.shutdown().await;
                        match outcome {
                            Ok(summary) => {
                                println!("{summary}");
                                handle.exit(0);
                            }
                            Err(err) => {
                                eprintln!("SMOKE_TEST_FAILED: {err}");
                                handle.exit(1);
                            }
                        }
                    });
                } else {
                    let _ = window::apply_material(&win, "mica", false);
                }
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            commands::rpc_call,
            commands::window_minimize,
            commands::window_toggle_maximize,
            commands::window_close,
            commands::window_is_maximized,
            commands::apply_window_material,
            commands::pick_files,
            commands::pick_directory,
            commands::save_file,
            commands::open_path,
            commands::open_external_url,
            commands::switch_workspace,
            commands::export_pdf_from_html,
        ])
        .build(tauri::generate_context!())
        .expect("error while building iCourseNotes Tauri application");

    app.run(move |_app_handle, event| {
        if matches!(event, RunEvent::Exit) {
            tauri::async_runtime::block_on(bridge_for_exit.shutdown());
        }
    });
}
