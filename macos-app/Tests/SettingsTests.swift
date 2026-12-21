import XCTest
import PDFKit
@testable import ICourseNotes

final class SettingsTests: XCTestCase {
    func testLocalAccountIsolation() {
        let first = LocalAccount(id: UUID()), second = LocalAccount(id: UUID())
        let key = "displayUsername"
        defer { first.defaults.removeObject(forKey: key) }
        first.defaults.set("Account A", forKey: key)
        XCTAssertEqual(first.name, "Account A")
        XCTAssertNil(second.defaults.string(forKey: key))
        XCTAssertNotEqual(first.courseKey, second.courseKey)
        XCTAssertEqual(LocalAccount.original.root, PersonalWorkspace.root)
        XCTAssertNotEqual(first.root, LocalAccount.original.root)
        let bridge = Bridge(projectRoot: URL.temporaryDirectory, personal: true, account: second)
        XCTAssertEqual(bridge.projectRoot, second.root)
        XCTAssertNotEqual(bridge.projectRoot, first.root)
    }

    func testMaterialsByTerm() throws {
        let note = NoteRow(subId: "1", courseId: "old", courseTitle: "数学", date: "", title: "",
                           source: .data, status: nil, figures: nil, emailed: false, termLabel: "2025–2026 春季学期")
        let data = Data("""
        [{"courseId":"new","courseTitle":"数学","subId":"2","date":"2027-01-12"},
         {"courseId":"old","courseTitle":"数学","subId":"3","date":"2026-09-02"},
         {"courseId":"unknown","courseTitle":"其他课","subId":"4","date":""}]
        """.utf8)
        let rows = try JSONDecoder().decode([InventoryLecture].self, from: data)
        let entries = MaterialCourse.index(notes: [note], ready: rows)
        XCTAssertEqual(entries.map(\.id), ["new", "old", "unknown"])
        XCTAssertEqual(entries.first?.term, "2026–2027 秋季学期")
        XCTAssertEqual(MaterialCourse.selected(in: entries, target: nil, term: note.termLabel)?.id, "old")
        XCTAssertEqual(MaterialCourse.selected(in: entries, target: "new", term: note.termLabel)?.id, "new")
        XCTAssertEqual(MaterialCourse.selected(in: entries, target: nil, term: "missing")?.id, "new")
        XCTAssertNil(MaterialCourse.selected(in: [], target: nil))
    }

    func testScope() throws {
        let values = ["STUID":"1", "UISPSW":"pass", "DEEPSEEK_API_KEY":"test", "GH_TOKEN":"ignored"]
        XCTAssertEqual(DesktopCredentials.fields(values, for: "scan"), ["STUID":"1", "UISPSW":"pass", "UIS_OTP_SECRET":""])
        XCTAssertEqual(DesktopCredentials.fields(values, for: "start")[DesktopCredentials.api], "test")
        XCTAssertNil(DesktopCredentials.fields(values, for: "resume")["GH_TOKEN"])
        var env = ["PATH":"/bin"]
        try DesktopCredentials.apply(to: &env, command: "status", root: URL(fileURLWithPath: "/tmp"))
        XCTAssertEqual(env, ["PATH":"/bin"])
    }
}

