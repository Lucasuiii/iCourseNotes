//! Managed JSON-RPC 2.0 stdio client for `python -m windows_app.rpc`.

use std::collections::HashMap;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex as StdMutex, OnceLock};
use std::time::Duration;

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::process::{Child, ChildStdin, Command};
use tokio::sync::{oneshot, Mutex};

const APP_ERROR_CODE: i64 = -32000;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct RpcErrorPayload {
    pub code: i64,
    pub message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub data: Option<Value>,
}

impl RpcErrorPayload {
    pub fn transport(message: impl Into<String>) -> Self {
        Self {
            code: APP_ERROR_CODE,
            message: message.into(),
            data: None,
        }
    }

    pub fn from_json_error(err: &Value) -> Self {
        let code = err
            .get("code")
            .and_then(|c| c.as_i64())
            .unwrap_or(APP_ERROR_CODE);
        let message = err
            .get("message")
            .and_then(|m| m.as_str())
            .unwrap_or("后端处理失败")
            .to_string();
        let data = err.get("data").cloned();
        Self {
            code,
            message,
            data,
        }
    }
}

impl std::fmt::Display for RpcErrorPayload {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.message)
    }
}

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x08000000;

const MAX_RPC_LOG_BYTES: u64 = 2 * 1024 * 1024;
const SHUTDOWN_TIMEOUT: Duration = Duration::from_secs(8);

#[cfg(target_os = "windows")]
struct WindowsJob(windows::Win32::Foundation::HANDLE);

#[cfg(target_os = "windows")]
unsafe impl Send for WindowsJob {}

#[cfg(target_os = "windows")]
impl Drop for WindowsJob {
    fn drop(&mut self) {
        unsafe {
            let _ = windows::Win32::Foundation::CloseHandle(self.0);
        }
    }
}

#[cfg(target_os = "windows")]
fn attach_kill_on_close_job(pid: u32) -> Result<WindowsJob, String> {
    use std::mem::size_of;
    use windows::Win32::Foundation::CloseHandle;
    use windows::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
        SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };
    use windows::Win32::System::Threading::{
        OpenProcess, PROCESS_SET_QUOTA, PROCESS_TERMINATE,
    };

    unsafe {
        let job = CreateJobObjectW(None, None)
            .map_err(|e| format!("CreateJobObjectW failed: {e}"))?;
        let guard = WindowsJob(job);
        let mut info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        SetInformationJobObject(
            guard.0,
            JobObjectExtendedLimitInformation,
            &info as *const _ as *const _,
            size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
        )
        .map_err(|e| format!("SetInformationJobObject failed: {e}"))?;

        let proc_handle = OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, false, pid)
            .map_err(|e| format!("OpenProcess({pid}) failed: {e}"))?;
        let assign_res = AssignProcessToJobObject(guard.0, proc_handle);
        let _ = CloseHandle(proc_handle);
        assign_res.map_err(|e| format!("AssignProcessToJobObject failed: {e}"))?;
        Ok(guard)
    }
}

fn resolve_log_path(workspace: Option<&Path>) -> Option<PathBuf> {
    if let Some(ws) = workspace {
        return Some(ws.join("logs").join("rpc.log"));
    }
    if let Ok(local) = std::env::var("LOCALAPPDATA") {
        if !local.trim().is_empty() {
            return Some(PathBuf::from(local).join("iCourseNotes").join("logs").join("rpc.log"));
        }
    }
    std::env::var("HOME")
        .ok()
        .filter(|h| !h.trim().is_empty())
        .map(|h| PathBuf::from(h).join(".icoursenotes-windows").join("logs").join("rpc.log"))
}

pub(crate) fn append_log_line(path: &Path, line: &str, max_bytes: u64) {
    static LOG_LOCK: OnceLock<StdMutex<()>> = OnceLock::new();
    let _guard = LOG_LOCK
        .get_or_init(|| StdMutex::new(()))
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    if let Ok(meta) = fs::metadata(path) {
        if meta.len() >= max_bytes {
            let rotated = path.with_extension("log.1");
            let _ = fs::remove_file(&rotated);
            let _ = fs::rename(path, &rotated);
        }
    }
    if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(path) {
        let _ = writeln!(file, "{line}");
    }
}

