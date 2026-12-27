pub mod bridge;
pub mod commands;
pub mod pdf;
pub mod window;
mod updates;

use std::path::PathBuf;
use std::sync::Arc;
use tauri::{Manager, RunEvent};

use bridge::PythonBridge;

pub struct AppState {
    pub bridge: Arc<PythonBridge>,
    operations: tokio::sync::RwLock<()>,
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
    _win: tauri::WebviewWindow,
    bridge: Arc<PythonBridge>,
    out_dir: PathBuf,
) -> Result<serde_json::Value, String> {
    use serde_json::json;

    std::fs::create_dir_all(&out_dir).map_err(|e| format!("创建烟雾输出目录失败: {e}"))?;

    let ping = bridge.call("rpc.ping", json!({})).await?;
    let info = bridge.call("rpc.info", json!({})).await?;
    let settings = bridge.call("settings.get", json!({})).await?;
    let doctor = bridge.call("env.doctor", json!({})).await?;
    let notes = bridge.call("notes.list", json!({})).await?;
    let note_arr = notes.as_array().ok_or_else(|| "notes.list 返回格式错误".to_string())?;
    if note_arr.is_empty() {
        return Err("烟雾测试工作区未找到合成笔记。".into());
    }
    let first_id = note_arr[0]
        .get("id")
        .and_then(|v| v.as_str())
        .ok_or_else(|| "首篇笔记缺少 id".to_string())?
        .to_string();

    // 1. Export full PDF (annotations + transcript + handouts + images) via real notes.export_payload.
    let full_exp = bridge
        .call(
            "notes.export_payload",
            json!({
                "note_id": first_id,
                "include_annotations": true,
                "transcript": true,
                "handouts": true,
                "images": true,
            }),
        )
        .await?;
    let full_pdf = out_dir.join("full.pdf");

    // 2. Export clean PDF (no annotations, no transcript, no images).
    let clean_exp = bridge
        .call(
            "notes.export_payload",
            json!({
                "note_id": first_id,
                "include_annotations": false,
                "transcript": false,
                "handouts": true,
                "images": false,
            }),
        )
        .await?;
    let clean_pdf = out_dir.join("clean.pdf");

    let mut jobs = vec![
        pdf::PdfNoteJob {
            payload: full_exp.get("note").cloned().unwrap_or(json!({})),
            options: json!({
                "print": true,
                "includeAnnotations": true,
                "annotations": full_exp.get("annotations").cloned().unwrap_or(json!([])),
                "transcript": true,
            }),
            output_path: full_pdf.to_string_lossy().to_string(),
            no_overwrite: false,
        },
        pdf::PdfNoteJob {
            payload: clean_exp.get("note").cloned().unwrap_or(json!({})),
            options: json!({
                "print": true,
                "includeAnnotations": false,
                "annotations": [],
                "transcript": false,
            }),
            output_path: clean_pdf.to_string_lossy().to_string(),
            no_overwrite: false,
        },
    ];

    // 3. Export all notes and merge into merged.pdf with real bookmarks via notes.merge_pdf.
    struct TempDirCleanup(PathBuf);
    impl Drop for TempDirCleanup {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }
    let temp_dir = out_dir.join("_merge_parts");
    std::fs::create_dir_all(&temp_dir).map_err(|e| format!("创建合并临时目录失败: {e}"))?;
    let _temp_cleanup = TempDirCleanup(temp_dir.clone());
    let mut merge_items = Vec::new();
    for (idx, item) in note_arr.iter().enumerate() {
        let nid = item.get("id").and_then(|v| v.as_str()).unwrap_or("");
        if nid.is_empty() {
            continue;
        }
        let exp = bridge
            .call(
                "notes.export_payload",
                json!({
                    "note_id": nid,
                    "include_annotations": true,
                    "transcript": false,
                    "handouts": true,
                    "images": true,
                }),
            )
            .await?;
        let part_path = temp_dir.join(format!("part-{idx:02}.pdf"));
        let part_str = part_path.to_string_lossy().to_string();
        jobs.push(pdf::PdfNoteJob {
            payload: exp.get("note").cloned().unwrap_or(json!({})),
            options: json!({
                "print": true,
                "includeAnnotations": true,
                "annotations": exp.get("annotations").cloned().unwrap_or(json!([])),
                "transcript": false,
            }),
            output_path: part_str.clone(),
            no_overwrite: false,
        });
        merge_items.push(json!({
            "note": exp.get("note").cloned().unwrap_or(json!({})),
            "path": part_str,
        }));
    }

    pdf::export_notes_to_pdfs(app.clone(), jobs).await?;

    let merged_pdf = out_dir.join("merged.pdf");
    bridge
        .call(
            "notes.merge_pdf",
            json!({
                "items": merge_items,
                "output_path": merged_pdf.to_string_lossy(),
            }),
        )
        .await?;
    let _ = std::fs::remove_dir_all(&temp_dir);

    let annotations = bridge.call("annotations.list", json!({})).await?;
    let summary_pdf = out_dir.join("summary.pdf");
    pdf::export_annotation_summary_pdf(
        app,
        annotations,
        "标记汇总烟雾测试".into(),
        summary_pdf.to_string_lossy().to_string(),
    )
    .await?;

    let full_bytes = std::fs::read(&full_pdf).map_err(|e| e.to_string())?;
    let clean_bytes = std::fs::read(&clean_pdf).map_err(|e| e.to_string())?;
    let merged_bytes = std::fs::read(&merged_pdf).map_err(|e| e.to_string())?;
    let summary_bytes = std::fs::read(&summary_pdf).map_err(|e| e.to_string())?;

    Ok(json!({
        "ok": true,
        "pong": ping.get("pong").and_then(|v| v.as_bool()).unwrap_or(false),
        "python": PythonBridge::resolve_python_path().to_string_lossy(),
        "repo_root": PythonBridge::resolve_repo_root_path().map(|p| p.to_string_lossy().to_string()),
        "rpc_python": info.get("python"),
        "has_settings": settings.is_object(),
        "cuda_env_state": doctor.get("cuda_env").and_then(|c| c.get("state")),
        "note_count": note_arr.len(),
        "full_pdf_bytes": full_bytes.len(),
        "clean_pdf_bytes": clean_bytes.len(),
        "merged_pdf_bytes": merged_bytes.len(),
        "summary_pdf_bytes": summary_bytes.len(),
    }))
}

