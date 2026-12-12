import AppKit
import Observation

@MainActor @Observable
final class ModelInstaller {
    private struct Event: Decodable {
        let status: String
        let done: Int64
        let total: Int64
    }
    nonisolated static let key = "personalASRPath"
    nonisolated static var destination: URL {
        PersonalWorkspace.root.appending(path: "models/qwen3-asr-1.7b-bf16")
    }
    nonisolated static var location: URL {
        if let path = UserDefaults.standard.string(forKey: key) { return URL(fileURLWithPath: path) }
        let legacy = URL.applicationSupportDirectory.appending(path: "iCourseQwen/models/qwen3-asr-1.7b-bf16")
        return FileManager.default.fileExists(atPath: legacy.appending(path: "model.safetensors").path) ? legacy : destination
    }

    var ready = false
    var running = false
    var progress = 0.0
    var downloading = false
    var speed = ""
    var status = "尚未检查"
    var path = ModelInstaller.location
    private var process: Process?
    private var paused = false

    func pause() {
        paused = true
        if let process, process.isRunning { process.terminate() }
    }

    func select(_ bridge: Bridge) {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.prompt = "校验并使用"
        if panel.runModal() == .OK, let url = panel.url { inspect(bridge, folder: url) }
    }

    func inspect(_ bridge: Bridge, folder: URL? = nil, download: Bool = false) {
        guard !running else { return }
        let target = download ? Self.destination : folder ?? Self.location
        let p = Process(), output = Pipe()
        p.executableURL = bridge.python
        p.standardOutput = output
        p.standardError = FileHandle.nullDevice
        p.standardInput = FileHandle.nullDevice
        p.currentDirectoryURL = bridge.projectRoot
        do {
            p.arguments = ["-I", "-B", try bridge.helper("mac_model.py").path,
                           download ? "download" : "check", target.path]
            try p.run()
        } catch {
            status = "无法启动模型管理器"
            return
        }
        process = p
        paused = false
        running = true
        path = target
        downloading = false
        speed = ""
        ready = false
        progress = 0
        status = "正在校验文件…"
        Task {
            defer { running = false; process = nil }
            var result = "failed"
            var sample: (Double, Int64)?
            do {
                for try await line in output.fileHandleForReading.bytes.lines {
                    let event = try JSONDecoder().decode(Event.self, from: Data(line.utf8))
                    result = event.status
                    downloading = result == "downloading"
                    if event.done > 0 { progress = Double(event.done) / Double(max(1, event.total)) }
                    if downloading {
                        let now = ProcessInfo.processInfo.systemUptime
                        if let (start, bytes) = sample, now - start >= 0.8 {
                            speed = String(format: "%.1f MB/s", Double(event.done - bytes) / (now - start) / 1e6)
                            sample = (now, event.done)
                        } else if sample == nil { sample = (now, event.done) }
                        status = String(format: "已下载 %.2f / %.2f GB", Double(event.done)/1e9, Double(event.total)/1e9)
                    } else if result == "connecting" {
                        status = "正在连接模型源…"
                        sample = nil
                        speed = ""
                    } else if result == "checking" { status = "正在校验文件…" }
                }
            } catch { result = "failed" }
            if target != Self.destination && result == "missing" { progress = 0 }
            if paused { status = "已暂停，继续下载会复用已有文件"; return }
            switch result {
            case "ready":
                ready = true
                path = target
                UserDefaults.standard.set(target.path, forKey: Self.key)
                status = "模型已就绪 · 校验通过"
            case "missing": status = folder == nil ? "需要下载或选择已有模型" : "所选文件不完整或版本不匹配"
            case "space": status = "可用空间不足，请清理磁盘后重试"
            case "locked": status = "另一个窗口正在下载"
            case "network": status = "连接中断，请检查网络后继续下载"
            case "disk": status = "无法读写文件，请检查目录权限"
            default: status = "校验失败，请重新选择或下载"
            }
        }
    }
}
