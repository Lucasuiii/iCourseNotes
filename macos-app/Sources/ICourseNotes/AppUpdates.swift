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
    var signature: Asset? { assets.first { $0.name == "SHA256SUMS.sig" && $0.size == 64 } }
    func validateSignature(_ signature: Data, checksums: Data, publicKey: Data) throws {
        let key = try Curve25519.Signing.PublicKey(rawRepresentation: publicKey)
        guard let package, let digest = package.digest, digest.hasPrefix("sha256:"),
              checksums.count <= 4096, key.isValidSignature(signature, for: checksums),
              String(decoding: checksums, as: UTF8.self).split(separator: "\n").contains(where: {
                  String($0) == String(digest.dropFirst(7)) + "  " + package.name
              }) else { throw UpdateError.invalid }
    }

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
    private let signingKey = (Bundle.main.object(forInfoDictionaryKey: "UpdatePublicKey") as? String)
        .flatMap { Data(base64Encoded: $0) }
    private let team: String? = {
        var code: SecStaticCode?
        var info: CFDictionary?
        guard SecStaticCodeCreateWithPath(Bundle.main.bundleURL as CFURL, [], &code) == errSecSuccess, let code,
              SecCodeCopySigningInformation(code, SecCSFlags(rawValue: kSecCSSigningInformation), &info) == errSecSuccess else { return nil }
        return (info as? [String: Any])?[kSecCodeInfoTeamIdentifier as String] as? String
    }()
    var canReplace: Bool { team != nil || signingKey != nil }
    var verifiesPublisher: Bool { signingKey != nil }

    private func metadata(_ name: String, for release: MacRelease) async throws -> Data {
        guard release.assets.contains(where: { $0.name == name && $0.size > 0 && $0.size <= 4096 }) else { throw UpdateError.invalid }
        let url = URL(string: "https://github.com/Lucasuiii/iCourseNotes/releases/download/\(release.tag_name)/\(name)")!
        let (data, response) = try await URLSession.shared.data(from: url)
        guard (response as? HTTPURLResponse)?.statusCode == 200, data.count <= 4096 else { throw UpdateError.invalid }
        return data
    }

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
        let parent = canReplace ? currentApp.deletingLastPathComponent() : fm.temporaryDirectory
        let stage = parent.appending(path: ".icourse-update-" + UUID().uuidString)
        let backup = stage.appending(path: "Previous.app")
        let app = stage.appending(path: "iCourseNotes.app")
        var keep = false
        defer { if !keep { try? fm.removeItem(at: stage) } }
        do {
            guard asset.size > 0, asset.digest?.hasPrefix("sha256:") == true, currentApp.pathExtension == "app" else { throw UpdateError.invalid }
            if let signingKey {
                guard release.signature != nil else { throw UpdateError.invalid }
                let signature = try await metadata("SHA256SUMS.sig", for: release)
                let sums = try await metadata("SHA256SUMS.txt", for: release)
                try release.validateSignature(signature, checksums: sums, publicKey: signingKey)
            }
            try fm.createDirectory(at: stage, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
            message = "正在下载 " + ByteCountFormatter.string(fromByteCount: asset.size, countStyle: .file)
            let delegate = DownloadProgress { [weak self] count in
                Task { @MainActor in
                    if self?.progress != nil { self?.progress = min(1, Double(count) / Double(asset.size)) }
                }
            }
            let url = URL(string: "https://github.com/Lucasuiii/iCourseNotes/releases/download/\(release.tag_name)/\(asset.name)")!
            let (zip, response) = try await URLSession.shared.download(for: URLRequest(url: url), delegate: delegate)
            defer { try? fm.removeItem(at: zip) }
            guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw UpdateError.invalid }
            if !canReplace {
                message = "正在核对下载大小和 SHA-256…"
                try await Task.detached { try release.verify(zip) }.value
                let folder = try fm.url(for: .downloadsDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
                let destination = folder.appending(path: asset.name)
                do {
                    try fm.moveItem(at: zip, to: destination)
                } catch {
                    message = "无法保存到下载目录。请检查写入权限或移走同名文件后重试。"
                    return
                }
                NSWorkspace.shared.activateFileViewerSelecting([destination])
                message = "文件校验通过。请退出应用，解压后替换旧版。"
                return
            }
            let team = self.team
            message = "正在核对安装包与签名…"
            try await Task.detached {
                try release.verify(zip)
                try Self.run("/usr/bin/ditto", ["-x", "-k", zip.path, stage.path])
                guard try app.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink == false,
                      let bundle = Bundle(url: app), bundle.bundleIdentifier == "io.github.lucasuiii.icoursenotes",
                      bundle.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String == release.version,
                      (bundle.object(forInfoDictionaryKey: "UpdatePublicKey") as? String) ==
                        (Bundle.main.object(forInfoDictionaryKey: "UpdatePublicKey") as? String),
                      fm.isExecutableFile(atPath: app.appending(path: "Contents/Resources/engine/python/bin/python3").path)
                else { throw UpdateError.invalid }
                var flags = ["--verify", "--deep", "--strict"]
                if let team {
                    flags += ["-R=anchor apple generic and certificate leaf[subject.OU] = \"\(team)\""]
                }
                try Self.run("/usr/bin/codesign", flags + [app.path])
            }.value
            await model.refreshStatus()
            guard model.status != nil, model.statusError == nil, model.status?.workerActive != true,
                  model.status?.queues?.contains(where: \.coordinatorAlive) != true, model.busyAction == nil,
                  !model.installer.running, !model.starting, !model.scanning, model.exporting == nil, !model.publicationBusy, !model.startingPush, !model.syncing else { throw UpdateError.busy }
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
            if updates.verifiesPublisher {
                Label("更新前验证发布者签名与文件完整性", systemImage: "checkmark.shield")
                    .font(.callout).foregroundStyle(.secondary)
            }
            if updates.release != nil && !updates.canReplace {
                Text("当前版本使用临时签名。校验通过后会在访达中显示 ZIP，请核对来源并手动安装。")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            Toggle("启动时检查官方更新", isOn: Binding(get: { !disabled }, set: { disabled = !$0 }))
            HStack {
                Link("官方发布页", destination: URL(string: "https://github.com/Lucasuiii/iCourseNotes/releases")!)
                Spacer()
                Button("关闭") { updates.visible = false }.disabled(updates.progress != nil)
                if updates.release != nil {
                    Button(updates.canReplace ? "更新并重启" : "下载并校验") { Task { await updates.install(model) } }.disabled(updates.busy)
                }
            }
        }.padding(24).frame(width: 480).interactiveDismissDisabled(updates.progress != nil)
    }
}
