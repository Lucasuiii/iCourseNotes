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

fn parse_workspace_arg() -> Option<PathBuf> {
    let mut args = std::env::args().skip(1);
    while let Some(arg) = args.next() {
        if arg == "--workspace" {
            return args.next().map(PathBuf::from);
        }
        if let Some(rest) = arg.strip_prefix("--workspace=") {
            return Some(PathBuf::from(rest));
        }
    }
    None
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let workspace = parse_workspace_arg();
    let bridge = Arc::new(PythonBridge::new(workspace));
    let bridge_for_exit = bridge.clone();

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .manage(AppState { bridge })
        .setup(move |app| {
            if let Some(win) = app.get_webview_window("main") {
                let _ = window::apply_material(&win, "mica", false);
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
