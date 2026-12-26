import Foundation
import Observation

struct NoteMeta: Sendable {
    var reviewVersion: String?
    var canReprocess = false
    var summarySha: String?
    var publishable = false
    var blockReason: String?
    var status: String?
    var approved = false
    var canUndoHandout = false
    var citations: [HandoutCitation] = []
    var isLocal = false
    var control: String?

    init() {}
    init(_ o: [String: Any]) {
        canUndoHandout = o["handout_undo"] as? Bool == true
        if let raw = o["handout_citations"], let bytes = try? JSONSerialization.data(withJSONObject: raw) {
            citations = (try? JSONDecoder().decode([HandoutCitation].self, from: bytes)) ?? []
        }
        canReprocess = o["can_reprocess"] as? Bool == true
        reviewVersion = o["review_version"] as? String
        summarySha = o["summary_sha256"] as? String
        publishable = o["publishable"] as? Bool ?? false
        blockReason = o["publish_block_reason"] as? String
        status = o["status"] as? String
        approved = o["approved"] as? Bool ?? false
        isLocal = o["source"] as? String == "local"
        control = o["control"] as? String
    }
}

struct NoteDocument: Sendable {
    let id = UUID()
    let payload: Data
    let meta: NoteMeta
}

/// Notes catalog, document cache, search index, annotations, and sync state.
@MainActor @Observable
final class NotesLibraryStore {
    var notes: NotesList? {
        didSet {
            rebuildNoteCaches()
            noteSearchTask?.cancel()
            noteSearchTask = nil
            noteSearchTaskKey = nil
            noteSearchRevision += 1
        }
    }
    private(set) var noteRows: [NoteRow] = []
    private(set) var sequence = CourseSequence()
    private var workspace = ""
    private var manual = CourseOrder("")

    func loadOrder(root: URL?, defaults: UserDefaults) {
        workspace = ReaderPosition.storageKey(root)
        manual = CourseOrder(defaults.string(forKey: CourseSequence.preference) ?? "")
        rebuildOrder()
    }

    func saveOrder(_ ids: [String], term: String, defaults: UserDefaults) {
        defaults.set(manual.save(ids, scope: workspace + "|" + term), forKey: CourseSequence.preference)
        rebuildOrder()
    }

    private func rebuildOrder() {
        sequence = CourseSequence(rows: noteRows, order: manual, workspace: workspace)
    }

    var termLabels: [String] { sequence.termLabels }
    private(set) var noteSearchRevision = 0
    var syncing = false
    var lastSyncReport: ActionResponse?
    var selectedNote: NoteRow?
    var noteCourse: String = "全部"
    private(set) var annotations: [NoteAnnotation] = []
    private(set) var annotationsVersion = 0

    @ObservationIgnored private var indexedCorpus: (root: URL, index: NoteSearchIndex, checked: Date)?
    @ObservationIgnored private var noteSearchTask: Task<NoteSearchIndex, Error>?
    @ObservationIgnored private var noteSearchTaskKey: (projectRoot: URL, revision: Int)?
    @ObservationIgnored private var noteDocumentCache: [NoteRow.ID: NoteDocument] = [:]
    @ObservationIgnored private var noteCacheOrder: [NoteRow.ID] = []
    @ObservationIgnored private var inFlightNoteLoads: [NoteRow.ID: (id: UUID, task: Task<NoteDocument, Error>)] = [:]

    func stopWorkspaceState() {
        noteSearchTask?.cancel()
        noteSearchTask = nil
        noteSearchTaskKey = nil
        noteSearchRevision += 1
        indexedCorpus = nil
    }

    func resetForWorkspaceChange() {
        stopWorkspaceState()
        clearNoteCache()
        notes = nil
        selectedNote = nil
    }

