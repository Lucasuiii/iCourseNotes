import Foundation

/// Runs `bridge/app_bridge.py` with the shared Python environment. Each call is
/// one short-lived process that prints a single JSON object.
struct Bridge: Sendable {
    let account: LocalAccount
    let engineRoot: URL
    let personal: Bool
    var projectRoot: URL { personal ? account.root : engineRoot }
    var credentials: DesktopCredentials {
        DesktopCredentials(root: projectRoot, engine: runtimeRoot,
                           campusPeer: hasProjectSettings ? (personal ? engineRoot : account.root) : nil,
                           personal: personal)
    }

    init(projectRoot: URL, personal: Bool = false, account: LocalAccount = .current) {
        self.account = account
        self.engineRoot = projectRoot
        self.personal = personal
    }

    static var bundledEngine: URL? {
        guard let root = Bundle.main.resourceURL?.appending(path: "engine"),
              FileManager.default.isExecutableFile(atPath: root.appending(path: "python/bin/python3").path)
        else { return nil }
        return root
    }

    var runtimeRoot: URL { personal ? Self.bundledEngine ?? engineRoot : engineRoot }
    var bundled: Bool { FileManager.default.fileExists(atPath: runtimeRoot.appending(path: "source/revision").path) }
    var python: URL { runtimeRoot.appending(path: bundled ? "python/bin/python3" : "work/qwen-local-asr-test-env/bin/python") }

    func helper(_ name: String) throws -> URL {
        if bundled { return runtimeRoot.appending(path: "source/scripts/" + name) }
        let runtime = runtimeRoot.appending(path: "work/local-runtime").resolvingSymlinksInPath()
        struct Source: Decodable { let path: String }
        let pointer = try Data(contentsOf: runtime.appending(path: "active-source.json"))
        let path = try JSONDecoder().decode(Source.self, from: pointer).path
        let file = URL(fileURLWithPath: path).appending(path: "scripts/" + name).resolvingSymlinksInPath()
        guard file.path.hasPrefix(runtime.path + "/"), FileManager.default.fileExists(atPath: file.path) else {
            throw DesktopCredentials.Failure.unavailable
        }
        return file
    }
    /// Packaged builds use their bundled bridge.
    /// No compile-time source path is used, so builds do not embed the builder's directories.
    var script: URL {
        if let bundled = Bundle.main.resourceURL?.appending(path: "bridge/app_bridge.py"),
           FileManager.default.fileExists(atPath: bundled.path) { return bundled }
        if let source = try? Data(contentsOf: engineRoot.appending(path: "work/local-runtime/active-source.json")),
           let config = try? JSONSerialization.jsonObject(with: source) as? [String: Any],
           let path = config["path"] as? String {
            let bridge = URL(fileURLWithPath: path).appending(path: "macos-app/bridge/app_bridge.py")
            if FileManager.default.fileExists(atPath: bridge.path) { return bridge }
        }
        return engineRoot.appending(path: "local-app/bridge/app_bridge.py")
    }

    static func configured(_ root: URL) -> Bridge {
        let engine = Bridge(projectRoot: root)
        return Bridge(projectRoot: root, personal: !engine.hasProjectSettings ||
                      engine.account.defaults.bool(forKey: PersonalWorkspace.preference))
    }

    var hasProjectSettings: Bool {
        let pointer = engineRoot.appending(path: "work/local-runtime/active-source.json")
        guard let data = try? Data(contentsOf: pointer),
              let config = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let path = config["path"] as? String else { return false }
        return FileManager.default.fileExists(atPath: URL(fileURLWithPath: path)
            .appending(path: ".local-history-refresh/settings.json").path)
    }

    static func isProject(_ url: URL) -> Bool {
        FileManager.default.fileExists(atPath: url.appending(path: "work/local-runtime/active-source.json").path)
    }

    static func availableProject(_ url: URL, for account: LocalAccount) -> Bool {
        func locations(_ root: URL) -> Set<String> {
            let work = root.appending(path: "work")
            var paths = [root, work, work.appending(path: "local-runtime")]
            if let data = try? Data(contentsOf: work.appending(path: "local-runtime/active-source.json")),
               let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               let source = object["path"] as? String { paths.append(URL(fileURLWithPath: source)) }
            return Set(paths.map { $0.standardizedFileURL.resolvingSymlinksInPath().path })
        }
        let requested = locations(url)
        return LocalAccount.all.filter { $0 != account }.allSatisfy { other in
            let root = other == .original ? locateProject(for: .original) :
                other.defaults.string(forKey: "projectRoot").map { URL(fileURLWithPath: $0) }
            return root.map { requested.isDisjoint(with: locations($0)) } ?? true
        }
    }

