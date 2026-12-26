import XCTest
@testable import ICourseNotes

@MainActor
final class AppModelTests: XCTestCase {
    private func decodeJSON<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(T.self, from: Data(json.utf8))
    }

    func testPolishSurvivesNavigationAndStopsAfterCurrentLecture() async throws {
        let model = AppModel()
        model.bridge = Bridge(projectRoot: URL.temporaryDirectory)
        let rows = ["1", "2", "3"].map {
            NoteRow(subId: $0, courseId: "42", courseTitle: "示例", date: "2026-12-01",
                    title: $0, source: .data, status: nil, figures: nil, emailed: false)
        }
        let job = HandoutActivity(rows: rows, modelName: "测试")
        model.recognitionStore.polish = job
        var processed: [String] = []
        await job.run { row in
            processed.append(row.subId)
            XCTAssertFalse(model.canSwitchWorkspace)
            model.showReader()
            model.showWorkbench(.recognize)
            XCTAssertTrue(model.recognitionStore.polish === job)
            if row.subId == "1" {
                job.receive(Data("unrelated stderr\nICN_HAN".utf8), rowID: row.id)
                job.receive(Data("DOUT {\"stage\":\"matching\",\"total\":90,\"candidates\":64,\"characters\":12345}\n".utf8), rowID: row.id)
                XCTAssertTrue(job.detail.contains("12345"))
                throw BridgeError(message: "无匹配页")
            }
            job.receive(Data("ICN_HANDOUT {\"stage\":\"saving\"}\n".utf8), rowID: rows[0].id)
            XCTAssertEqual(job.stage, "准备讲义")
            XCTAssertTrue(job.detail.isEmpty)
            job.receive(Data("ICN_HANDOUT {\"stage\":\"reading\",\"selected\":4}\nICN_HANDOUT {\"stage\":\"generating\"}\n".utf8), rowID: row.id)
            XCTAssertEqual(job.selected, 4)
            XCTAssertEqual(job.stage, "正在生成补充")
            job.stopAfterLecture()
        }
        XCTAssertTrue(model.canSwitchWorkspace)
        XCTAssertEqual(processed, ["1", "2"])
        XCTAssertEqual(job.outcomes.first?.error, "无匹配页")
        XCTAssertEqual(job.successes, 1)
        XCTAssertNil(job.current)
        XCTAssertFalse(job.running)
    }

    func testReaderOrderReloadsPerWorkspace() throws {
        let domain = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: domain))
        defer { defaults.removePersistentDomain(forName: domain) }
        let store = NotesLibraryStore()
        let root = URL.temporaryDirectory.appending(path: domain)
        store.loadOrder(root: root, defaults: defaults)
        store.notes = try decodeJSON(NotesList.self, #"""
        {"ok": true, "lectures": [
            {"sub_id":"1","course_id":"a","course_title":"A","term_label":"秋","date":"2026-10-03"},
            {"sub_id":"2","course_id":"b","course_title":"B","term_label":"秋","date":"2026-10-02"}
        ]}
        """#)
        XCTAssertEqual(store.sequence.titles, ["A", "B"])
        store.saveOrder(["秋|B", "秋|A"], term: "秋", defaults: defaults)
        XCTAssertEqual(store.sequence.titles, ["B", "A"])
        store.loadOrder(root: URL.temporaryDirectory, defaults: defaults)
        XCTAssertEqual(store.sequence.titles, ["A", "B"])
        store.loadOrder(root: root, defaults: defaults)
        XCTAssertEqual(store.sequence.titles, ["B", "A"])
    }

    func testNoteCachesAndAnnotationLookup() throws {
        let model = AppModel()
        let notes = try decodeJSON(NotesList.self, #"""
        {
          "ok": true,
          "revision": "abc123",
          "synced_at": 1700000000,
          "lectures": [
            {"sub_id": "101", "course_id": "10", "course_title": "概率论", "date": "2026-12-01", "title": "第一讲", "term": "20261", "term_label": "2026秋", "source": "data"},
            {"sub_id": "201", "course_id": "20", "course_title": "代数", "date": "2026-05-10", "title": "第十讲", "term": "20252", "term_label": "2026春", "source": "data"}
          ],
          "local": [
            {"sub_id": "102", "course_id": "10", "course_title": "概率论", "date": "2026-12-05", "title": "第二讲", "control": "/tmp/c1", "status": "awaiting_content_review", "approved": false, "term": "20261", "term_label": "2026秋"}
          ]
        }
        """#)
        model.notes = notes
        XCTAssertEqual(model.noteRows.count, 3)
        XCTAssertEqual(model.termLabels, ["2026秋", "2026春"])
        XCTAssertEqual(model.courses, ["概率论", "代数"])
        XCTAssertEqual(model.noteSearchRevision, 1)

        XCTAssertEqual(model.findRowForAnnotation(lectureKey: "101", noteId: "")?.id, "d101")
        XCTAssertEqual(model.findRowForAnnotation(lectureKey: "102", noteId: "l102")?.id, "l102")
        XCTAssertEqual(model.findRowForAnnotation(lectureKey: "102", noteId: "unknown")?.id, "l102")
    }

    func testAnnotationMatchingAndSourceIsolation() throws {
        let store = NotesLibraryStore()
        store.notes = try decodeJSON(NotesList.self, #"""
        {
          "ok": true,
          "lectures": [
            {"sub_id": "42", "course_id": "10", "course_title": "外部", "date": "2026-12-03", "title": "外部42", "source": "external"},
            {"sub_id": "42", "course_id": "10", "course_title": "归档", "date": "2026-12-02", "title": "归档42", "source": "archive"},
            {"sub_id": "42", "course_id": "10", "course_title": "正式", "date": "2026-12-01", "title": "正式42", "source": "data"},
            {"sub_id": "77", "course_id": "10", "course_title": "外部", "date": "2026-12-04", "title": "外部77", "source": "external"},
            {"sub_id": "99", "course_id": "10", "course_title": "正式", "date": "2026-12-05", "title": "正式99", "source": "data"}
          ],
          "local": [
            {"sub_id": "42", "course_id": "10", "course_title": "本机", "date": "2026-12-01", "title": "本机42", "control": "/tmp/l42"},
            {"sub_id": "local:job", "course_id": "10", "course_title": "本机", "date": "2026-12-06", "title": "Win任务", "control": "/tmp/win"}
          ]
        }
        """#)
        let annotations = try decodeJSON([NoteAnnotation].self, #"""
        [
          {"id": "ext-long", "lecture_key": "42", "note_id": "external:42", "kind": "highlight", "quote": "q"},
          {"id": "ext-short", "lecture_key": "42", "note_id": "g42", "kind": "highlight", "quote": "q"},
          {"id": "arc-long", "lecture_key": "42", "note_id": "archive:42", "kind": "highlight", "quote": "q"},
          {"id": "data-long", "lecture_key": "42", "note_id": "data:42", "kind": "highlight", "quote": "q"},
          {"id": "local-long", "lecture_key": "42", "note_id": "mac-local:42", "kind": "highlight", "quote": "q"},
          {"id": "legacy-42", "lecture_key": "42", "kind": "highlight", "quote": "q"},
          {"id": "legacy-77", "lecture_key": "77", "note_id": "", "kind": "highlight", "quote": "q"},
          {"id": "ext-missing-99", "lecture_key": "99", "note_id": "external:99", "kind": "highlight", "quote": "q"},
          {"id": "win-local", "lecture_key": "local:job", "note_id": "local:job", "kind": "highlight", "quote": "q"}
        ]
        """#)

        store.replaceAnnotations(annotations)
        let ext42 = try XCTUnwrap(store.noteRows.first { $0.id == "g42" })
        let arc42 = try XCTUnwrap(store.noteRows.first { $0.id == "a42" })
        let data42 = try XCTUnwrap(store.noteRows.first { $0.id == "d42" })
        let local42 = try XCTUnwrap(store.noteRows.first { $0.id == "l42" })
        let ext77 = try XCTUnwrap(store.noteRows.first { $0.id == "g77" })
        let data99 = try XCTUnwrap(store.noteRows.first { $0.id == "d99" })
        let winJob = try XCTUnwrap(store.noteRows.first { $0.subId == "local:job" })

        XCTAssertEqual(store.findRowForAnnotation(lectureKey: "42", noteId: "external:42")?.id, "g42")
        XCTAssertEqual(store.findRowForAnnotation(lectureKey: "42", noteId: "g42")?.id, "g42")
        XCTAssertEqual(store.findRowForAnnotation(lectureKey: "42", noteId: "archive:42")?.id, "a42")
        XCTAssertEqual(store.findRowForAnnotation(lectureKey: "42", noteId: "data:42")?.id, "d42")
        XCTAssertEqual(store.findRowForAnnotation(lectureKey: "42", noteId: "mac-local:42")?.id, "l42")
        XCTAssertEqual(store.findRowForAnnotation(lectureKey: "42", noteId: "")?.id, "d42")
        XCTAssertEqual(store.findRowForAnnotation(lectureKey: "77", noteId: "")?.id, "g77")
        XCTAssertNil(store.findRowForAnnotation(lectureKey: "99", noteId: "external:99"))
        XCTAssertEqual(store.findRowForAnnotation(lectureKey: "local:job", noteId: "local:job")?.id, winJob.id)

        XCTAssertEqual(Set(store.annotations(for: ext42).map(\.id)), ["ext-long", "ext-short", "legacy-42"])
        XCTAssertEqual(Set(store.annotations(for: arc42).map(\.id)), ["arc-long", "legacy-42"])
        XCTAssertEqual(Set(store.annotations(for: data42).map(\.id)), ["data-long", "local-long", "legacy-42"])
        XCTAssertEqual(Set(store.annotations(for: local42).map(\.id)), ["data-long", "local-long", "legacy-42"])
        XCTAssertEqual(Set(store.annotations(for: ext77).map(\.id)), ["legacy-77"])
        XCTAssertTrue(store.annotations(for: data99).isEmpty)
        XCTAssertEqual(Set(store.annotations(for: winJob).map(\.id)), ["win-local"])

        let rows = [ext42, ext42, arc42, data42, local42, ext77, data99, winJob]
        let batch = store.annotationsByNote(for: rows)
        for row in rows {
            XCTAssertEqual((batch[row.id] ?? []).map(\.id), store.annotations(for: row).map(\.id), row.id)
        }
    }

    func testWorkbenchRoutesPreserveReadingAndRespectPersonalMode() throws {
        let model = AppModel()
        let root = FileManager.default.temporaryDirectory
        model.bridge = Bridge(projectRoot: root)
        model.notes = try decodeJSON(NotesList.self, #"""
        {"ok":true,"lectures":[{"sub_id":"101","course_id":"10","course_title":"概率论","date":"2026-12-01","title":"第一讲","source":"data"}]}
        """#)
        model.selectedNote = try XCTUnwrap(model.noteRows.first)
        XCTAssertEqual(model.section, .notes)
        model.showWorkbench(.recognize)
        XCTAssertTrue(model.isRecognizeActive)
        model.showWorkbench(.sync)
        XCTAssertEqual(model.section, .workbench)
        XCTAssertFalse(model.isRecognizeActive)
        model.showReader()
        XCTAssertEqual(model.section, .notes)
        model.showWorkbench()
        XCTAssertEqual(model.section, .workbench)
        XCTAssertEqual(model.workbenchTab, .sync)
        XCTAssertEqual(model.selectedNote?.subId, "101")
        model.showWorkbench(.settings)
        XCTAssertEqual(model.workbenchTab, .settings)
        XCTAssertFalse(model.isRecognizeActive)
        model.bridge = Bridge(projectRoot: root, personal: true)
        model.showReader()
        model.showWorkbench(.settings)
        XCTAssertEqual(model.section, .workbench)
        XCTAssertEqual(model.workbenchTab, .settings)
        XCTAssertFalse(model.isRecognizeActive)
        model.showWorkbench(.sync)
        XCTAssertEqual(model.workbenchTab, .recognize)
    }

    func testQueueSelectionAndPublicationBusyState() throws {
        let model = AppModel()
        let status = try decodeJSON(StatusResponse.self, #"""
        {
          "ok": true,
          "latest_control": "/tmp/q2",
          "queues": [
            {
              "control": "/tmp/q1", "name": "q1", "status": "paused",
              "coordinator_alive": false, "pause_requested": false, "app_managed": true,
              "lectures": []
            },
            {
              "control": "/tmp/q2", "name": "q2", "status": "running",
              "current_sub_id": "88", "coordinator_alive": true, "pause_requested": false, "app_managed": true,
              "lectures": [
                {"course_id": "10", "sub_id": "88", "control": "/tmp/l88", "status": "running"}
              ]
            }
          ]
        }
        """#)
        model.status = status
        XCTAssertEqual(model.currentQueue?.control, "/tmp/q2")
        XCTAssertEqual(model.activeLecture?.subId, "88")
        model.selectedQueue = "/tmp/q1"
        XCTAssertEqual(model.currentQueue?.control, "/tmp/q1")
        XCTAssertNil(model.activeLecture)

        let inv = try decodeJSON(InventoryResponse.self, #"""
        {
          "ok": true,
          "ready": [
            {"course_id": "10", "course_title": "概率论", "sub_id": "2", "date": "2026-12-02", "selectable": true},
            {"course_id": "10", "course_title": "概率论", "sub_id": "1", "date": "2026-12-01", "selectable": false}
          ]
        }
        """#)
        model.inventory = inv
        model.selection = ["2", "1"]
        XCTAssertEqual(model.recognitionSelection, ["2"])

        let pub = try decodeJSON(PublicationState.self, #"""
        {
          "ok": true,
          "local": [
            {"sub_id": "1", "course_id": "10", "course_title": "概率论", "control": "/tmp/l1", "publication_status": "publishing"}
          ]
        }
        """#)
        model.publication = pub
        XCTAssertTrue(model.publicationBusy)
    }

    func testDecoupledStoresOperateIndependently() throws {
        let model = AppModel()
        let notesStore = model.notesStore
        let syncStore = model.syncStore
        let recognitionStore = model.recognitionStore

        let note = try decodeJSON(NotesList.self, #"""
        {
          "ok": true,
          "revision": "r1",
          "synced_at": 1700000000,
          "lectures": [
            {"sub_id": "301", "course_id": "30", "course_title": "泛函分析", "date": "2026-12-10", "title": "第三讲", "term": "20261", "term_label": "2026秋", "source": "data"}
          ],
          "local": []
        }
        """#)
        notesStore.notes = note
        XCTAssertEqual(model.noteRows.map(\.subId), ["301"])
        XCTAssertFalse(syncStore.publicationBusy)
        XCTAssertNil(recognitionStore.currentQueue)
    }
}
