//! Tauri IPC command surface exposed to the React UI.

use std::path::PathBuf;

use serde_json::Value;
use tauri::{State, WebviewWindow};
use tauri_plugin_dialog::DialogExt;
use tauri_plugin_opener::OpenerExt;

use crate::window::apply_material;
use crate::AppState;

const SAFE_OPEN_EXTS: &[&str] = &[
    "pdf", "md", "txt", "png", "jpg", "jpeg", "webp", "json", "csv",
];

#[tauri::command]
pub async fn rpc_call(
    state: State<'_, AppState>,
    method: String,
    params: Option<Value>,
) -> Result<Value, String> {
    state
        .bridge
        .call(&method, params.unwrap_or(Value::Object(Default::default())))
        .await
}

#[tauri::command]
pub fn window_minimize(window: WebviewWindow) -> Result<(), String> {
    window.minimize().map_err(|e| e.to_string())
}

#[tauri::command]
pub fn window_toggle_maximize(window: WebviewWindow) -> Result<bool, String> {
    let maximized = window.is_maximized().map_err(|e| e.to_string())?;
    if maximized {
        window.unmaximize().map_err(|e| e.to_string())?;
        Ok(false)
    } else {
        window.maximize().map_err(|e| e.to_string())?;
        Ok(true)
    }
}

#[tauri::command]
pub fn window_close(window: WebviewWindow) -> Result<(), String> {
    window.close().map_err(|e| e.to_string())
}

#[tauri::command]
pub fn window_is_maximized(window: WebviewWindow) -> Result<bool, String> {
    window.is_maximized().map_err(|e| e.to_string())
}

#[tauri::command]
pub fn apply_window_material(
    window: WebviewWindow,
    material: String,
    dark: bool,
) -> Result<(), String> {
    apply_material(&window, &material, dark)
}

#[tauri::command]
pub async fn pick_files(
    app: tauri::AppHandle,
    title: Option<String>,
    extensions: Option<Vec<String>>,
    multiple: Option<bool>,
) -> Result<Vec<String>, String> {
    tokio::task::spawn_blocking(move || {
        let mut dialog = app.dialog().file();
        if let Some(t) = title {
            dialog = dialog.set_title(&t);
        }
        if let Some(exts) = extensions {
            let refs: Vec<&str> = exts.iter().map(|s| s.as_str()).collect();
            dialog = dialog.add_filter("Supported files", &refs);
        }
        let result = if multiple.unwrap_or(false) {
            dialog
                .blocking_pick_files()
                .unwrap_or_default()
                .into_iter()
                .map(|p| p.to_string())
                .collect()
        } else {
            dialog
                .blocking_pick_file()
                .into_iter()
                .map(|p| p.to_string())
                .collect()
        };
        Ok(result)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn pick_directory(
    app: tauri::AppHandle,
    title: Option<String>,
) -> Result<Option<String>, String> {
    tokio::task::spawn_blocking(move || {
        let mut dialog = app.dialog().file();
        if let Some(t) = title {
            dialog = dialog.set_title(&t);
        }
        Ok(dialog.blocking_pick_folder().map(|p| p.to_string()))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn save_file(
    app: tauri::AppHandle,
    title: Option<String>,
    default_name: Option<String>,
    extensions: Option<Vec<String>>,
) -> Result<Option<String>, String> {
    tokio::task::spawn_blocking(move || {
        let mut dialog = app.dialog().file();
        if let Some(t) = title {
            dialog = dialog.set_title(&t);
        }
        if let Some(name) = default_name {
            dialog = dialog.set_file_name(&name);
        }
        if let Some(exts) = extensions {
            let refs: Vec<&str> = exts.iter().map(|s| s.as_str()).collect();
            dialog = dialog.add_filter("Export", &refs);
        }
        Ok(dialog.blocking_save_file().map(|p| p.to_string()))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub fn open_path(app: tauri::AppHandle, path: String) -> Result<(), String> {
    let target = PathBuf::from(&path);
    if !target.exists() {
        return Err("文件或目录不存在。".into());
    }
    if target.is_file() {
        let ext = target
            .extension()
            .and_then(|e| e.to_str())
            .map(|s| s.to_ascii_lowercase())
            .unwrap_or_default();
        if !SAFE_OPEN_EXTS.contains(&ext.as_str()) {
            return Err("出于安全考虑，仅允许打开文档或图片类型文件。".into());
        }
    }
    app.opener()
        .open_path(path, None::<&str>)
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub fn open_external_url(app: tauri::AppHandle, url: String) -> Result<(), String> {
    if !(url.starts_with("https://") || url.starts_with("http://")) {
        return Err("仅支持打开 http/https 外部链接。".into());
    }
    app.opener()
        .open_url(url, None::<&str>)
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub fn switch_workspace(workspace: String) -> Result<(), String> {
    let target = PathBuf::from(&workspace);
    if !target.is_absolute() || (target.exists() && !target.is_dir()) {
        return Err("无效的工作区目录路径。".into());
    }
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    std::process::Command::new(exe)
        .arg("--workspace")
        .arg(target)
        .spawn()
        .map_err(|e| format!("未能启动独立工作区窗口: {e}"))?;
    Ok(())
}

#[tauri::command]
pub async fn export_pdf_from_html(
    app: tauri::AppHandle,
    window: WebviewWindow,
    html: String,
    output_path: String,
) -> Result<(), String> {
    crate::pdf::export_html_to_pdf(app, window, html, output_path).await
}

#[cfg(test)]
mod tests {
    use super::SAFE_OPEN_EXTS;

    #[test]
    fn safe_open_extensions_exclude_executables() {
        assert!(SAFE_OPEN_EXTS.contains(&"pdf"));
        assert!(SAFE_OPEN_EXTS.contains(&"md"));
        assert!(!SAFE_OPEN_EXTS.contains(&"exe"));
        assert!(!SAFE_OPEN_EXTS.contains(&"bat"));
        assert!(!SAFE_OPEN_EXTS.contains(&"ps1"));
    }
}
