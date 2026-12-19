import XCTest
@testable import ICourseNotes

final class UpdateTests: XCTestCase {
    func testRecognitionDefaultsAndRoundTrip() throws {
        let name = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: name))
        defer { defaults.removePersistentDomain(forName: name) }
        var options = RecognitionOptions(defaults: defaults)
        XCTAssertFalse(options.lowMemory)
        options.lowMemory = true
        defaults.set("carbon", forKey: "recognitionGeminiModel")
        defaults.set("xhigh", forKey: "recognitionGeminiEffort")
        XCTAssertEqual(AgyModel.selection(defaults), "gemini-4-carbon-medium")
        options.variant = "gemini-helium-xhigh"
        options.save(defaults: defaults)
        XCTAssertEqual(RecognitionOptions(defaults: defaults), options)
    }

    func testOnlyNewerStableMacBuildsAreOffered() throws {
        let releases: [[String: Any]] = ["2.0.1", "2.0.10", "2.0.2", "3.0.0", "4.0.0", "5.0.0"].map { version in
            ["tag_name": (version == "5.0.0" ? "windows-app-v" : "macos-app-v") + version,
             "prerelease": version == "3.0.0", "draft": version == "4.0.0",
             "assets": [["name": "iCourseNotes-macOS-\(version)-arm64.zip", "size": 10]]]
        }
        let data = try JSONSerialization.data(withJSONObject: releases)
        XCTAssertEqual(try MacRelease.latest(in: data, after: "2.0.0")?.version, "2.0.10")
        XCTAssertNil(try MacRelease.latest(in: data, after: "2.0.10"))
    }

    @MainActor func testAutomaticChecksRequireOptIn() throws {
        let name = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: name))
        defer { defaults.removePersistentDomain(forName: name) }
        defaults.set(false, forKey: "disableUpdateCheck")
        XCTAssertFalse(AppUpdates.checksAtLaunch(defaults: defaults))
        defaults.set(true, forKey: AppUpdates.automaticKey)
        XCTAssertTrue(AppUpdates.checksAtLaunch(defaults: defaults))
    }

    @MainActor func testLocalSignedPackage() async throws {
        guard let path = ProcessInfo.processInfo.environment["ICOURSE_TEST_SIGNED_RELEASE"], !path.isEmpty else {
            throw XCTSkip("Set ICOURSE_TEST_SIGNED_RELEASE to a local signed macOS release directory")
        }
        let folder = URL(fileURLWithPath: path)
        let publicKey = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appending(path: "tools/update-public-key.txt")
        let key = try String(contentsOf: publicKey, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines)
        let sums = try Data(contentsOf: folder.appending(path: "SHA256SUMS.txt"))
        let sig = try Data(contentsOf: folder.appending(path: "SHA256SUMS.sig"))
        let entry = try XCTUnwrap(String(decoding: sums, as: UTF8.self).split(separator: "\n").first { $0.hasSuffix("-arm64.zip") })
        let parts = entry.split(separator: " ")
        XCTAssertEqual(parts.count, 2)
        let name = String(parts[1])
        XCTAssertEqual(name, (name as NSString).lastPathComponent)
        let version = String(name.dropFirst("iCourseNotes-macOS-".count).dropLast("-arm64.zip".count))
        let zip = folder.appending(path: name)
        let size = try XCTUnwrap(zip.resourceValues(forKeys: [.fileSizeKey]).fileSize)
        let feed = try JSONSerialization.data(withJSONObject: [[
            "tag_name": "macos-app-v" + version, "prerelease": false, "draft": false,
            "assets": [["name": name, "size": size, "digest": "sha256:" + String(parts[0])],
                       ["name": "SHA256SUMS.sig", "size": sig.count], ["name": "SHA256SUMS.txt", "size": sums.count]]
        ]])
        let release = try XCTUnwrap(MacRelease.latest(in: feed, after: "1.5.0"))
        XCTAssertNotNil(release.signature)
        XCTAssertNil(try MacRelease.latest(in: feed, after: version))
        try release.validateSignature(sig, checksums: sums, publicKey: XCTUnwrap(Data(base64Encoded: key)))
        let fm = FileManager.default
        let stage = fm.temporaryDirectory.appending(path: UUID().uuidString)
        try fm.createDirectory(at: stage, withIntermediateDirectories: false)
        defer { try? fm.removeItem(at: stage) }
        try AppUpdates.unpack(release, zip: zip, into: stage, expectedKey: key, team: nil)
        let current = stage.appending(path: "Installed.app")
        let backup = stage.appending(path: "Previous.app")
        let candidate = stage.appending(path: "iCourseNotes.app")
        try fm.createDirectory(at: current, withIntermediateDirectories: false)
        try Data("old".utf8).write(to: current.appending(path: "marker"))
        do {
            try await AppUpdates.replace(current: current, candidate: candidate, backup: backup) {
                throw CancellationError()
            }
            XCTFail("Launch failure must be reported")
        } catch is CancellationError {}
        XCTAssertEqual(try Data(contentsOf: current.appending(path: "marker")), Data("old".utf8))
        try await AppUpdates.replace(current: current, candidate: candidate, backup: backup) {
            XCTAssertTrue(fm.isExecutableFile(atPath: current.appending(path: "Contents/MacOS/ICourseNotes").path))
        }
        XCTAssertTrue(fm.fileExists(atPath: backup.appending(path: "marker").path))
    }
}
