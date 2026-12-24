//! Managed JSON-RPC 2.0 stdio client for `python -m windows_app.rpc`.

use std::collections::HashMap;
use std::path::PathBuf;
use std::process::Stdio;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use std::time::Duration;

use serde_json::{json, Value};
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::process::{Child, ChildStdin, Command};
use tokio::sync::{oneshot, Mutex};

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x08000000;

struct Inner {
    child: Option<Child>,
    stdin: Option<ChildStdin>,
    pending: HashMap<u64, oneshot::Sender<Result<Value, String>>>,
    shutting_down: bool,
}

pub struct PythonBridge {
    workspace: Option<PathBuf>,
    next_id: AtomicU64,
    inner: Arc<Mutex<Inner>>,
}

impl PythonBridge {
    pub fn new(workspace: Option<PathBuf>) -> Self {
        Self {
            workspace,
            next_id: AtomicU64::new(1),
            inner: Arc::new(Mutex::new(Inner {
                child: None,
                stdin: None,
                pending: HashMap::new(),
                shutting_down: false,
            })),
        }
    }

    fn resolve_python() -> PathBuf {
        if let Ok(explicit) = std::env::var("ICOURSE_PYTHON") {
            let p = PathBuf::from(explicit);
            if p.is_file() {
                return p;
            }
        }
        if let Ok(exe) = std::env::current_exe() {
            if let Some(dir) = exe.parent() {
                let exe_name = if cfg!(target_os = "windows") {
                    "python.exe"
                } else {
                    "python3"
                };
                for rel in [
                    format!("runtime/{exe_name}"),
                    format!("runtime-bundle/runtime/{exe_name}"),
                ] {
                    let bundled = dir.join(rel);
                    if bundled.is_file() {
                        return bundled;
                    }
                }
            }
        }
        PathBuf::from(if cfg!(target_os = "windows") {
            "python"
        } else {
            "python3"
        })
    }

    fn resolve_repo_root() -> Option<PathBuf> {
        if let Ok(explicit) = std::env::var("ICOURSE_REPO_ROOT") {
            let p = PathBuf::from(explicit);
            if p.join("windows_app").is_dir() {
                return Some(p);
            }
        }
        if let Ok(exe) = std::env::current_exe() {
            let mut cur = exe.parent();
            for _ in 0..4 {
                if let Some(dir) = cur {
                    if dir.join("windows_app").is_dir() {
                        return Some(dir.to_path_buf());
                    }
                    let bundled_root = dir.join("runtime-bundle");
                    if bundled_root.join("windows_app").is_dir() {
                        return Some(bundled_root);
                    }
                    cur = dir.parent();
                } else {
                    break;
                }
            }
        }
        let cwd = std::env::current_dir().ok()?;
        let mut cur = Some(cwd.as_path());
        for _ in 0..4 {
            if let Some(dir) = cur {
                if dir.join("windows_app").is_dir() {
                    return Some(dir.to_path_buf());
                }
                cur = dir.parent();
            } else {
                break;
            }
        }
        None
    }

    pub fn resolve_python_path() -> PathBuf {
        Self::resolve_python()
    }

    pub fn resolve_repo_root_path() -> Option<PathBuf> {
        Self::resolve_repo_root()
    }

    fn timeout_for(method: &str) -> Duration {
        match method {
            "queue.scan" | "sync.notes" | "sync.publish" | "sync.publish_many"
            | "env.prepare_model" | "env.install_cuda" | "env.install_ffmpeg"
            | "materials.generate" | "notes.reprocess" => {
                Duration::from_secs(1800)
            }
            _ => Duration::from_secs(120),
        }
    }