    private func rebuildNoteCaches() {
        var rows: [NoteRow] = []
        let localCount = notes?.local?.count ?? 0
        let lectureCount = notes?.lectures?.count ?? 0
        rows.reserveCapacity(localCount + lectureCount)
        for l in notes?.local ?? [] {
            rows.append(NoteRow(subId: l.subId, courseId: l.courseId, courseTitle: l.courseTitle, date: l.date ?? "",
                                title: l.title ?? "", source: .local(control: l.control), status: l.status, figures: nil, emailed: false,
                                approved: l.approved ?? false, term: l.term ?? "", termLabel: l.termLabel ?? "其他"))
        }
        for n in notes?.lectures ?? [] {
            let source: NoteRow.Source = n.source == "external" ? .external : n.source == "archive" ? .archive : .data
            rows.append(NoteRow(subId: n.subId, courseId: n.courseId, courseTitle: n.courseTitle, date: n.date ?? "",
                                title: n.title ?? "", source: source,
                                status: source == .data ? "published" : "imported", figures: n.figures, emailed: n.emailed ?? false,
                                term: n.term ?? "", termLabel: n.termLabel ?? "其他", archiveOrder: n.order, summaryVersion: n.summaryVersion))
        }
        rows.sort {
            if $0.courseId == $1.courseId, let a = $0.archiveOrder, let b = $1.archiveOrder { return a < b }
            return $0.date == $1.date ? $0.isLocal && !$1.isLocal : $0.date > $1.date
        }
        noteRows = rows
        rebuildOrder()
    }

    func clearNoteCache(_ id: NoteRow.ID? = nil) {
        if let id {
            inFlightNoteLoads.removeValue(forKey: id)?.task.cancel()
            noteDocumentCache.removeValue(forKey: id)
            noteCacheOrder.removeAll { $0 == id }
        } else {
            for load in inFlightNoteLoads.values { load.task.cancel() }
            inFlightNoteLoads.removeAll()
            noteDocumentCache.removeAll()
            noteCacheOrder.removeAll()
        }
    }

    func loadNotes(
        syncIfEmpty: Bool = true,
        bridge: Bridge?,
        personal: Bool,
        isCurrentProject: (URL) -> Bool,
        showToast: (String, Bool) -> Void
    ) async {
        guard let bridge else { return }
        async let annotationsLoad: Void = loadAnnotations(bridge: bridge, isCurrentProject: isCurrentProject)
        do {
            let previousSync = notes?.syncedAt
            let fresh = try await bridge.run(["notes-list"], as: NotesList.self, timeout: 60)
            _ = await annotationsLoad
            guard !Task.isCancelled, isCurrentProject(bridge.projectRoot) else { return }
            if notes != fresh {
                notes = fresh
            } else if indexedCorpus != nil || noteSearchTask != nil {
                // A replacement summary may leave all list metadata unchanged.
                noteSearchTask?.cancel()
                noteSearchTask = nil
                noteSearchTaskKey = nil
                noteSearchRevision += 1
            }
            if previousSync != fresh.syncedAt { clearNoteCache() }
            if !personal && syncIfEmpty && fresh.syncedAt == nil {
                await syncNotes(bridge: bridge, personal: personal, isCurrentProject: isCurrentProject, showToast: showToast)
            }
        } catch {
            _ = await annotationsLoad
            guard !Task.isCancelled, isCurrentProject(bridge.projectRoot) else { return }
            showToast(error.localizedDescription, true)
        }
    }

    func loadAnnotations(bridge: Bridge?, isCurrentProject: (URL) -> Bool) async {
        guard let bridge else { return }
        if let res = try? await bridge.run(["annotations-list"], as: AnnotationsListResponse.self, timeout: 25),
           res.ok, let list = res.annotations,
           isCurrentProject(bridge.projectRoot) {
            replaceAnnotations(list)
        }
    }

    func replaceAnnotations(_ list: [NoteAnnotation]) {
        guard annotations != list else { return }
        annotations = list
        annotationsVersion &+= 1
    }

    func upsertAnnotation(
        _ raw: [String: Any],
        bridge: Bridge?,
        isCurrentProject: (URL) -> Bool,
        showToast: (String, Bool) -> Void
    ) async {
        guard let bridge, let payload = try? JSONSerialization.data(withJSONObject: raw) else { return }
        do {
            let res = try await bridge.run(["annotations-upsert"], input: payload, as: AnnotationUpsertResponse.self, timeout: 25)
            guard res.ok, let saved = res.annotation else {
                showToast("保存批注失败：\(res.message ?? res.errorType ?? "批注校验未通过")", true)
                await loadAnnotations(bridge: bridge, isCurrentProject: isCurrentProject)
                annotationsVersion &+= 1
                return
            }
            if let idx = annotations.firstIndex(where: { $0.id == saved.id }) {
                annotations[idx] = saved
            } else {
                annotations.append(saved)
            }
        } catch {
            showToast("保存批注失败：\(error.localizedDescription)", true)
            await loadAnnotations(bridge: bridge, isCurrentProject: isCurrentProject)
            annotationsVersion &+= 1
        }
    }