    /// Saved choice first, then the folder that contains the app (and its parents).
    static func locateProject(for account: LocalAccount = .current) -> URL? {
        if let saved = account.defaults.string(forKey: "projectRoot") {
            let url = URL(fileURLWithPath: saved)
            if isProject(url), account == .original || availableProject(url, for: account) { return url }
        }
        guard account == .original else { return bundledEngine }
        var url = Bundle.main.bundleURL.deletingLastPathComponent()
        for _ in 0..<4 {
            if isProject(url) { return url }
            let adjacent = url.appending(path: "运行依赖")
            if isProject(adjacent) { return adjacent }
            url = url.deletingLastPathComponent()
        }
        return bundledEngine
    }

    func run<T: Decodable>(_ args: [String], input: Data? = nil, as type: T.Type, timeout: TimeInterval = 120, handoutAPI: Bool = false, selection: HandoutProfile? = nil,
                           onProgress: (@Sendable (Data) -> Void)? = nil) async throws -> T {
        let data = try await raw(args, input: input, timeout: timeout, handoutAPI: handoutAPI, selection: selection, onProgress: onProgress)
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        do {
            return try decoder.decode(T.self, from: data)
        } catch {
            if let generic = try? decoder.decode(ActionResponse.self, from: data), !generic.ok {
                throw BridgeError(message: generic.message ?? "后端错误：\(generic.errorType ?? "未知")")
            }
            throw BridgeError(message: "无法解析后端返回（\(type)）")
        }
    }

    private var otpHelper: String? {
        Bundle.main.url(forAuxiliaryExecutable: "ICourseOTP")?.path
    }

    var courseKey: String {
        personal ? account.courseKey : "localCourses." + projectRoot.path + "." + RepositoryPicker.current(self)
    }

    var executablePath: String {
        let system = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        return bundled ? python.deletingLastPathComponent().path + ":" + system : system
    }

    func exchange<T: Decodable>(_ name: String, in root: URL, request: [String: Any],
                                timeout seconds: Double) throws -> T {
        let process = Process(), input = Pipe(), output = Pipe()
        process.executableURL = python
        process.currentDirectoryURL = root
        let helper = try name == "model_catalog.py"
            ? script.deletingLastPathComponent().appending(path: name) : helper(name)
        var environment = ["PATH": executablePath, "HOME": URL.homeDirectory.path]
        if name == "mac_credentials.py" { environment["ICOURSE_MAC_OTP_HELPER"] = otpHelper }
        process.environment = environment
        process.arguments = ["-I", "-B", helper.path]
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        let payload = try JSONSerialization.data(withJSONObject: request)
        try process.run()
        let timeout = DispatchWorkItem { if process.isRunning { process.terminate() } }
        DispatchQueue.global().asyncAfter(deadline: .now() + seconds, execute: timeout)
        defer { timeout.cancel() }
        try input.fileHandleForWriting.write(contentsOf: payload)
        try input.fileHandleForWriting.close()
        let result = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        if process.terminationStatus == 2 { throw DesktopCredentials.Failure.invalid }
        guard process.terminationStatus == 0 else { throw DesktopCredentials.Failure.unavailable }
        return try JSONDecoder().decode(T.self, from: result)
    }