extension SettingsTests {
    func testLegacyProject() throws {
        let fm = FileManager.default
        let root = fm.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? fm.removeItem(at: root) }
        let runtime = root.appending(path: "work/local-runtime")
        let project = runtime.appending(path: "fixture")
        let python = root.appending(path: "work/qwen-local-asr-test-env/bin")
        for path in [python, project.appending(path: ".local-history-refresh"), project.appending(path: "scripts")] {
            try fm.createDirectory(at: path, withIntermediateDirectories: true)
        }
        let repo = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let executable = python.appending(path: "python")
        try Data("#!/bin/sh\nexec /usr/bin/python3 \"$@\"\n".utf8).write(to: executable)
        try fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: executable.path)
        try fm.createSymbolicLink(at: project.appending(path: "src"), withDestinationURL: repo.appending(path: "src"))
        try fm.copyItem(at: repo.appending(path: "scripts/mac_credentials.py"), to: project.appending(path: "scripts/mac_credentials.py"))
        try JSONEncoder().encode(["path":project.path]).write(to: runtime.appending(path: "active-source.json"))
        let config = project.appending(path: ".local-history-refresh/settings.json")
        let env = project.appending(path: "fixture.env")
        let original = Data("StuId=123\nUISPsw='a $ b'\nGH_TOKEN=ignore\nDEEPSEEK_API_KEY=test\n".utf8)
        try original.write(to: env)
        try JSONEncoder().encode(["env_files":[env.path]]).write(to: config)
        for url in [config, env] { try fm.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path) }
        XCTAssertTrue(Bridge(projectRoot: root).hasProjectSettings)
        let store = DesktopCredentials(root: root)
        let imported = try store.validated([:], importing: true)
        XCTAssertEqual(imported, ["STUID":"123","UISPSW":"a $ b","DEEPSEEK_API_KEY":"test"])
        XCTAssertEqual(try store.validated(imported), imported)
        XCTAssertThrowsError(try store.validated(["STUID":"123"]))
        XCTAssertThrowsError(try store.validated(["STUID":"123","UISPSW":"p","UIS_OTP_SECRET":"!"]))
        XCTAssertEqual(try Data(contentsOf: env), original)
        try fm.setAttributes([.posixPermissions: 0o644], ofItemAtPath: env.path)
        XCTAssertThrowsError(try store.validated([:], importing: true))
        try fm.removeItem(at: config)
        XCTAssertTrue(Bridge.configured(root).personal)
    }

    func testPersonalOTPImportOnlyForCurrentStudent() throws {
        let fm = FileManager.default
        let root = fm.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? fm.removeItem(at: root) }
        let runtime = root.appending(path: "work/local-runtime")
        let project = runtime.appending(path: "fixture")
        let engine = root.appending(path: "bundle")
        let source = engine.appending(path: "source")
        for dir in [project.appending(path: ".local-history-refresh"), source.appending(path: "scripts"),
                    engine.appending(path: "python/bin")] {
            try fm.createDirectory(at: dir, withIntermediateDirectories: true)
        }
        let repo = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        try fm.createSymbolicLink(at: engine.appending(path: "python/bin/python3"), withDestinationURL: URL(fileURLWithPath: "/usr/bin/python3"))
        try fm.createSymbolicLink(at: source.appending(path: "src"), withDestinationURL: repo.appending(path: "src"))
        try fm.copyItem(at: repo.appending(path: "scripts/mac_credentials.py"), to: source.appending(path: "scripts/mac_credentials.py"))
        try Data("fixture".utf8).write(to: source.appending(path: "revision"))
        let pointer = runtime.appending(path: "active-source.json")
        try JSONEncoder().encode(["path": project.path]).write(to: pointer)
        let settings = project.appending(path: ".local-history-refresh/settings.json")
        let env = project.appending(path: "fixture.env")
        try JSONEncoder().encode(["env_files": [env.path]]).write(to: settings)
        let fixture = "StuId=00123\nUISPsw=fake\nDEEPSEEK_API_KEY=test\nUIS_OTP_SECRET=jbsw-y3dp-ehpk-3pxp\n"
        try Data(fixture.utf8).write(to: env)
        for file in [settings, env] { try fm.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path) }
        let store = DesktopCredentials(root: root, engine: engine)
        XCTAssertEqual(try store.projectCampus(at: root),
                       ["STUID": "00123", "UISPSW": "fake", "UIS_OTP_SECRET": "JBSWY3DPEHPK3PXP"])
        func lookup(_ student: String, reveal: Bool) throws -> DesktopCredentials.Values {
            try store.projectOTP(at: root, student: student, reveal: reveal)
        }
        XCTAssertEqual(try lookup("00123", reveal: false), ["status": "available"])
        XCTAssertEqual(try lookup("123", reveal: true), [:])
        XCTAssertEqual(try lookup("00123", reveal: true), ["UIS_OTP_SECRET": "JBSWY3DPEHPK3PXP"])
        try Data((fixture + "STUID=456\n").utf8).write(to: env)
        XCTAssertEqual(try lookup("00123", reveal: true), [:])
        try fm.setAttributes([.posixPermissions: 0o644], ofItemAtPath: env.path)
        XCTAssertThrowsError(try lookup("00123", reveal: false))
        try JSONEncoder().encode(["path": root.path]).write(to: pointer)
        XCTAssertThrowsError(try lookup("00123", reveal: true))
    }

    func testTemporaryKeychainRecord() throws {
        guard ProcessInfo.processInfo.environment["ICOURSE_TEST_KEYCHAIN"] == "1" else {
            throw XCTSkip("Opt in for a temporary macOS Keychain write")
        }
        let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        let store = DesktopCredentials(root: root)
        XCTAssertTrue(try store.read().isEmpty)
        try store.write(["STUID":"123", "UISPSW":"test"])
        defer { try? store.write([:]) }
        XCTAssertEqual(try store.read()["STUID"], "123")
        let custom = AIService(name: "Mock", key: "mock-test", model: "m")
        let profile = AISettings(services: [custom], primary: custom.id)
        try store.write([AISettings.storage: try XCTUnwrap(profile.encoded())])
        for command in ["start", "resume", "scan", "notes-list", "remote"] {
            var env = DesktopCredentials.Values()
            try DesktopCredentials.apply(to: &env, command: command, root: root)
            XCTAssertEqual(env[AISettings.routes] != nil, ["start", "resume"].contains(command))
            XCTAssertNil(env[AISettings.storage])
        }
        try store.write(["DEEPSEEK_API_KEY":"test"])
        XCTAssertEqual(try store.read(), ["DEEPSEEK_API_KEY":"test"])
        try store.write([:])
        XCTAssertTrue(try store.read().isEmpty)
    }
}

extension SettingsTests {
    func testProfileDraftOnlyPersistsOnSave() {
        let account = LocalAccount(id: UUID())
        let defaults = account.defaults
        defer {
            defaults.removeObject(forKey: "displayUsername")
            defaults.removeObject(forKey: "displayAvatar")
        }
        let original = DisplayProfile(defaults: defaults)
        var draft = original
        draft.username = "Alice"
        draft.avatar = Data([1, 2, 3])
        XCTAssertNotEqual(original, draft)
        XCTAssertEqual(DisplayProfile(defaults: defaults), original)
        draft.save(to: defaults)
        XCTAssertEqual(DisplayProfile(defaults: defaults), draft)
        XCTAssertEqual(account.name, "Alice")
        original.save(to: defaults)
        XCTAssertEqual(account.name, account.fallbackName)
    }