    func deleteAnnotation(
        id: String,
        bridge: Bridge?,
        isCurrentProject: (URL) -> Bool,
        showToast: (String, Bool) -> Void
    ) async {
        guard let bridge else { return }
        annotations.removeAll { $0.id == id }
        do {
            let _ = try await bridge.run(["annotations-delete", "--id", id], as: ActionResponse.self, timeout: 25)
        } catch {
            showToast("删除批注失败：\(error.localizedDescription)", true)
            await loadAnnotations(bridge: bridge, isCurrentProject: isCurrentProject)
        }
    }

    // A lecture key alone cannot distinguish external and archived notes.
    private static func matches(_ row: NoteRow, lectureKey: String, target: String) -> Bool {
        if target.isEmpty { return row.subId == lectureKey }
        if row.id == target { return true }
        if row.isExternal || row.isArchive || target.hasPrefix("g") || target.hasPrefix("a") { return false }
        return row.subId == lectureKey
    }

    func annotations(for row: NoteRow) -> [NoteAnnotation] {
        annotations.filter {
            Self.matches(row, lectureKey: $0.lectureKey, target: NoteRow.readerID($0.noteId ?? ""))
        }
    }

    /// Match the single-note view even when multiple sources share a lecture number.
    func annotationsByNote(for rows: [NoteRow]) -> [String: [NoteAnnotation]] {
        let byID = Dictionary(rows.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        let byLecture = Dictionary(grouping: byID.values, by: \.subId)
        var grouped: [String: [NoteAnnotation]] = [:]
        for annotation in annotations {
            let key = annotation.lectureKey
            let target = NoteRow.readerID(annotation.noteId ?? "")
            var candidates = byLecture[key] ?? []
            if let exact = byID[target], exact.subId != key { candidates.append(exact) }
            for row in candidates where Self.matches(row, lectureKey: key, target: target) {
                grouped[row.id, default: []].append(annotation)
            }
        }
        return grouped
    }

    func findRowForAnnotation(lectureKey: String, noteId: String) -> NoteRow? {
        let target = NoteRow.readerID(noteId)
        if let exact = noteRows.first(where: { $0.id == target }) { return exact }
        let candidates = noteRows.filter { Self.matches($0, lectureKey: lectureKey, target: target) }
        return candidates.first { $0.source == .data } ?? candidates.first { $0.isLocal } ?? candidates.first
    }

    func syncNotes(
        includeAnnotations: Bool = false,
        shareTitles: Bool = false,
        updateSharedTitles: Bool = false,
        bridge: Bridge?,
        personal: Bool,
        isCurrentProject: (URL) -> Bool,
        showToast: (String, Bool) -> Void
    ) async {
        guard !personal else { return }
        guard let bridge, !syncing else { return }
        syncing = true
        defer { syncing = false }
        do {
            var args = ["notes-sync"]
            if includeAnnotations { args.append("--annotations") }
            if shareTitles || updateSharedTitles { args.append("--share-titles") }
            if updateSharedTitles { args.append("--update-shared-titles") }
            let r = try await bridge.run(args, as: ActionResponse.self, timeout: 400)
            lastSyncReport = r
            if r.ok {
                if r.notes?.ok != false {
                    clearNoteCache()
                    notes = try await bridge.run(["notes-list"], as: NotesList.self, timeout: 60)
                }
                if includeAnnotations && r.annotations?.ok != false {
                    await loadAnnotations(bridge: bridge, isCurrentProject: isCurrentProject)
                }
                let hasFailure = (r.partialFailure == true) || !(r.failedItems ?? []).isEmpty
                showToast(r.message ?? "笔记已同步", hasFailure)
            } else {
                showToast(r.message ?? "同步失败：\(r.errorType ?? "未知")", true)
            }
        } catch { showToast(error.localizedDescription, true) }
    }

    func fetchNote(_ row: NoteRow, bridge: Bridge?, isCurrentProject: (URL) -> Bool) async throws -> Data {
        try await fetchNoteDocument(row, bridge: bridge, isCurrentProject: isCurrentProject).payload
    }

    func fetchNoteDocument(_ row: NoteRow, bridge: Bridge?, isCurrentProject: (URL) -> Bool) async throws -> NoteDocument {
        try Task.checkCancellation()
        if let cached = noteDocumentCache[row.id] {
            return cached
        }
        guard let bridge else { throw BridgeError(message: "未找到项目目录") }
        let task: Task<NoteDocument, Error>
        if let running = inFlightNoteLoads[row.id] {
            task = running.task
        } else {
            let id = UUID()
            task = Task { [weak self] in
                defer {
                    if self?.inFlightNoteLoads[row.id]?.id == id { self?.inFlightNoteLoads.removeValue(forKey: row.id) }
                }
                let document = try await Self.readNoteDocument(row, bridge: bridge)
                try Task.checkCancellation()
                guard let self, self.inFlightNoteLoads[row.id]?.id == id else { throw CancellationError() }
                self.cacheNoteDocument(document, for: row.id)
                return document
            }
            inFlightNoteLoads[row.id] = (id, task)
        }
        do {
            let document = try await task.value
            try Task.checkCancellation()
            return document
        } catch is CancellationError {
            try Task.checkCancellation()
            guard isCurrentProject(bridge.projectRoot) else { throw CancellationError() }
            // A sync may invalidate the shared read while this reader is still waiting.
            return try await fetchNoteDocument(row, bridge: bridge, isCurrentProject: isCurrentProject)
        }
    }

    private nonisolated static func readNoteDocument(_ row: NoteRow, bridge: Bridge) async throws -> NoteDocument {
        var args = row.control.map { ["note", "--control", $0] } ?? ["note", "--sub-id", row.subId]
        if row.isExternal { args.append("--external") }
        let data = try await bridge.raw(args, timeout: 60)
        try Task.checkCancellation()
        guard let result = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw BridgeError(message: "笔记数据无效")
        }
        guard result["ok"] as? Bool == true else {
            throw BridgeError(message: result["message"] as? String ?? "读取失败：\(result["error_type"] as? String ?? "未知")")
        }
        guard let note = result["note"] as? [String: Any] else {
            throw BridgeError(message: "笔记数据无效")
        }
        return NoteDocument(payload: try JSONSerialization.data(withJSONObject: note), meta: NoteMeta(note))
    }

