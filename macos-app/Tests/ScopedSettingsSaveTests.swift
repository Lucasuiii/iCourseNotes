import XCTest
@testable import ICourseNotes

final class ScopedSettingsSaveTests: XCTestCase {
    func testPersonalCoursesClearedOnlyWhenCommittedStudentChanges() {
        XCTAssertFalse(AccountSettings.shouldClearPersonalCourses(personal: true, previousStudent: nil, committedStudent: "240001"))
        XCTAssertFalse(AccountSettings.shouldClearPersonalCourses(personal: true, previousStudent: "", committedStudent: "240001"))
        XCTAssertFalse(AccountSettings.shouldClearPersonalCourses(personal: true, previousStudent: "240001", committedStudent: "240001"))
        XCTAssertFalse(AccountSettings.shouldClearPersonalCourses(personal: false, previousStudent: "240001", committedStudent: "240002"))
        XCTAssertTrue(AccountSettings.shouldClearPersonalCourses(personal: true, previousStudent: "240001", committedStudent: "240002"))
        XCTAssertTrue(AccountSettings.shouldClearPersonalCourses(personal: true, previousStudent: "240001", committedStudent: nil))
    }

    func testMergeCommittedUpdatesUnchangedDraftAndPreservesNewEdits() {
        // API key: unchanged draft adopts normalized committed value.
        var liveKey: String? = "sk-old "
        XCTAssertTrue(AccountSettings.mergeCommitted(submitted: "sk-old ", committed: "sk-old", live: &liveKey))
        XCTAssertEqual(liveKey, "sk-old")

        // API key: draft edited during save is preserved.
        var editedKey: String? = "sk-new"
        XCTAssertFalse(AccountSettings.mergeCommitted(submitted: "sk-old", committed: "sk-old", live: &editedKey))
        XCTAssertEqual(editedKey, "sk-new")

        // Campus credentials: draft edited during save is preserved.
        let submittedCampus: DesktopCredentials.Values = ["STUID": "240001", "UISPSW": "pw1"]
        var liveCampus: DesktopCredentials.Values = ["STUID": "240001", "UISPSW": "pw2"]
        XCTAssertFalse(AccountSettings.mergeCommitted(submitted: submittedCampus, committed: submittedCampus, live: &liveCampus))
        XCTAssertEqual(liveCampus["UISPSW"], "pw2")

        // Prompts draft: edited draft is preserved when previous snapshot commits.
        let submittedPrompt: String? = "简洁要点"
        let committedPrompt: String? = "简洁要点（服务端规范化）"
        var livePrompt: String? = "简洁要点 + 补充公式"
        XCTAssertFalse(AccountSettings.mergeCommitted(submitted: submittedPrompt, committed: committedPrompt, live: &livePrompt))
        XCTAssertEqual(livePrompt, "简洁要点 + 补充公式")
    }

    func testCloudAcceptIfCurrentIsPreservesNewerEdits() {
        var cloud = CloudSubscription()
        cloud.accept("101,102")
        XCTAssertFalse(cloud.changed)

        // User submits "101,102,103", then edits draft to "101,102,103,104" before sync finishes.
        cloud.ids = "101,102,103,104"
        let applied = cloud.accept("101,102,103", ifCurrentIs: "101,102,103")
        XCTAssertFalse(applied)
        XCTAssertEqual(cloud.saved, "101,102,103")
        XCTAssertEqual(cloud.ids, "101,102,103,104")
        XCTAssertTrue(cloud.changed)

        // When draft still matches submitted value, accept resets dirty state.
        let synced = cloud.accept("101,102,103,104", ifCurrentIs: "101,102,103,104")
        XCTAssertTrue(synced)
        XCTAssertFalse(cloud.changed)
    }

    func testSerializedUpdateIsolatesConcurrentAISettingsAndKeyDraft() throws {
        var store: DesktopCredentials.Values = [
            "STUID": "240001",
            DesktopCredentials.api: "sk-saved"
        ]
        var writeCount = 0

        let group = DispatchGroup()
        let errorBox = ErrorBox()

        group.enter()
        DispatchQueue.global().async {
            defer { group.leave() }
            do {
                try DesktopCredentials.serializedUpdate(
                    read: { store },
                    write: { store = $0; writeCount += 1 },
                    transform: { current in
                        var next = current
                        next[AISettings.storage] = "{\"primary\":\"deepseek\"}"
                        return next
                    }
                )
            } catch {
                errorBox.set(error)
            }
        }

        group.enter()
        DispatchQueue.global().async {
            defer { group.leave() }
            do {
                try DesktopCredentials.serializedUpdate(
                    read: { store },
                    write: { store = $0; writeCount += 1 },
                    transform: { current in
                        var next = current
                        next[DesktopCredentials.api] = "sk-updated"
                        return next
                    }
                )
            } catch {
                errorBox.set(error)
            }
        }

        group.wait()
        XCTAssertNil(errorBox.value)
        XCTAssertEqual(writeCount, 2)
        XCTAssertEqual(store["STUID"], "240001")
        XCTAssertEqual(store[DesktopCredentials.api], "sk-updated")
        XCTAssertEqual(store[AISettings.storage], "{\"primary\":\"deepseek\"}")
    }
}

private final class ErrorBox: @unchecked Sendable {
    private let lock = NSLock()
    private var stored: Error?
    var value: Error? { lock.withLock { stored } }
    func set(_ error: Error) { lock.withLock { stored = error } }
}