    func testCloudPauseRequiresExplicitEditAndCanBeRestored() throws {
        var cloud = CloudSubscription()
        XCTAssertFalse(cloud.changed) // No cache is not consent to overwrite the remote list.
        cloud.pause()
        XCTAssertTrue(cloud.changed)
        cloud.restore()
        XCTAssertFalse(cloud.changed)
        cloud.accept("12,34")
        cloud.ids = "12，34,12"
        try cloud.prepare()
        XCTAssertFalse(cloud.changed)
        cloud.ids = "，，"
        XCTAssertThrowsError(try cloud.prepare())
        cloud.pause()
        try cloud.prepare()
        XCTAssertTrue(cloud.changed)
        XCTAssertEqual(cloud.saved, "12,34")
        cloud.accept("")
        XCTAssertFalse(cloud.changed)
        cloud.ids = "56"
        XCTAssertTrue(cloud.changed)
        cloud.restore()
        XCTAssertEqual(cloud.ids, "")
    }

    func testCloudPauseSendsEmptyInputAndReportsFailure() throws {
        let root = URL.temporaryDirectory.appending(path: UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }
        let executable = root.appending(path: "gh")
        let script = """
        #!/bin/sh
        [ "$*" = "secret set COURSE_IDS --repo demo/fork" ] || exit 1
        [ -z "$(/bin/cat)" ] || exit 1
        """
        try script.write(to: executable, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: executable.path)
        try CloudSubscription.update("", repo: "demo/fork", path: root.path)
        XCTAssertThrowsError(try CloudSubscription.update("12", repo: "demo/fork", path: root.path))
    }

    func testCourseIDs() throws {
        XCTAssertEqual(try PersonalWorkspace.normalize(""), "")
        XCTAssertEqual(try PersonalWorkspace.normalize("12， 34、12\n56"), "12,34,56")
        XCTAssertThrowsError(try PersonalWorkspace.normalize("12,abc"))
        XCTAssertThrowsError(try PersonalWorkspace.normalize("１２"))
    }

    func testPersonalKeySurvivesReset() throws {
        guard ProcessInfo.processInfo.environment["ICOURSE_TEST_KEYCHAIN"] == "1" else {
            throw XCTSkip("Requires temporary Keychain access")
        }
        let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        let database = DesktopCredentials(root: root, database: true)
        let login = DesktopCredentials(root: root)
        defer {
            try? database.write([:])
            try? login.write([:])
            try? FileManager.default.removeItem(at: root)
        }
        let key = try PersonalWorkspace.prepare(at: root)
        try login.write(["STUID":"fixture"])
        try login.write([:])
        XCTAssertTrue(try PersonalWorkspace.prepare(at: root) == key)
        try database.write([:])
        XCTAssertThrowsError(try PersonalWorkspace.prepare(at: root))
    }
}

extension SettingsTests {
    func testSemesterBoundaries() {
        let date = ISO8601DateFormatter()
        XCTAssertEqual(CampusCourse.termLabel(0, now: date.date(from: "2027-01-20T12:00:00Z")!), "2026 秋")
        XCTAssertEqual(CampusCourse.termLabel(1, now: date.date(from: "2027-02-10T12:00:00Z")!), "2026 秋")
    }

    @MainActor func testInstallProgressArrivesBeforeCompletion() async throws {
        let fm = FileManager.default
        let root = fm.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? fm.removeItem(at: root) }
        for dir in ["source/scripts", "python/bin"] {
            try fm.createDirectory(at: root.appending(path: dir), withIntermediateDirectories: true)
        }
        try Data("test".utf8).write(to: root.appending(path: "source/revision"))
        let helper = root.appending(path: "python/bin/python3")
        let text = """
        #!/bin/sh
        echo '{"status":"downloading","done":500,"total":1000}'
        i=0
        while [ ! -e progress-observed ] && [ "$i" -lt 100 ]; do
            sleep 0.1
            i=$((i+1))
        done
        echo '{"status":"network","done":0,"total":1000}'
        """
        try Data(text.utf8).write(to: helper)
        try fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: helper.path)
        let installer = ModelInstaller()
        installer.inspect(Bridge(projectRoot: root))
        for _ in 0..<240 where !installer.downloading && installer.running { try await Task.sleep(for: .milliseconds(25)) }
        XCTAssertTrue(installer.running)
        XCTAssertEqual(installer.progress, 0.5)
        try Data().write(to: root.appending(path: "progress-observed"))
        for _ in 0..<60 where installer.running { try await Task.sleep(for: .milliseconds(50)) }
        XCTAssertFalse(installer.ready)
        XCTAssertFalse(installer.running)
        XCTAssertTrue(installer.status.contains("继续下载"))
    }
}