// Run only on the CI fixture. Do not expose a debugging port or accept
// scripts from the command line, the workspace or the webview.
async fn question_smoke(win: tauri::WebviewWindow) -> i32 {
    use std::time::Duration;
    use tokio::time::{sleep, timeout, Instant};

    let mut stage = 10;
    let end = Instant::now() + Duration::from_secs(75);
    while Instant::now() < end {
        sleep(Duration::from_millis(250)).await;
        let (tx, mut rx) = tokio::sync::mpsc::channel(1);
        let probe = include_str!("../../packaging/question_ui.js");
        if win
            .eval_with_callback(probe, move |value| {
                let _ = tx.try_send(value);
            })
            .is_err()
        {
            continue;
        }
        if let Ok(Some(value)) = timeout(Duration::from_secs(2), rx.recv()).await {
            match value.parse::<i32>() {
                Ok(0) => return 0,
                Ok(step @ 11..=19) => stage = step,
                _ => {}
            }
        }
    }
    stage
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let (workspace, smoke_dir) = parse_cli_args();
    let test_questions = std::env::args().any(|arg| arg == "--question-smoke")
        && std::env::var("GITHUB_ACTIONS").as_deref() == Ok("true")
        && std::env::var_os("RUNNER_TEMP").is_some_and(|temp| {
            workspace.as_ref() == Some(&PathBuf::from(temp).join("smoke-workspace"))
        });
    let bridge = Arc::new(PythonBridge::new(workspace));
    let bridge_for_setup = bridge.clone();
    let bridge_for_exit = bridge.clone();

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .manage(AppState { bridge, operations: Default::default() })
        .setup(move |app| {
            if let Some(win) = app.get_webview_window("main") {
                if test_questions {
                    let handle = app.handle().clone();
                    tauri::async_runtime::spawn(async move {
                        let stage = question_smoke(win).await;
                        handle.exit(stage);
                    });
                } else if let Some(out_dir) = smoke_dir.clone() {
                    let _ = win.hide();
                    let handle = app.handle().clone();
                    let bridge_task = bridge_for_setup.clone();
                    tauri::async_runtime::spawn(async move {
                        let outcome = run_smoke_test(handle.clone(), win, bridge_task.clone(), out_dir).await;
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
            updates::desktop_update,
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
            commands::export_note_pdf,
            commands::export_batch_pdf,
            commands::export_merged_pdf,
            commands::export_annotation_summary_pdf,
        ])
        .build(tauri::generate_context!())
        .expect("error while building iCourseNotes Tauri application");

    app.run(move |_app_handle, event| {
        if matches!(event, RunEvent::Exit) {
            tauri::async_runtime::block_on(bridge_for_exit.shutdown());
        }
    });
}