    func raw(_ args: [String], input: Data? = nil, timeout: TimeInterval, handoutAPI: Bool = false, selection: HandoutProfile? = nil,
                           onProgress: (@Sendable (Data) -> Void)? = nil) async throws -> Data {
        let python = python, script = script, root = projectRoot
        return try await withCheckedThrowingContinuation { cont in
            DispatchQueue.global(qos: .userInitiated).async {
                let p = Process()
                p.executableURL = python
                p.arguments = [script.path] + args
                p.currentDirectoryURL = root
                var env = ProcessInfo.processInfo.environment
                env["ICOURSE_LOCAL_COURSES"] = account.defaults.string(forKey: courseKey)
                env["ICOURSE_PERSONAL"] = nil
                env["ICOURSE_MAC_CREDENTIALS"] = nil
                env[AISettings.routes] = nil
                env["ICOURSE_HANDOUT_API"] = nil
                if personal {
                    let allowed = ["HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL"]
                    env = env.filter { allowed.contains($0.key) }
                    env["ICOURSE_PERSONAL"] = "1"
                    env["ICOURSE_ENGINE_ROOT"] = runtimeRoot.path
                    env["PYTHONNOUSERSITE"] = "1"
                    env["ICOURSE_MAC_MODEL"] = ModelInstaller.location.path
                    env["COURSE_IDS"] = account.defaults.string(forKey: courseKey) ?? ""
                }
                env["ICOURSE_MAC_OTP_HELPER"] = ["scan", "start", "resume", "reprocess"].contains(args.first ?? "") ? otpHelper : nil
                env["ICOURSE_QWEN_LOW_MEMORY"] = account.defaults.bool(forKey: "qwenLowMemory") ? "1" : "0"
                env["PATH"] = executablePath
                if !bundled {
                    env["DYLD_FALLBACK_LIBRARY_PATH"] = "/opt/homebrew/lib"
                }
                env["PYTHONDONTWRITEBYTECODE"] = "1"
                env["ICOURSE_PROJECT_ROOT"] = root.path
                do {
                    if personal {
                        guard let key = try DesktopCredentials(root: root, database: true).read()["key"], key.count >= 32 else {
                            throw BridgeError(message: "个人笔记库密钥不可用，请检查钥匙串。")
                        }
                        env["DB_ENCRYPTION_KEY"] = key
                    }
                    if handoutAPI {
                        let (service, profile) = try self.handoutService(matching: selection)
                        guard profile.api != nil else { throw BridgeError(message: "讲义润色模型已更改，请重新确认。") }
                        env["ICOURSE_HANDOUT_API"] = String(decoding: try JSONEncoder().encode(service), as: UTF8.self)
                    }
                    try self.credentials.apply(to: &env, command: args.first)
                    if args.contains("--agy-model") { env[AISettings.routes] = nil }
                    if personal && ["scan", "start", "resume", "reprocess"].contains(args.first ?? "") {
                        guard env["STUID"] != nil else { throw BridgeError(message: "请先在设置中保存校园账号。") }
                        if args.contains("--deepseek") && env[AISettings.routes] == nil && env["DEEPSEEK_API_KEY"] == nil {
                            throw BridgeError(message: "请先在设置中添加 API 服务，或选择本机 Antigravity。")
                        }
                    }
                } catch let error as BridgeError {
                    cont.resume(throwing: error)
                    return
                } catch let error as DesktopCredentials.Failure {
                    cont.resume(throwing: BridgeError(message: error.message))
                    return
                } catch {
                    cont.resume(throwing: BridgeError(message: "无法读取钥匙串，请在设置中检查凭据。"))
                    return
                }
                p.environment = env
                let inp = input != nil ? Pipe() : nil
                let out = Pipe(), err = Pipe()
                if let inp { p.standardInput = inp }
                p.standardOutput = out
                p.standardError = err
                do {
                    try p.run()
                } catch {
                    cont.resume(throwing: BridgeError(message: "无法启动 Python 环境：\(python.path)"))
                    return
                }
                // Start the deadline before a large request can fill the input pipe.
                let timer = DispatchWorkItem { if p.isRunning { p.terminate() } }
                DispatchQueue.global().asyncAfter(deadline: .now() + timeout, execute: timer)
                let streams = DispatchGroup()
                if let inp, let input {
                    DispatchQueue.global().async(group: streams) {
                        let writer = inp.fileHandleForWriting
                        _ = fcntl(writer.fileDescriptor, F_SETNOSIGPIPE, 1)
                        try? writer.write(contentsOf: input)
                        try? writer.close()
                    }
                }
                // One reader per stream. Finish progress delivery before returning
                // so a delayed callback cannot update the next operation.
                DispatchQueue.global().async(group: streams) {
                    while true {
                        let data = err.fileHandleForReading.availableData
                        if data.isEmpty { break }
                        onProgress?(data)
                    }
                }
                let result = out.fileHandleForReading.readDataToEndOfFile()
                p.waitUntilExit()
                timer.cancel()
                streams.wait()
                if p.terminationReason == .uncaughtSignal {
                    let message = p.terminationStatus == SIGTERM ? "后端超时" : "后端意外退出"
                    cont.resume(throwing: BridgeError(message: message))
                } else if result.isEmpty {
                    cont.resume(throwing: BridgeError(message: "后端没有返回结果"))
                } else {
                    cont.resume(returning: result)
                }
            }
        }
    }
}