extension SettingsTests {
    func testForkURLs() {
        for input in ["stu/notes", "https://github.com/stu/notes/", "git@github.com:stu/notes.git"] {
            XCTAssertEqual(RepositoryPicker.slug(input), "stu/notes")
        }
        for input in ["../notes", "https://github.com.evil/stu/notes", "a/b?x", "a/b/c", "a/b\nextra"] {
            XCTAssertNil(RepositoryPicker.slug(input))
        }
    }

    func testOfficialRelease() throws {
        let file = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: file) }
        let asset = MacRelease.Asset(name: "iCourseNotes-macOS-1.10.0-arm64.zip",
            digest: "sha256:ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", size: 3)
        let version = MacRelease(tag_name: "macos-app-v1.10.0", body: nil, assets: [asset], prerelease: false, draft: false)
        XCTAssertTrue(version.newer(than: "1.9.0"))
        XCTAssertFalse(version.newer(than: "1.10.0"))
        try Data("abc".utf8).write(to: file)
        try version.verify(file)
        try Data("abd".utf8).write(to: file)
        XCTAssertThrowsError(try version.verify(file))
    }
}

extension SettingsTests {
    func testProfileRoutingAndKeyIsolation() throws {
        let a = AIService(name: "A", key: "exampleA", model: "default")
        let b = AIService(kind: "anthropic", name: "B", base: "https://api.anthropic.com", key: "exampleB", model: "image")
        var settings = AISettings(services: [a,b], primary: a.id)
        settings.assignments["vision"] = b.id
        settings.models["review"] = "review-model"
        let saved = [AISettings.storage: try XCTUnwrap(settings.encoded())]
        XCTAssertEqual(try AISettings.read(saved), settings)
        XCTAssertTrue(DesktopCredentials.fields(saved, for: "scan").isEmpty)
        let routes = try JSONDecoder().decode([String: AIService].self, from: Data(try XCTUnwrap(settings.resolved(nil)).utf8))
        XCTAssertEqual(routes["vision"]?.key, b.key)
        XCTAssertEqual(routes["summary"]?.key, a.key)
        XCTAssertEqual(routes["review"]?.model, "review-model")
        settings.remove(b)
        XCTAssertTrue(settings.assignments.isEmpty)
        settings.assignments["vision"] = AISettings.official
        XCTAssertThrowsError(try settings.resolved(nil))
        XCTAssertNil(try AISettings().resolved("legacy"))
    }

    func testHandoutRouteIsSeparateFromRecognition() throws {
        let service = AIService(name: "Lectures", key: "fixture-secret", model: "default")
        var settings = AISettings(services: [service], primary: service.id)
        settings.models["handout"] = "test/vision"
        let selected = try settings.service(for: .handout, key: nil)
        XCTAssertEqual(selected.model, "test/vision")
        let raw = try XCTUnwrap(settings.resolved(nil))
        XCTAssertFalse(raw.contains("handout"))
        XCTAssertFalse(raw.contains("test/vision"))
        let plan = HandoutRequest(course: "42", model: selected.model, instructions: "", pages: [], api: selected.handout)
        XCTAssertFalse(String(decoding: try JSONEncoder().encode(plan), as: UTF8.self).contains(service.key))
    }

    func testAIBaseURLRules() {
        for invalid in ["http://remote.test/v1","https://key@host/v1","https://host/v1?key=value","https://host/v1/messages"] {
            XCTAssertFalse(AIService(base: invalid).validEndpoint)
        }
        XCTAssertTrue(AIService(base: "http://localhost:8080/v1").validEndpoint)
    }
}

import CryptoKit
extension SettingsTests {
    func testSignedManifestBindsAssetNameAndHash() throws {
        let key = Curve25519.Signing.PrivateKey()
        let asset = MacRelease.Asset(name: "iCourseNotes-macOS-1.6.0-arm64.zip", digest: "sha256:" + String(repeating:"a", count:64), size: 400)
        let release = MacRelease(tag_name: "macos-app-v1.6.0", body: nil, assets: [asset], prerelease: false, draft: false)
        let sums = Data((String(repeating:"a", count:64) + "  " + asset.name + "\n").utf8)
        let signature = try key.signature(for: sums)
        let pub = key.publicKey.rawRepresentation
        try release.validateSignature(signature, checksums: sums, publicKey: pub)
        XCTAssertThrowsError(try release.validateSignature(signature, checksums: sums + Data([1]), publicKey: pub))
        XCTAssertThrowsError(try release.validateSignature(signature, checksums: sums, publicKey: Curve25519.Signing.PrivateKey().publicKey.rawRepresentation))
        let wrong = Data("other.zip".utf8)
        let otherSignature = try key.signature(for: wrong)
        XCTAssertThrowsError(try release.validateSignature(otherSignature, checksums: wrong, publicKey: pub))
    }
}

final class SidebarAccountTests: XCTestCase {
    func testGitHubName() {
        XCTAssertEqual(GitHubProfile(id: 42, login: "demo", name: " 林秋 ").displayName, "林秋")
        XCTAssertEqual(GitHubProfile(id: 42, login: "demo", name: "  ").displayName, "demo")
        XCTAssertEqual(GitHubProfile(id: 42, login: "demo", name: nil).displayName, "demo")
    }
}