async fn append_log_line_async(path: PathBuf, line: String) {
    let _ = tokio::task::spawn_blocking(move || {
        append_log_line(&path, &line, MAX_RPC_LOG_BYTES);
    })
    .await;
}

struct Lifecycle {
    child: Option<Child>,
    generation: u64,
    shutting_down: bool,
    #[cfg(target_os = "windows")]
    job: Option<WindowsJob>,
}

type PendingMap = HashMap<u64, oneshot::Sender<Result<Value, RpcErrorPayload>>>;

pub struct PythonBridge {
    workspace: Option<PathBuf>,
    next_id: AtomicU64,
    // Separate locks prevent pipe-backpressure deadlocks: stdout reader only locks `pending`
    // (and `lifecycle`/`stdin` on EOF), never contending with `stdin.write_all().await`.
    lifecycle: Arc<Mutex<Lifecycle>>,
    stdin: Arc<Mutex<Option<ChildStdin>>>,
    pending: Arc<Mutex<PendingMap>>,
}

impl PythonBridge {
    pub fn new(workspace: Option<PathBuf>) -> Self {
        Self {
            workspace,
            next_id: AtomicU64::new(1),
            lifecycle: Arc::new(Mutex::new(Lifecycle {
                child: None,
                generation: 0,
                shutting_down: false,
                #[cfg(target_os = "windows")]
                job: None,
            })),
            stdin: Arc::new(Mutex::new(None)),
            pending: Arc::new(Mutex::new(HashMap::new())),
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
            | "materials.generate" | "notes.reprocess" => Duration::from_secs(1800),
            _ => Duration::from_secs(120),
        }
    }

    async fn fail_all_pending(pending: &Arc<Mutex<PendingMap>>, message: &str) {
        let mut guard = pending.lock().await;
        for (_, tx) in guard.drain() {
            let _ = tx.send(Err(RpcErrorPayload::transport(message)));
        }
    }

    async fn kill_and_clear_child(&self, expected_gen: u64, fail_message: &str) {
        // Canonical lock order: lifecycle -> stdin -> pending.
        let (maybe_child, _maybe_job) = {
            let mut life = self.lifecycle.lock().await;
            if life.generation != expected_gen {
                return;
            }
            self.stdin.lock().await.take();
            #[cfg(target_os = "windows")]
            let job = life.job.take();
            #[cfg(not(target_os = "windows"))]
            let job = ();
            let child = life.child.take();
            Self::fail_all_pending(&self.pending, fail_message).await;
            (child, job)
        };
        if let Some(mut child) = maybe_child {
            let _ = child.kill().await;
            let _ = child.wait().await;
        }
    }

