import SwiftUI
import CryptoKit

struct MacRelease: Decodable {
    struct Asset: Decodable {
        let name: String
        let digest: String?
        let size: Int64
    }
    let tag_name: String
    let body: String?
    let assets: [Asset]
    let prerelease, draft: Bool
    var version: String { String(tag_name.dropFirst("macos-app-v".count)) }
    var package: Asset? { assets.first { $0.name == "iCourseNotes-macOS-\(version)-arm64.zip" } }
    func newer(than local: String) -> Bool {
        guard !prerelease, !draft, tag_name.range(of: #"^macos-app-v[0-9]+\.[0-9]+\.[0-9]+$"#, options: .regularExpression) != nil,
              package != nil else { return false }
        return version.compare(local, options: .numeric) == .orderedDescending
    }

    func verify(_ zip: URL) throws {
        guard let package, package.size > 0,
              (try zip.resourceValues(forKeys: [.fileSizeKey])).fileSize == Int(package.size) else { throw UpdateError.invalid }
        let file = try FileHandle(forReadingFrom: zip)
        defer { try? file.close() }
        var hash = SHA256()
        while let data = try file.read(upToCount: 1 << 20), !data.isEmpty { hash.update(data: data) }
        let digest = hash.finalize().map { String(format: "%02x", $0) }.joined()
        guard package.digest == "sha256:" + digest else { throw UpdateError.invalid }
    }
}

private enum UpdateError: Error { case invalid, busy }

private final class DownloadProgress: NSObject, URLSessionDownloadDelegate, @unchecked Sendable {
    let update: @Sendable (Int64) -> Void
    init(_ update: @escaping @Sendable (Int64) -> Void) { self.update = update }
    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {}
    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didWriteData bytesWritten: Int64,
                    totalBytesWritten: Int64, totalBytesExpectedToWrite: Int64) { update(totalBytesWritten) }
}

@MainActor @Observable final class AppUpdates {
    var visible = false
    var busy = false
    var message = ""
    var progress: Double?
    var release: MacRelease?
    let current = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0.0.0"
    private var checked = false