extension SettingsTests {
    @MainActor
    func testMixedSaveRestoresCredentialsWhenPromptWriteFails() async throws {
        let restored = expectation(description: "restore previous credentials")
        let saved = expectation(description: "write validated credentials")
        do {
            try await AccountSettings.saveWithPrompts(
                credentials: ["STUID": "new"], read: { ["STUID": "old"] },
                write: { record in
                    if record["STUID"] == "new" { saved.fulfill() }
                    if record["STUID"] == "old" { restored.fulfill() }
                }
            ) { () async throws -> Void in throw DesktopCredentials.Failure.invalid }
            XCTFail("expected prompt failure")
        } catch DesktopCredentials.Failure.invalid {}
        await fulfillment(of: [saved, restored], timeout: 1, enforceOrder: true)
    }

    @MainActor
    func testCredentialFailureDoesNotSavePrompts() async throws {
        do {
            try await AccountSettings.saveWithPrompts(
                credentials: ["STUID": "new"], read: { [:] },
                write: { _ in throw DesktopCredentials.Failure.keychain }
            ) { XCTFail("must not write prompts") }
            XCTFail("expected credential failure")
        } catch DesktopCredentials.Failure.keychain {}
    }
}

extension SettingsTests {
    func testNamedStylesKeepDraftsAndCourseInstructions() throws {
        let data = Data(#"{"config_path":"fixture","max_chars":2000,"default_profile":"原文","profiles":[],"active_profile":"default","course_instructions":{"12":{"course_title":"概率论","instructions":"保留条件"}}}"#.utf8)
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        var draft = SummaryPromptsDraft(from: try decoder.decode(SummaryPromptsSnapshot.self, from: data))
        XCTAssertNil(draft.selected)
        draft.setStyle(NoteStyle(id: "a", name: "复习", content: "提纲"))
        draft.setStyle(NoteStyle(id: "b", name: "推导", content: "逐步分析"))
        draft.activeProfile = "a"
        var style = try XCTUnwrap(draft.selected)
        XCTAssertEqual(style.content, "提纲")
        style.name = "速查"
        draft.setStyle(style)
        XCTAssertThrowsError(try draft.encodedPayload(maxChars: 2))
        let saved = try draft.encodedPayload(maxChars: 2000)
        let payload = try XCTUnwrap(JSONSerialization.jsonObject(with: saved) as? [String: Any])
        XCTAssertEqual(payload["active_profile"] as? String, "a")
        XCTAssertEqual((payload["profiles"] as? [[String: String]])?.map { $0["name"] }, ["速查", "推导"])
        draft.deleteSelected()
        XCTAssertEqual(draft.activeProfile, "default")
        XCTAssertEqual(draft.profiles.map { $0.id }, ["b"])
        XCTAssertEqual(draft.courseInstructions["12"]?.instructions, "保留条件")
    }

    func testStructuredSyncActionResponseDecoding() throws {
        let json = """
        {
          "ok": true,
          "partial_failure": true,
          "failed_items": ["titles"],
          "revision": "abc1234",
          "lectures": 12,
          "message": "部分同步失败（失败项：共享标题） · 笔记已是最新（12 堂）",
          "notes": {"ok": true, "status": "unchanged", "lectures": 12, "written": 0, "reused": 12, "message": "笔记已是最新（12 堂）"},
          "annotations": {"ok": true, "status": "current", "message": "批注已同步"},
          "titles": {"ok": false, "status": "failed", "error_type": "RuntimeError", "message": "标题同步未完成，本机标题已保留"}
        }
        """
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let resp = try decoder.decode(ActionResponse.self, from: Data(json.utf8))
        XCTAssertTrue(resp.ok)
        XCTAssertEqual(resp.partialFailure, true)
        XCTAssertEqual(resp.failedItems, ["titles"])
        XCTAssertEqual(resp.notes?.status, "unchanged")
        XCTAssertEqual(resp.notes?.written, 0)
        XCTAssertEqual(resp.notes?.reused, 12)
        XCTAssertEqual(resp.annotations?.ok, true)
        XCTAssertEqual(resp.titles?.ok, false)
        XCTAssertEqual(resp.titles?.status, "failed")
    }
}

extension SettingsTests {
    func testHandoutUsesLibraryAndRejectsStalePlans() throws {
        let agent = NamedModel(name: "日常", service: NamedModel.agent, model: "gemini-new-high")
        let api = NamedModel(name: "讲义", service: AISettings.official, model: "deepseek-flash", effort: "low")
        var settings = AISettings(library: .init(entries: [agent, api], primary: agent.id, tasks: [:]))
        let fallback = try settings.handoutService(key: nil).profile
        XCTAssertNil(fallback.api)
        XCTAssertEqual(fallback.model, agent.model)
        settings.library?.tasks["handout"] = api.id
        XCTAssertThrowsError(try settings.handoutService(key: nil))
        let assigned = try settings.handoutService(key: "fixture").profile
        XCTAssertEqual(assigned.name, api.name)
        XCTAssertEqual(assigned.api?.effort, "low")
        var plan = HandoutRequest(course: "42", model: api.model, instructions: "", pages: [], api: assigned.api)
        XCTAssertTrue(assigned.matches(plan))
        XCTAssertFalse(fallback.matches(plan))
        plan.api?.effort = "high"
        XCTAssertFalse(assigned.matches(plan))
        settings.library?.tasks["handout"] = "missing"
        XCTAssertThrowsError(try settings.handoutService(key: "fixture"))
    }