    async fn ensure_started(&self) -> Result<(), String> {
        let mut inner = self.inner.lock().await;
        if inner.shutting_down {
            return Err("应用正在退出。".into());
        }
        if let Some(child) = inner.child.as_mut() {
            if matches!(child.try_wait(), Ok(None)) {
                return Ok(());
            }
            inner.child = None;
            inner.stdin = None;
            for (_, tx) in inner.pending.drain() {
                let _ = tx.send(Err("Python 工作进程已意外退出，正在自动恢复。".into()));
            }
        }

        let python = Self::resolve_python();
        let mut cmd = Command::new(&python);
        cmd.arg("-m").arg("windows_app.rpc");
        if let Some(ws) = &self.workspace {
            cmd.arg("--workspace").arg(ws);
        }
        if let Some(root) = Self::resolve_repo_root() {
            cmd.current_dir(root);
        }
        cmd.env("PYTHONIOENCODING", "utf-8")
            .env("PYTHONUTF8", "1")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .kill_on_drop(true);

        #[cfg(target_os = "windows")]
        cmd.creation_flags(CREATE_NO_WINDOW);

        let mut child = cmd
            .spawn()
            .map_err(|e| format!("无法启动 Python 后端 ({}): {e}", python.display()))?;

        let stdin = child
            .stdin
            .take()
            .ok_or_else(|| "无法打开 Python 后端 stdin".to_string())?;
        let stdout = child
            .stdout
            .take()
            .ok_or_else(|| "无法打开 Python 后端 stdout".to_string())?;
        let stderr = child.stderr.take();

        inner.stdin = Some(stdin);
        inner.child = Some(child);

        let inner_for_stdout = self.inner.clone();
        tauri::async_runtime::spawn(async move {
            let mut lines = BufReader::new(stdout).lines();
            while let Ok(Some(line)) = lines.next_line().await {
                if line.trim().is_empty() {
                    continue;
                }
                let parsed: Value = match serde_json::from_str(&line) {
                    Ok(v) => v,
                    Err(_) => continue,
                };
                let id = match parsed.get("id").and_then(|v| v.as_u64()) {
                    Some(i) => i,
                    None => continue,
                };
                let tx = {
                    let mut guard = inner_for_stdout.lock().await;
                    guard.pending.remove(&id)
                };
                if let Some(tx) = tx {
                    if let Some(err) = parsed.get("error") {
                        let msg = err
                            .get("message")
                            .and_then(|m| m.as_str())
                            .unwrap_or("后端处理失败")
                            .to_string();
                        let _ = tx.send(Err(msg));
                    } else {
                        let result = parsed.get("result").cloned().unwrap_or(Value::Null);
                        let _ = tx.send(Ok(result));
                    }
                }
            }
            let mut guard = inner_for_stdout.lock().await;
            guard.stdin = None;
            for (_, tx) in guard.pending.drain() {
                let _ = tx.send(Err("Python 后端连接已断开。".into()));
            }
        });

        if let Some(err_stream) = stderr {
            tauri::async_runtime::spawn(async move {
                let mut lines = BufReader::new(err_stream).lines();
                while let Ok(Some(line)) = lines.next_line().await {
                    eprintln!("[py-rpc] {line}");
                }
            });
        }

        Ok(())
    }

    pub async fn call(&self, method: &str, params: Value) -> Result<Value, String> {
        self.ensure_started().await?;
        let id = self.next_id.fetch_add(1, Ordering::Relaxed);
        let payload = json!({
            "jsonrpc": "2.0",
            "id": id,
            "method": method,
            "params": params,
        });
        let mut line = serde_json::to_string(&payload)
            .map_err(|e| format!("序列化请求失败: {e}"))?;
        line.push('\n');

        let (tx, rx) = oneshot::channel();
        {
            let mut inner = self.inner.lock().await;
            if inner.shutting_down {
                return Err("应用正在退出。".into());
            }
            inner.pending.insert(id, tx);
            let stdin = match inner.stdin.as_mut() {
                Some(s) => s,
                None => {
                    inner.pending.remove(&id);
                    return Err("Python 后端 stdin 不可用。".into());
                }
            };
            if let Err(e) = stdin.write_all(line.as_bytes()).await {
                inner.pending.remove(&id);
                return Err(format!("写入 Python 后端失败: {e}"));
            }
            let _ = stdin.flush().await;
        }

        match tokio::time::timeout(Self::timeout_for(method), rx).await {
            Ok(Ok(res)) => res,
            Ok(Err(_)) => Err("等待后端响应被中断。".into()),
            Err(_) => {
                let mut inner = self.inner.lock().await;
                inner.pending.remove(&id);
                Err(format!("后端请求超时: {method}"))
            }
        }
    }

    /// Gracefully stops the Python child only if it was actually spawned.
    pub async fn shutdown(&self) {
        let maybe_child = {
            let mut inner = self.inner.lock().await;
            inner.shutting_down = true;
            if let Some(mut stdin) = inner.stdin.take() {
                let msg = json!({"jsonrpc": "2.0", "method": "rpc.shutdown", "params": {}});
                if let Ok(mut line) = serde_json::to_string(&msg) {
                    line.push('\n');
                    let _ = stdin.write_all(line.as_bytes()).await;
                    let _ = stdin.flush().await;
                }
            }
            for (_, tx) in inner.pending.drain() {
                let _ = tx.send(Err("应用正在退出。".into()));
            }
            inner.child.take()
        };

        if let Some(mut child) = maybe_child {
            if tokio::time::timeout(Duration::from_secs(3), child.wait())
                .await
                .is_err()
            {
                let _ = child.kill().await;
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::PythonBridge;
    use std::time::Duration;

    #[test]
    fn timeout_scaling_matches_operation_class() {
        assert_eq!(PythonBridge::timeout_for("rpc.ping"), Duration::from_secs(120));
        assert_eq!(PythonBridge::timeout_for("sync.publish"), Duration::from_secs(1800));
        assert_eq!(PythonBridge::timeout_for("queue.scan"), Duration::from_secs(1800));
    }

    #[test]
    fn resolves_repo_root_from_tauri_crate_dir() {
        let root = PythonBridge::resolve_repo_root();
        assert!(root.is_some(), "expected to locate windows_app ancestor directory");
    }
}