    async fn ensure_started(&self) -> Result<u64, String> {
        let mut life = self.lifecycle.lock().await;
        if life.shutting_down {
            return Err("应用正在退出。".into());
        }
        let has_stdin = self.stdin.lock().await.is_some();
        if let Some(child) = life.child.as_mut() {
            if matches!(child.try_wait(), Ok(None)) && has_stdin {
                return Ok(life.generation);
            }
            if let Some(mut dead) = life.child.take() {
                let _ = dead.kill().await;
                let _ = dead.wait().await;
            }
            #[cfg(target_os = "windows")]
            {
                life.job.take();
            }
            self.stdin.lock().await.take();
            Self::fail_all_pending(&self.pending, "Python 工作进程已意外退出，正在自动恢复。").await;
        } else if has_stdin {
            self.stdin.lock().await.take();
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

        let log_path = resolve_log_path(self.workspace.as_deref());

        #[cfg(target_os = "windows")]
        {
            if let Some(pid) = child.id() {
                match attach_kill_on_close_job(pid) {
                    Ok(job) => life.job = Some(job),
                    Err(err) => {
                        let msg = format!("[py-rpc] warning: {err}");
                        eprintln!("{msg}");
                        if let Some(ref lp) = log_path {
                            let lp_clone = lp.clone();
                            tauri::async_runtime::spawn(async move {
                                append_log_line_async(lp_clone, msg).await;
                            });
                        }
                    }
                }
            }
        }

        let stdin = child
            .stdin
            .take()
            .ok_or_else(|| "无法打开 Python 后端 stdin".to_string())?;
        let stdout = child
            .stdout
            .take()
            .ok_or_else(|| "无法打开 Python 后端 stdout".to_string())?;
        let stderr = child.stderr.take();

        life.generation = life.generation.wrapping_add(1);
        let spawned_gen = life.generation;
        *self.stdin.lock().await = Some(stdin);
        life.child = Some(child);

        let pending_for_stdout = self.pending.clone();
        let stdin_for_stdout = self.stdin.clone();
        let lifecycle_for_stdout = self.lifecycle.clone();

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
                    let mut guard = pending_for_stdout.lock().await;
                    guard.remove(&id)
                };
                if let Some(tx) = tx {
                    if let Some(err) = parsed.get("error") {
                        let _ = tx.send(Err(RpcErrorPayload::from_json_error(err)));
                    } else {
                        let result = parsed.get("result").cloned().unwrap_or(Value::Null);
                        let _ = tx.send(Ok(result));
                    }
                }
            }
            // Only clear lifecycle/stdin/pending if this reader still belongs to the active generation.
            let (stale_child, _stale_job) = {
                let mut life_guard = lifecycle_for_stdout.lock().await;
                if life_guard.generation == spawned_gen {
                    stdin_for_stdout.lock().await.take();
                    let child = life_guard.child.take();
                    #[cfg(target_os = "windows")]
                    let job = life_guard.job.take();
                    #[cfg(not(target_os = "windows"))]
                    let job = ();
                    Self::fail_all_pending(&pending_for_stdout, "Python 后端连接已断开。").await;
                    (child, job)
                } else {
                    #[cfg(target_os = "windows")]
                    let job: Option<WindowsJob> = None;
                    #[cfg(not(target_os = "windows"))]
                    let job = ();
                    (None, job)
                }
            };
            if let Some(mut c) = stale_child {
                let _ = c.kill().await;
                let _ = c.wait().await;
            }
        });

        if let Some(err_stream) = stderr {
            tauri::async_runtime::spawn(async move {
                let mut lines = BufReader::new(err_stream).lines();
                while let Ok(Some(line)) = lines.next_line().await {
                    let formatted = format!("[py-rpc] {line}");
                    eprintln!("{formatted}");
                    if let Some(ref lp) = log_path {
                        append_log_line_async(lp.clone(), formatted).await;
                    }
                }
            });
        }

        Ok(spawned_gen)
    }

    pub async fn call(&self, method: &str, params: Value) -> Result<Value, String> {
        self.call_structured(method, params)
            .await
            .map_err(|e| e.message)
    }

    pub async fn call_structured(
        &self,
        method: &str,
        params: Value,
    ) -> Result<Value, RpcErrorPayload> {
        let id = self.next_id.fetch_add(1, Ordering::Relaxed);
        let payload = json!({
            "jsonrpc": "2.0",
            "id": id,
            "method": method,
            "params": params,
        });
        let mut line = serde_json::to_string(&payload)
            .map_err(|e| RpcErrorPayload::transport(format!("序列化请求失败: {e}")))?;
        line.push('\n');

        let mut attempt = 0;
        let rx = loop {
            let gen = self
                .ensure_started()
                .await
                .map_err(RpcErrorPayload::transport)?;
            let (tx, rx) = oneshot::channel();
            {
                let mut pending_guard = self.pending.lock().await;
                pending_guard.insert(id, tx);
            }
            let write_result = {
                let mut stdin_guard = self.stdin.lock().await;
                match stdin_guard.as_mut() {
                    Some(s) => match s.write_all(line.as_bytes()).await {
                        Ok(()) => s.flush().await.map_err(|e| Some(e)),
                        Err(e) => Err(Some(e)),
                    },
                    None => Err(None),
                }
            };
            match write_result {
                Ok(()) => break rx,
                Err(None) if attempt == 0 => {
                    // TOCTOU: child exited between ensure_started() and acquiring stdin lock.
                    self.pending.lock().await.remove(&id);
                    attempt += 1;
                    continue;
                }
                Err(None) => {
                    self.pending.lock().await.remove(&id);
                    return Err(RpcErrorPayload::transport("Python 后端 stdin 不可用。"));
                }
                Err(Some(e)) => {
                    self.pending.lock().await.remove(&id);
                    self.kill_and_clear_child(gen, "Python 后端连接已中断。").await;
                    return Err(RpcErrorPayload::transport(format!(
                        "写入 Python 后端失败: {e}"
                    )));
                }
            }
        };

        match tokio::time::timeout(Self::timeout_for(method), rx).await {
            Ok(Ok(res)) => res,
            Ok(Err(_)) => Err(RpcErrorPayload::transport("等待后端响应被中断。")),
            Err(_) => {
                self.pending.lock().await.remove(&id);
                Err(RpcErrorPayload::transport(format!("后端请求超时: {method}")))
            }
        }
    }

    /// Gracefully stops the Python child only if it was actually spawned.
    pub async fn shutdown(&self) {
        {
            let mut life = self.lifecycle.lock().await;
            life.shutting_down = true;
        }
        // Send rpc.shutdown and immediately close stdin, bounded so a frozen pipe never blocks exit.
        let _ = tokio::time::timeout(Duration::from_millis(500), async {
            let mut stdin_guard = self.stdin.lock().await;
            if let Some(mut stdin) = stdin_guard.take() {
                let msg = json!({"jsonrpc": "2.0", "method": "rpc.shutdown", "params": {}});
                if let Ok(mut line) = serde_json::to_string(&msg) {
                    line.push('\n');
                    let _ = stdin.write_all(line.as_bytes()).await;
                    let _ = stdin.flush().await;
                }
            }
        })
        .await;
        Self::fail_all_pending(&self.pending, "应用正在退出。").await;

        let (maybe_child, _maybe_job) = {
            let mut life = self.lifecycle.lock().await;
            let child = life.child.take();
            #[cfg(target_os = "windows")]
            let job = life.job.take();
            #[cfg(not(target_os = "windows"))]
            let job = ();
            (child, job)
        };

        if let Some(mut child) = maybe_child {
            if tokio::time::timeout(SHUTDOWN_TIMEOUT, child.wait())
                .await
                .is_err()
            {
                let _ = child.kill().await;
                let _ = child.wait().await;
            }
        }
        // Dropping `_maybe_job` closes the Job Object handle on Windows, ensuring any stray child exits.
    }
}