    func testHandoutPickerResolvesOnlyTheConfirmedService() throws {
        let ds = NamedModel(name: "文字", service: AISettings.official, model: "deepseek-flash")
        let vision = NamedModel(name: "图片", service: "codex", model: "test-model", effort: "high")
        let custom = AIService(id: "other", name: "备用", base: "https://example.org/v1", key: "fixture", model: "other")
        var settings = AISettings(library: .init(entries: [ds, vision], primary: ds.id, tasks: ["vision": vision.id]),
                                  services: [custom])
        settings.includeHandoutAlternatives(agy: "test-agy")
        let choices = settings.handoutChoices(key: "fixture")
        XCTAssertEqual(choices.map(\.name), ["文字", "图片", "Antigravity", "备用"])
        XCTAssertThrowsError(try settings.handoutChoices(key: nil)[0].result.get())
        let selected = try settings.resolveHandout(choices[1].result.get(), key: "fixture")
        XCTAssertEqual(selected.service.kind, "codex")
        XCTAssertEqual(selected.service.key, "")
        XCTAssertEqual(selected.service.effort, "high")
        XCTAssertEqual(try settings.handoutService(key: "fixture").profile, try choices[0].result.get())
        settings.services[0].base = "https://changed.example.org"
        settings.library?.entries[1].effort = "low"
        XCTAssertThrowsError(try settings.resolveHandout(choices[1].result.get(), key: "fixture"))
        XCTAssertThrowsError(try settings.resolveHandout(choices[3].result.get(), key: "fixture"))
    }

    func testSavedModelLibrarySurvivesHandoutSelection() throws {
        let models = [
            NamedModel(name: "DeepSeek", service: AISettings.official, model: "deepseek-flash"),
            NamedModel(name: "Helium", service: NamedModel.agent, model: "gemini-4-helium-medium"),
            NamedModel(name: "Sol", service: "codex", model: "gpt-6.2-sol"),
            NamedModel(name: "Opus", service: "claude", model: "opus"),
        ]
        let saved = AISettings(library: .init(entries: models, primary: models[1].id,
                                               tasks: ["handout": models[3].id]))
        let settings = try AISettings.read([AISettings.storage: XCTUnwrap(saved.encoded())])
        let choices = settings.handoutChoices(key: nil)
        XCTAssertEqual(choices.map(\.id), models.map(\.id))
        XCTAssertThrowsError(try choices[0].result.get())
        for (entry, item) in zip(models, settings.handoutChoices(key: "fixture")) {
            let resolved = try settings.resolveHandout(item.result.get(), key: "fixture")
            XCTAssertEqual(resolved.service.kind, entry.service)
            XCTAssertEqual(resolved.service.model, entry.model)
            XCTAssertEqual(resolved.profile.name, entry.name)
        }
        XCTAssertEqual(settings, saved)
        XCTAssertEqual(try settings.handoutService(key: nil).profile.id, models[3].id)
    }

    func testHandoutAssignmentWinsOverVisionAndDefaultWithImageInput() throws {
        let primary = NamedModel(name: "默认", service: AISettings.official, model: "deepseek-flash")
        let vision = NamedModel(name: "配图", service: NamedModel.agent, model: "test-agy")
        let polish = NamedModel(name: "润色", service: "codex", model: "test-model", effort: "high")
        var settings = AISettings(library: .init(entries: [primary, vision, polish], primary: primary.id,
                                                 tasks: ["vision": vision.id, "handout": polish.id]))
        let profile = try settings.handoutService(key: "fixture").profile
        XCTAssertEqual(profile.name, polish.name)
        XCTAssertEqual(profile.api?.effort, "high")
        var plan = HandoutRequest(course: "42", model: profile.model, instructions: "", pages: [], api: profile.api)
        for text in [false, true] {
            plan.textOnly = text
            XCTAssertTrue(profile.matches(plan))
        }
        let override = try XCTUnwrap(settings.handoutChoices(key: "fixture").first { $0.name == vision.name })
        XCTAssertEqual(try settings.resolveHandout(override.result.get(), key: "fixture").profile.name, vision.name)
        XCTAssertEqual(try settings.handoutService(key: "fixture").profile, profile)
        settings.library?.tasks["handout"] = nil
        XCTAssertEqual(try settings.handoutService(key: "fixture").profile.name, primary.name)
    }

    func testLegacyHandoutMigratesOnlyBeforeLibraryExists() throws {
        let suite = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        defaults.set("model-b", forKey: "agyHandoutVariant")
        var options = RecognitionOptions(defaults: defaults)
        options.variant = "model-a"
        var library = ModelLibrary.initial(AISettings(), provider: .gemini, options: options)
        XCTAssertEqual(library.choice(.handout)?.model, "model-b")
        library.tasks["handout"] = nil
        let saved = ModelLibrary.initial(AISettings(library: library), provider: .gemini, options: options)
        XCTAssertEqual(saved.choice(.handout)?.model, "model-a")
    }

