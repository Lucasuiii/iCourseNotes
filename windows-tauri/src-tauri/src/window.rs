//! Platform window material integration (Windows 11 Mica / Acrylic).

use tauri::WebviewWindow;

#[cfg(target_os = "windows")]
pub fn apply_material(window: &WebviewWindow, material: &str, dark: bool) -> Result<(), String> {
    use window_vibrancy::{apply_acrylic, apply_mica, clear_acrylic, clear_mica};

    let _ = clear_mica(window);
    let _ = clear_acrylic(window);

    match material {
        "mica" => apply_mica(window, Some(dark)).map_err(|e| e.to_string()),
        "acrylic" => {
            let tint = if dark {
                Some((27, 26, 24, 210))
            } else {
                Some((243, 239, 231, 215))
            };
            apply_acrylic(window, tint).map_err(|e| e.to_string())
        }
        _ => Ok(()),
    }
}

#[cfg(not(target_os = "windows"))]
pub fn apply_material(_window: &WebviewWindow, _material: &str, _dark: bool) -> Result<(), String> {
    Ok(())
}