#[cfg(test)]
mod tests {
    use super::{append_log_line, PythonBridge, RpcErrorPayload};
    use serde_json::json;
    use std::fs;
    use std::time::{Duration, SystemTime, UNIX_EPOCH};

    #[test]
    fn rpc_error_payload_preserves_code_message_and_data() {
        let raw = json!({
            "code": -32010,
            "message": "需要确认摘要审查",
            "data": { "error_type": "ClientError" }
        });
        let parsed = RpcErrorPayload::from_json_error(&raw);
        assert_eq!(parsed.code, -32010);
        assert_eq!(parsed.message, "需要确认摘要审查");
        assert_eq!(
            parsed.data,
            Some(json!({ "error_type": "ClientError" }))
        );
        let wire = serde_json::to_value(&parsed).unwrap();
        assert_eq!(wire["code"], -32010);
        assert_eq!(wire["message"], "需要确认摘要审查");
        assert_eq!(wire["data"]["error_type"], "ClientError");
        assert_eq!(parsed.to_string(), "需要确认摘要审查");
    }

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

    #[test]
    fn append_log_line_creates_dir_and_rotates_cleanly() {
        let stamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("icn-log-test-{stamp}"));
        let log = dir.join("logs").join("rpc.log");
        let rotated = log.with_extension("log.1");

        append_log_line(&log, "first line", 64);
        append_log_line(&log, "second line exceeds limit when repeated aaaaaaaaaaaaaaaa", 64);
        append_log_line(&log, "after rotate", 64);

        assert!(log.is_file());
        assert!(rotated.is_file());
        let cur = fs::read_to_string(&log).unwrap();
        assert!(cur.contains("after rotate"));
        let prev = fs::read_to_string(&rotated).unwrap();
        assert!(prev.contains("first line"));

        let _ = fs::remove_dir_all(&dir);
    }
}