    func testPolishingTermUsesCampusCalendar() throws {
        let parser = ISO8601DateFormatter()
        let winter = try XCTUnwrap(parser.date(from: "2027-01-03T04:00:00Z"))
        let spring = try XCTUnwrap(parser.date(from: "2027-02-10T04:00:00Z"))
        XCTAssertEqual(CampusCourse.currentTermLabel(now: winter), "2026–2027 秋季学期")
        XCTAssertEqual(CampusCourse.currentTermLabel(now: spring), "2026–2027 春季学期")
    }
}

extension SettingsTests {
    func testDeepSeekEffortFollowsProfileAcrossTasks() throws {
        let standard = NamedModel(name: "常规", service: AISettings.official, model: "deepseek-flash")
        let fast = NamedModel(name: "快速", service: standard.service, model: standard.model, effort: "off")
        let deep = NamedModel(name: "深入", service: standard.service, model: standard.model, effort: "max")
        let library = ModelLibrary(entries: [standard, fast, deep], primary: standard.id,
                                   tasks: ["revision": fast.id, "review": deep.id, "handout": deep.id])
        let settings = AISettings(library: library)
        let raw = try XCTUnwrap(settings.resolved("fixture"))
        let routes = try JSONDecoder().decode([String: AIService].self, from: Data(raw.utf8))
        XCTAssertNil(routes["summary"]?.effort)
        XCTAssertEqual(routes["revision"]?.effort, "off")
        XCTAssertEqual(routes["review"]?.effort, "max")
        XCTAssertEqual(try settings.service(for: .handout, key: "fixture").handout.effort, "max")
    }

    func testNamedModelsFollowStableIDsAndSeparateAgentKeys() throws {
        let agent = NamedModel(name: "日常", service: NamedModel.agent, model: "gemini-new-high")
        let ds = NamedModel(name: "复核", service: AISettings.official, model: "deepseek-new")
        var library = ModelLibrary(entries: [agent, ds], primary: agent.id, tasks: ["review": ds.id])
        library.entries[1].name = "精校"
        XCTAssertEqual(library.choice(.review)?.name, "精校")
        let settings = AISettings(library: library)
        let copy = try AISettings.read([AISettings.storage: try XCTUnwrap(settings.encoded())])
        XCTAssertEqual(copy, settings)
        XCTAssertThrowsError(try copy.resolved(nil))
        let raw = try XCTUnwrap(copy.resolved("fixture"))
        let routes = try JSONDecoder().decode([String: AIService].self, from: Data(raw.utf8))
        XCTAssertEqual(routes.count, 5)
        XCTAssertEqual(routes["summary"]?.model, "gemini-new-high")
        XCTAssertEqual(routes["summary"]?.key, "")
        XCTAssertEqual(routes["review"]?.model, "deepseek-new")
        XCTAssertEqual(routes["review"]?.key, "fixture")
        XCTAssertEqual(copy.library?.choice(.handout), agent)
        library.remove(ds.id)
        XCTAssertEqual(library.choice(.review), agent)
        library.remove(agent.id)
        XCTAssertEqual(library.entries, [agent])
    }
}

extension SettingsTests {
    func testCLIProfilesDoNotReceiveAPIKeys() throws {
        let claude = NamedModel(name: "讲义", service: "claude", model: "claude-fable-5-2[1m]", effort: "max")
        let codex = NamedModel(name: "校对", service: "codex", model: "gpt-new", effort: "high")
        let library = ModelLibrary(entries: [claude, codex], primary: claude.id, tasks: ["review": codex.id])
        let ai = AISettings(library: library)
        XCTAssertEqual(ai.defaultModel(AISettings.official, .summary), "deepseek-flash")
        let raw = try XCTUnwrap(ai.resolved("never-forward"))
        XCTAssertFalse(raw.contains("never-forward"))
        let routes = try JSONDecoder().decode([String: AIService].self, from: Data(raw.utf8))
        XCTAssertEqual(routes["review"]?.effort, "high")
        XCTAssertEqual(routes["summary"]?.effort, "max")
        XCTAssertEqual(try ai.service(for: .handout, key: nil).handout.effort, "max")
        XCTAssertEqual(routes["review"]?.kind, "codex")
        XCTAssertEqual(routes["summary"]?.model, claude.model)
        XCTAssertEqual(try ai.service(for: .handout, key: nil).kind, "claude")
        XCTAssertFalse(NamedModel.validCLIModel("--invalid"))
    }
}

extension SettingsTests {
    func testBatchRequiresDistinctLecturesOfOneCourseAndAutomaticSearch() throws {
        func note(_ course: String, _ id: String) -> NoteRow {
            NoteRow(subId: id, courseId: course, courseTitle: "课", date: "", title: "",
                    source: .data, status: nil, figures: nil, emailed: false)
        }
        var plan = HandoutRequest(course: "A", model: "test", instructions: "", pages: [])
        let rows = [note("A", "1"), note("A", "2")]
        XCTAssertThrowsError(try plan.validateBatch(rows))
        plan.search = HandoutSearch(scope: "test", sources: [])
        XCTAssertNoThrow(try plan.validateBatch(rows))
        XCTAssertThrowsError(try plan.validateBatch(rows + [note("B", "3")]))
        XCTAssertThrowsError(try plan.validateBatch(rows + [rows[0]]))
        XCTAssertThrowsError(try plan.validateBatch([]))
    }
}

extension SettingsTests {
    func testSharedLoginKeepsAPIAndOTPScoped() throws {
        let project = ["STUID": "1", "UISPSW": "demo", DesktopCredentials.api: "project"]
        let personal = ["STUID": "2", "UISPSW": "other", "UIS_OTP_SECRET": "stale", DesktopCredentials.api: "private"]
        let shared = DesktopCredentials.combined(local: personal, peer: project, personal: true)
        XCTAssertEqual(shared, ["STUID": "1", "UISPSW": "demo", DesktopCredentials.api: "private"])
        XCTAssertEqual(DesktopCredentials.combined(local: project, peer: personal, personal: false), project)
        XCTAssertNil(DesktopCredentials.combined(local: [:], peer: personal, personal: false)[DesktopCredentials.api])
    }