    func check(automatic: Bool) async {
        if !automatic { visible = true }
        guard !busy else { return }
        if automatic && (checked || current == "0.0.0" || UserDefaults.standard.bool(forKey: "disableUpdateCheck")) { return }
        checked = true
        busy = true
        defer { busy = false }
        message = "正在检查官方版本…"
        release = nil
        do {
            let url = URL(string: "https://api.github.com/repos/Lucasuiii/iCourseNotes/releases?per_page=30")!
            let (data, response) = try await URLSession.shared.data(for: URLRequest(url: url, timeoutInterval: 12))
            guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw UpdateError.invalid }
            let releases = try JSONDecoder().decode([MacRelease].self, from: data)
            release = releases.filter { $0.newer(than: current) }.max { $0.version.compare($1.version, options: .numeric) == .orderedAscending }
            if let release {
                message = "可更新到 \(release.version)"
                visible = true
            } else { message = "当前版本 \(current)，没有可用更新。" }
        } catch { message = "暂时无法检查更新，请稍后重试。" }
    }

    func install(_ model: AppModel) async {
        guard !busy, let release, let asset = release.package else { return }
        busy = true
        progress = 0
        defer { busy = false; progress = nil }
        let fm = FileManager.default
        let currentApp = Bundle.main.bundleURL
        let parent = currentApp.deletingLastPathComponent()
        let stage = parent.appending(path: ".icourse-update-" + UUID().uuidString)
        let backup = stage.appending(path: "Previous.app")
        let app = stage.appending(path: "iCourseNotes.app")
        var keep = false
        defer { if !keep { try? fm.removeItem(at: stage) } }
        do {
            guard asset.size > 0, asset.digest?.hasPrefix("sha256:") == true, currentApp.pathExtension == "app" else { throw UpdateError.invalid }
            try fm.createDirectory(at: stage, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
            message = "正在下载 " + ByteCountFormatter.string(fromByteCount: asset.size, countStyle: .file)
            let delegate = DownloadProgress { [weak self] count in
                Task { @MainActor in self?.progress = min(1, Double(count) / Double(asset.size)) }
            }
            let url = URL(string: "https://github.com/Lucasuiii/iCourseNotes/releases/download/\(release.tag_name)/\(asset.name)")!
            let (zip, response) = try await URLSession.shared.download(for: URLRequest(url: url), delegate: delegate)
            defer { try? fm.removeItem(at: zip) }
            guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw UpdateError.invalid }
            message = "正在核对安装包与签名…"
            try await Task.detached {
                try release.verify(zip)
                try Self.run("/usr/bin/ditto", ["-x", "-k", zip.path, stage.path])
                guard try app.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink == false,
                      let bundle = Bundle(url: app), bundle.bundleIdentifier == "io.github.lucasuiii.icoursenotes",
                      bundle.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String == release.version,
                      fm.isExecutableFile(atPath: app.appending(path: "Contents/Resources/engine/python/bin/python3").path)
                else { throw UpdateError.invalid }
                var flags = ["--verify", "--deep", "--strict"]
                var code: SecStaticCode?
                var info: CFDictionary?
                guard SecStaticCodeCreateWithPath(currentApp as CFURL, [], &code) == errSecSuccess, let code,
                      SecCodeCopySigningInformation(code, SecCSFlags(rawValue: kSecCSSigningInformation), &info) == errSecSuccess else { throw UpdateError.invalid }
                if let team = (info as? [String: Any])?[kSecCodeInfoTeamIdentifier as String] as? String {
                    flags += ["-R=anchor apple generic and certificate leaf[subject.OU] = \"\(team)\""]
                }
                try Self.run("/usr/bin/codesign", flags + [app.path])
            }.value
            await model.refreshStatus()
            guard model.status != nil, model.statusError == nil, model.status?.workerActive != true,
                  model.status?.queues?.contains(where: \.coordinatorAlive) != true, model.busyAction == nil,
                  !model.installer.running, !model.publicationBusy, !model.startingPush, !model.syncing else { throw UpdateError.busy }
            try fm.moveItem(at: currentApp, to: backup)
            do {
                try fm.moveItem(at: app, to: currentApp)
                let config = NSWorkspace.OpenConfiguration()
                config.createsNewApplicationInstance = true
                _ = try await NSWorkspace.shared.openApplication(at: currentApp, configuration: config)
            } catch {
                keep = true
                if fm.fileExists(atPath: currentApp.path) { try fm.moveItem(at: currentApp, to: app) }
                try fm.moveItem(at: backup, to: currentApp)
                keep = false
                throw error
            }
            try? fm.removeItem(at: stage)
            NSApp.terminate(nil)
        } catch UpdateError.busy {
            message = "请等待任务结束并确认工作区可用后重试。"
        } catch {
            message = keep ? "旧版保留在 \(backup.path)" : "未安装更新。请检查网络、安装目录写入权限和官方包校验信息。"
        }
    }

    nonisolated private static func run(_ tool: String, _ args: [String]) throws {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: tool)
        p.arguments = args
        try p.run()
        p.waitUntilExit()
        guard p.terminationStatus == 0 else { throw UpdateError.invalid }
    }
}

struct UpdatePanel: View {
    let updates: AppUpdates
    let model: AppModel
    @AppStorage("disableUpdateCheck") private var disabled = false
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(updates.message).font(.headline)
            if let body = updates.release?.body { ScrollView { Text(body).textSelection(.enabled) }.frame(maxHeight: 230) }
            if let progress = updates.progress { ProgressView(value: progress) }
            Toggle("启动时检查官方更新", isOn: Binding(get: { !disabled }, set: { disabled = !$0 }))
            HStack {
                Link("官方发布页", destination: URL(string: "https://github.com/Lucasuiii/iCourseNotes/releases")!)
                Spacer()
                Button("关闭") { updates.visible = false }.disabled(updates.progress != nil)
                if updates.release != nil {
                    Button("更新并重启") { Task { await updates.install(model) } }.disabled(updates.busy)
                }
            }
        }.padding(24).frame(width: 480).interactiveDismissDisabled(updates.progress != nil)
    }
}
