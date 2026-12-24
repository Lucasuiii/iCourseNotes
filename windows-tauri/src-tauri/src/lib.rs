pub mod bridge;
pub mod commands;
pub mod window;

use std::path::PathBuf;
use std::sync::Arc;
use tauri::Manager;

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

    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .manage(AppState {
            bridge: bridge.clone(),
        })
        .setup(move |app| {
            if let Some(win) = app.get_webview_window("main") {
                let _ = window::apply_material(&win, "mica", false);
            }
            Ok(())
        })
        .on_window_event(move |_win, event| {
            if matches!(event, tauri::WindowEvent::Destroyed) {
                let b = bridge.clone();
                tauri::async_runtime::spawn(async move {
                    b.shutdown().await;
                });
            }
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
        .run(tauri::generate_context!())
        .expect("error while running iCourseNotes Tauri application");
}