    func testSharedLoginSavesBothDirections() throws {
        guard ProcessInfo.processInfo.environment["ICOURSE_TEST_KEYCHAIN"] == "1" else { throw XCTSkip("Temporary Keychain test") }
        let base = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        let personalRoot = base.appending(path: "personal")
        let project = DesktopCredentials(root: base, campusPeer: personalRoot)
        let personal = DesktopCredentials(root: personalRoot, campusPeer: base, personal: true)
        defer { try? project.write([:]); try? personal.write([:]) }
        try project.write(["STUID":"1", "UISPSW":"fixture", DesktopCredentials.api:"project"])
        XCTAssertEqual(try personal.read(), ["STUID":"1", "UISPSW":"fixture"])
        try personal.write(["STUID":"2", "UISPSW":"new", DesktopCredentials.api:"private"])
        XCTAssertEqual(try project.read(), ["STUID":"2", "UISPSW":"new", DesktopCredentials.api:"project"])
        try project.write([:])
        XCTAssertEqual(try personal.read(), [DesktopCredentials.api:"private"])
    }

    func testExportChoicesAndNoStaleImages() throws {
        let dir = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: dir) }
        let row = NoteRow(subId: "1", courseId: "2", courseTitle: "数学", date: "2026-09-11",
                          title: "例题", source: .data, status: nil, figures: nil, emailed: false)
        let id = String(repeating: "a", count: 64)
        let text = "正文\n\n<div class=\"handout-supplement\">\n\n补充内容\n\n</div>\n\n![图](#icourse-figure-\(id))\n结尾"
        let payload = try JSONSerialization.data(withJSONObject: [
            "summary": text, "figures": ["figures": [["id": id, "mime":"image/jpeg", "data":"/9j/2Q=="]]]
        ])
        let annotation = try JSONDecoder().decode(NoteAnnotation.self, from: Data(#"{"id":"1","lectureKey":"2","kind":"text","quote":"批注摘录"}"#.utf8))
        for images in [true, false] {
            for handouts in [true, false] {
                for annotations in [true, false] {
                    let config = ExportOptions(annotations: annotations, handouts: handouts, images: images)
                    let data = try config.payload(payload)
                    let result = try MarkdownExporter.exportSingle(row, payload: data, annotations: [annotation],
                                                                   includeAnnotations: annotations, into: dir)
                    let md = try String(contentsOf: XCTUnwrap(result.files.first), encoding: .utf8)
                    XCTAssertTrue(md.contains("正文") && md.contains("结尾"))
                    XCTAssertEqual(md.contains("补充内容"), handouts)
                    XCTAssertEqual(md.contains("批注摘录"), annotations)
                    XCTAssertEqual(md.contains("figures/"), images)
                    XCTAssertEqual(FileManager.default.fileExists(atPath: result.folder.appending(path: "figures").path), images)
                    XCTAssertFalse(md.contains("配图不可用"))
                }
            }
        }
    }
}

extension SettingsTests {
    @MainActor
    func testPDFHandoutSwitch() async throws {
        guard ProcessInfo.processInfo.environment["ICOURSE_TEST_WEBKIT"] == "1" else {
            throw XCTSkip("Requires a macOS window session")
        }
        _ = NSApplication.shared
        let repo = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let exporter = PDFExporter(readerDirectory: repo.appending(path: "frontend/reader"))
        let url = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString + ".pdf")
        defer { try? FileManager.default.removeItem(at: url) }
        let source = try JSONSerialization.data(withJSONObject: [
            "course_title": "Fixture", "date": "2026-10-12", "title": "Lecture",
            "summary": "OriginalText\n\n<div class=\"handout-supplement\">\n\nExtraText\n\n</div>\n\nLastLine"
        ])
        for enabled in [true, false] {
            let payload = try ExportOptions(handouts: enabled, images: false).payload(source)
            try await exporter.export(payload, to: url, transcript: false)
            let text = try XCTUnwrap(PDFDocument(url: url)?.string)
            XCTAssertTrue(text.contains("OriginalText") && text.contains("LastLine"))
            XCTAssertEqual(text.contains("ExtraText"), enabled)
        }
    }
}