    private func cacheNoteDocument(_ document: NoteDocument, for id: NoteRow.ID) {
        noteDocumentCache[id] = document
        noteCacheOrder.removeAll { $0 == id }
        noteCacheOrder.append(id)
        if noteCacheOrder.count > 24, let evicted = noteCacheOrder.first {
            noteCacheOrder.removeFirst()
            noteDocumentCache.removeValue(forKey: evicted)
        }
    }

    func noteSearchIndex(bridge: Bridge?, isCurrentProject: (URL) -> Bool) async throws -> NoteSearchIndex {
        guard let bridge else { throw BridgeError(message: "未找到项目目录") }
        let root = bridge.projectRoot
        let revision = noteSearchRevision
        if let noteSearchTask,
           let key = noteSearchTaskKey,
           key.projectRoot == root,
           key.revision == revision,
           (indexedCorpus?.checked.timeIntervalSinceNow ?? 0) > -30 {
            let index = try await noteSearchTask.value
            guard isCurrentProject(root), self.noteSearchRevision == revision else {
                throw CancellationError()
            }
            return index
        }
        noteSearchTask?.cancel()
        let previous = indexedCorpus?.root == root ? indexedCorpus?.index : nil
        indexedCorpus = nil
        let task = Task.detached(priority: .userInitiated) {
            let corpus = try await bridge.run(["notes-search-corpus"], as: NoteSearchCorpus.self, timeout: 90)
            try Task.checkCancellation()
            guard corpus.ok else { throw BridgeError(message: "无法读取本机笔记") }
            return NoteSearchIndex(corpus, previous: previous)
        }
        noteSearchTask = task
        noteSearchTaskKey = (root, revision)
        do {
            let index = try await task.value
            guard isCurrentProject(root), self.noteSearchRevision == revision else {
                throw CancellationError()
            }
            if previous != nil {
                for id in index.reindexedIDs { clearNoteCache(id) }
            }
            indexedCorpus = (root, index, Date())
            return index
        } catch {
            if isCurrentProject(root) && self.noteSearchRevision == revision {
                noteSearchTask = nil
                noteSearchTaskKey = nil
            }
            throw error
        }
    }
}
