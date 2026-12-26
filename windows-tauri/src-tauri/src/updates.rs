//! Only the packaged helper can resolve the official feed, verify or start an installer.
//! The webview cannot provide paths, URLs, a trust anchor or the running version.
use crate::AppState;
use serde_json::Value;
use tauri::{AppHandle, State, WebviewWindow};
use tokio::process::Command;

const KEY: &str = include_str!("../../../macos-app/tools/update-public-key.txt");

#[tauri::command]
pub async fn desktop_update(
    app: AppHandle,
    window: WebviewWindow,
    state: State<'_, AppState>,
    action: String,
    version: String,
) -> Result<Value, String> {
    if window.label() != "main" || !cfg!(target_os = "windows") {
        return Err("仅可在 Windows 主窗口中更新。".into());
    }
    let install = action == "install";
    if !matches!(action.as_str(), "check" | "download" | "install")
        || version.len() > 32
        || !version.bytes().all(|c| c.is_ascii_digit() || c == b'.')
    {
        return Err("无效的更新请求。".into());
    }
    let _exclusive;
    let _active;
    if install {
        _exclusive = state
            .operations
            .try_write()
            .map_err(|_| "有操作进行中，请稍后重试。")?;
        let status = state
            .bridge
            .call("status.get", serde_json::json!({}))
            .await?;
        if status["busy"] != false || status["running"] != false {
            return Err("请先结束或暂停工作台任务。".into());
        }
    } else {
        _active = state.operations.read().await;
    }
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let bundle = exe
        .parent()
        .ok_or("无法定位应用目录")?
        .join("runtime-bundle");
    let mut helper = Command::new(bundle.join("runtime/python.exe"));
    helper
        .current_dir(&bundle)
        .args([
            "-I",
            "-m",
            "windows_app.updates",
            &action,
            env!("CARGO_PKG_VERSION"),
            &version,
            KEY.trim(),
        ])
        .env("PYTHONIOENCODING", "utf-8")
        .kill_on_drop(true);
    #[cfg(windows)]
    helper.creation_flags(0x08000000);
    let output = tokio::time::timeout(std::time::Duration::from_secs(600), helper.output())
        .await
        .map_err(|_| "更新超时，请稍后重试。")?
        .map_err(|_| "无法启动更新助手，请使用完整安装包。")?;
    let reply: Value = serde_json::from_slice(&output.stdout).map_err(|_| "更新助手响应无效。")?;
    if !output.status.success() {
        return Err(reply["error"].as_str().unwrap_or("更新失败。").into());
    }
    if install && reply["launched"] == true {
        app.exit(0);
    }
    Ok(reply)
}
