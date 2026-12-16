import AppKit
import Foundation
import Observation
import SwiftUI

enum AppSection: String, CaseIterable, Identifiable {
    case recognize, notes, sync
    var id: String { rawValue }
    var title: String {
        switch self {
        case .recognize: return "识别"
        case .notes: return "笔记"
        case .sync: return "同步"
        }
    }
    var icon: String {
        switch self {
        case .recognize: return "waveform"
        case .notes: return "book.pages"
        case .sync: return "arrow.triangle.2.circlepath"
        }
    }
}

struct Toast: Identifiable, Equatable {
    let id = UUID()
    let text: String
    let isError: Bool
}

@MainActor @Observable
final class AppModel {
    var section: AppSection = .notes {
        didSet {
            if section == .notes && oldValue != .notes && notes == nil { Task { await loadNotes() } }
            macmon.setPublishing(section == .recognize)
        }
    }
    var accent: AppAccent = AppAccent(rawValue: UserDefaults.standard.string(forKey: "appAccent") ?? "") ?? .clay {
        didSet { UserDefaults.standard.set(accent.rawValue, forKey: "appAccent") }
    }
    var bridge: Bridge?
    let macmon = Macmon()

    // progress
    var status: StatusResponse?
    var statusError: String?
    var selectedQueue: String?
    var busyAction: String?

    // scan
    var inventory: InventoryResponse?
    var scanning = false
    var scanStarted: Date?
    var selection: Set<String> = []
    var starting = false

    // notes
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
    private(set) var courses: [String] = []
    private(set) var termLabels: [String] = []
    private(set) var noteSearchRevision = 0
    @ObservationIgnored private var lastPollAt: Double = 0
    @ObservationIgnored private var indexedCorpus: (root: URL, index: NoteSearchIndex, checked: Date)?
    @ObservationIgnored private var noteSearchTask: Task<NoteSearchIndex, Error>?
    @ObservationIgnored private var noteSearchTaskKey: (projectRoot: URL, revision: Int)?
    @ObservationIgnored private var noteDocumentCache: [NoteRow.ID: NoteDocument] = [:]
    @ObservationIgnored private var noteCacheOrder: [NoteRow.ID] = []
    @ObservationIgnored private var inFlightNoteLoads: [NoteRow.ID: (id: UUID, task: Task<NoteDocument, Error>)] = [:]
    @ObservationIgnored private var externalImportAttempts: [String: Double] = [:]
    @ObservationIgnored private var observedGeminiSummaries: [String: String] = [:]
    private var importingExternalSummary = false
    var syncing = false
    var lastSyncReport: ActionResponse?
    var selectedNote: NoteRow?
    var remote: RemoteInfo?
    var remoteError: String?
    var publication: PublicationState?
    var publicationError: String?
    var reprocessing: String?
    var reviewRevision = 0
    var startingPush = false
    var publicationBusy: Bool {
        publication?.batch?.status == "running" || (publication?.local ?? []).contains {
            ["queued", "validating", "publishing", "mailing", "cleaning", "published"].contains($0.publicationStatus ?? "")
        }
    }
    var noteCourse: String = "全部"

    // ticked-off attention items (persisted; see Attention.swift)
    var acknowledged: Set<String> = Set(UserDefaults.standard.stringArray(forKey: "acknowledgedAttention") ?? []) {
        didSet { UserDefaults.standard.set(Array(acknowledged), forKey: "acknowledgedAttention") }
    }

    // cloud daily check
    var cloud: CloudStatus?
    var cloudError: String?
    var cloudChecking = false

    // read-only MCP access for agents
    var mcpStatus: MCPStatusInfo?
    var mcpBusy = false

    var toast: Toast?
    var exporting: (done: Int, total: Int, label: String)?
    var showBatchExport = false
    var showBatchMarkdownExport = false
    private(set) var annotations: [NoteAnnotation] = []
    private(set) var annotationsVersion = 0
    var exportIncludeAnnotations: Bool = (UserDefaults.standard.object(forKey: "exportIncludeAnnotations") as? Bool) ?? true {
        didSet { UserDefaults.standard.set(exportIncludeAnnotations, forKey: "exportIncludeAnnotations") }
    }
    @ObservationIgnored private var pdfExporter: PDFExporter?
    var exporter: PDFExporter {
        if let pdfExporter { return pdfExporter }
        let e = PDFExporter(); pdfExporter = e; return e
    }
    private var pollTask: Task<Void, Never>?
    @ObservationIgnored private var pollRefresh: (id: UUID, task: Task<Void, Never>)?
    private var cloudTask: Task<Void, Never>?

    let installer = ModelInstaller()
    var showSetup = false
    var personal: Bool { bridge?.personal == true }

    init() {
        if let root = Bridge.locateProject() {
            bridge = Bridge.configured(root)
        }
    }

    func stopWorkspace() {
        pollTask?.cancel()
        pollRefresh?.task.cancel()
        cloudTask?.cancel()
        noteSearchTask?.cancel()
        noteSearchTask = nil
        noteSearchTaskKey = nil
        noteSearchRevision += 1
        indexedCorpus = nil
        macmon.stop()
        bridge = nil
    }

    private func cleanAudio(_ bridge: Bridge) {
        guard bridge.personal, let days = UserDefaults.standard.object(forKey: "audioRetention") as? Int, days >= 0 else { return }
        Task.detached(priority: .utility) {
            let _: WorkspaceReport? = try? bridge.exchange("mac_health.py", in: bridge.projectRoot,
                request: ["personal": true, "model": ModelInstaller.location.path, "audioDays": days], timeout: 90)
        }
    }

    func startup() {
        guard let bridge else { return }
        if bridge.personal {
            Task {
                do {
                    _ = try await Task.detached { try PersonalWorkspace.prepare() }.value
                    guard self.bridge?.projectRoot == bridge.projectRoot else { return }
                    showSetup = !UserDefaults.standard.bool(forKey: "personalSetupComplete")
                    cleanAudio(bridge)
                    installer.inspect(bridge)
                    startPolling()
                    await loadNotes(syncIfEmpty: false)
                    await loadInventory()
                } catch {
                    show((error as? BridgeError)?.message ?? "无法打开个人工作区，请检查钥匙串与目录权限。", error: true)
                }
            }
            return
        }
        startPolling()
        startCloudPolling()
        // Launch arguments (e.g. `--args -section notes -noteSub 695615`) open a view directly.
        let d = UserDefaults.standard
        if let s = d.string(forKey: "section").flatMap(AppSection.init(rawValue:)) { section = s }
        Task {
            await loadNotes(); await loadInventory()
            if let sub = d.string(forKey: "noteSub") { selectedNote = noteRows.first { $0.subId == sub } }
            // Verification hook: export one note and the newest term (merged) without dialogs.
            if let dir = d.string(forKey: "exportTestDir") { await exportSelfTest(URL(fileURLWithPath: dir)) }
        }
    }

    func setProject(_ url: URL) {
        pollTask?.cancel()
        pollRefresh?.task.cancel()
        pollRefresh = nil
        noteSearchTask?.cancel()
        noteSearchTask = nil
        noteSearchTaskKey = nil
        noteSearchRevision += 1
        indexedCorpus = nil
        lastPollAt = 0
        UserDefaults.standard.set(url.path, forKey: "projectRoot")
        bridge = Bridge.locateProject().map(Bridge.configured)
        clearNoteCache()
        externalImportAttempts = [:]
        observedGeminiSummaries = [:]
        notes = nil
        selectedNote = nil
        mcpStatus = nil
        if bridge == nil { show("所选目录不是 iCourse 项目根目录", error: true) } else { startup() }
    }

    func show(_ text: String, error: Bool = false) {
        toast = Toast(text: text, isError: error)
        let id = toast?.id
        Task { try? await Task.sleep(for: .seconds(error ? 7 : 4)); if toast?.id == id { toast = nil } }
    }

    // MARK: progress

    var currentQueue: QueueInfo? {
        guard let qs = status?.queues else { return nil }
        if let sel = selectedQueue, let q = qs.first(where: { $0.control == sel }) { return q }
        if let latest = status?.latestControl, let q = qs.first(where: { $0.control == latest }) { return q }
        return qs.first
    }

    var activeLecture: LectureRun? {
        guard let q = currentQueue else { return nil }
        return q.lectures.first { $0.subId == q.currentSubId && ["running", "starting"].contains($0.status) }
            ?? q.lectures.first { ["running", "starting"].contains($0.status) }
    }

    /// Cloud runs change at most a few times a day: launch, every 15 minutes, and on reactivation.
    func startCloudPolling() {
        cloudTask?.cancel()
        cloudTask = Task { [weak self] in
            while !Task.isCancelled {
                await self?.refreshCloud()
                await self?.checkRemote()
                try? await Task.sleep(for: .seconds(15 * 60))
            }
        }
    }

    func refreshCloudIfStale(after seconds: Double = 300) {
        guard !personal else { return }
        let age = cloud.map { Date().timeIntervalSince1970 - $0.checkedAt } ?? .infinity
        if age > seconds { Task { await refreshCloud(); await checkRemote() } }
    }

    func refreshCloud() async {
        guard !personal else { return }
        guard let bridge, !cloudChecking else { return }
        cloudChecking = true
        defer { cloudChecking = false }
        do {
            cloud = try await bridge.run(["cloud"], as: CloudStatus.self, timeout: 75)
            cloudError = nil
        } catch { cloudError = error.localizedDescription }
    }

    func startPolling() {
        pollTask?.cancel()
        pollTask = Task { [weak self] in
            while !Task.isCancelled {
                await self?.refreshPolledStatus()
                let running = self?.currentQueue?.coordinatorAlive ?? false
                let busy = running || (self?.publicationBusy == true)
                let active = NSApp.isActive
                let delay: Double = busy ? (active ? 4 : 10) : (active ? 15 : 45)
                try? await Task.sleep(for: .seconds(delay))
            }
        }
    }

    func refreshPollIfStale(after seconds: Double = 5) {
        guard pollRefresh == nil, Date().timeIntervalSince1970 - lastPollAt > seconds else { return }
        Task { await refreshPolledStatus() }
    }

    private func refreshPolledStatus() async {
        if let pollRefresh {
            await pollRefresh.task.value
            return
        }
        // A foreground refresh can finish just before the regular timer fires.
        guard bridge != nil, Date().timeIntervalSince1970 - lastPollAt >= 2 else { return }
        let id = UUID()
        let task = Task { [weak self] in
            await self?.refreshStatus()
            guard !Task.isCancelled else { return }
            await self?.refreshPublication()
        }
        pollRefresh = (id, task)
        await task.value
        if pollRefresh?.id == id {
            lastPollAt = Date().timeIntervalSince1970
            pollRefresh = nil
        }
    }

    func refreshStatus() async {
        guard let bridge else { return }
        let queue = selectedQueue
        var args = ["status"]
        if let queue { args += ["--queue", queue] }
        if let sub = activeLecture?.subId ?? currentQueue?.currentSubId { args += ["--history-sub", sub] }
        do {
            let fresh = try await bridge.run(args, as: StatusResponse.self, timeout: 40)
            guard !Task.isCancelled, self.bridge?.projectRoot == bridge.projectRoot, selectedQueue == queue else { return }
            if personal, let previous = status {
                let done = Set((previous.queues ?? []).flatMap(\.lectures).filter { $0.status == "completed" }.map(\.control))
                if (fresh.queues ?? []).flatMap(\.lectures).contains(where: { $0.status == "completed" && !done.contains($0.control) }) {
                    cleanAudio(bridge)
                }
            }
            let previousRows = Dictionary((status?.queues ?? []).flatMap(\.lectures).map { ($0.control, $0) },
                                          uniquingKeysWith: { first, _ in first })
            let finished = (fresh.queues ?? []).flatMap(\.lectures).filter { item in
                guard ["awaiting_content_review", "completed", "delivered"].contains(item.status) else { return false }
                let old = previousRows[item.control]
                return old != nil && (old?.status != item.status || old?.summaryVersion != item.summaryVersion)
            }
            if fresh.hasMeaningfulChange(from: status) {
                status = fresh
            }
            if statusError != nil { statusError = nil }
            let alive = fresh.queues?.first(where: { $0.control == (selectedQueue ?? fresh.latestControl) })?.coordinatorAlive
                ?? fresh.queues?.first?.coordinatorAlive ?? false
            if alive {
                macmon.setPublishing(section == .recognize)
                macmon.start()
            } else {
                macmon.stop()
            }
            // A lecture that just finished recognition must appear in 笔记 for review.
            let ready = Set((fresh.queues ?? []).flatMap(\.lectures).filter { $0.status == "awaiting_content_review" || (personal && $0.status == "completed") }.map(\.subId))
            let listed = Set(noteRows.filter { personal || $0.isLocal }.map(\.subId))
            for row in finished { clearNoteCache("l" + row.subId) }
            if !finished.isEmpty || !ready.isSubset(of: listed) { await loadNotes() }
            let gemini = (fresh.queues ?? []).flatMap(\.lectures).filter {
                $0.agyModel != nil && $0.status == "completed" && $0.summaryVersion != nil &&
                observedGeminiSummaries[$0.control] != $0.summaryVersion
            }
            if !gemini.isEmpty {
                for lecture in gemini {
                    observedGeminiSummaries[lecture.control] = lecture.summaryVersion
                    clearNoteCache("g" + lecture.subId)
                }
                await loadNotes(syncIfEmpty: false)
                if let selectedNote, selectedNote.isExternal,
                   let updated = noteRows.first(where: { $0.id == selectedNote.id }) {
                    self.selectedNote = updated
                }
            }
            for item in fresh.externalSummariesReady ?? [] where externalImportAttempts[item.control] != item.readyAt {
                guard !importingExternalSummary, self.bridge?.projectRoot == bridge.projectRoot else { continue }
                externalImportAttempts[item.control] = item.readyAt
                await importReadySummary(control: item.control)
            }
        } catch {
            guard !Task.isCancelled, self.bridge?.projectRoot == bridge.projectRoot, selectedQueue == queue else { return }
            let message = error.localizedDescription
            if statusError != message { statusError = message }
        }
    }

    func pause(_ queue: QueueInfo, force: Bool = false, afterCurrent: Bool = false) async -> ActionResponse? {
        guard let bridge else { return nil }
        busyAction = "pause"
        defer { busyAction = nil }
        var args = ["pause", "--control", queue.control]
        if force { args.append("--force") }
        if afterCurrent { args.append("--after-current") }
        do {
            let r = try await bridge.run(args, as: ActionResponse.self)
            if r.ok { show(afterCurrent || r.afterCurrent == true ? "将在本堂完成后暂停队列" : "已请求暂停，检查点保存后停止") }
            else if r.needsConfirmation != true { show(r.message ?? r.errorType ?? "暂停失败", error: true) }
            await refreshStatus()
            return r
        } catch { show(error.localizedDescription, error: true); return nil }
    }

    func editQueue(_ queue: QueueInfo, id: String, action: String) async {
        guard let bridge, busyAction == nil else { return }
        busyAction = "edit-queue"
        defer { busyAction = nil }
        do {
            let result = try await bridge.run(["edit-queue", "--control", queue.control, "--sub-id", id, "--action", action], as: ActionResponse.self)
            if !result.ok { show(result.message ?? "无法调整队列", error: true) }
            await refreshStatus()
        } catch { show(error.localizedDescription, error: true) }
    }

    @discardableResult
    func resume(_ queue: QueueInfo, retryFailed: Bool, only: String? = nil, confirmReviewRetry: Bool = false) async -> ActionResponse? {
        guard let bridge else { return nil }
        busyAction = "resume"
        defer { busyAction = nil }
        var args = ["resume", "--control", queue.control]
        if let only { args += ["--only", only] }
        if retryFailed { args.append("--retry-failed") }
        if confirmReviewRetry { args.append("--confirm-review-retry") }
        do {
            let r = try await bridge.run(args, as: ActionResponse.self)
            if !r.ok && r.needsConfirmation == true { return r }
            r.ok ? show(retryFailed ? "已重新启动失败课次（复用已保存的块）" : "已从断点续跑") : show(r.message ?? r.errorType ?? "续跑失败", error: true)
            try? await Task.sleep(for: .seconds(1.5))
            await refreshStatus()
            return r
        } catch {
            show(error.localizedDescription, error: true)
            return nil
        }
    }

    // MARK: scan

    func loadInventory() async {
        guard let bridge else { return }
        if let r = try? await bridge.run(["inventory"], as: InventoryResponse.self), r.ok {
            inventory = r
            selection = personal || r.temporaryCourses == true ? [] : Set((r.ready ?? []).filter { $0.selectable == true }.map(\.subId))
        }
    }

    func scan(courseIDs: String? = nil) async {
        guard let bridge, !scanning else { return }
        scanning = true; scanStarted = Date()
        defer { scanning = false; scanStarted = nil }
        do {
            let r = try await bridge.run(["scan"] + (courseIDs.map { ["--course-ids", $0] } ?? []), as: InventoryResponse.self, timeout: 960)
            if r.ok {
                inventory = r
                selection = personal || r.temporaryCourses == true ? [] : Set((r.ready ?? []).filter { $0.selectable == true }.map(\.subId))
                let n = r.ready?.count ?? 0
                show(n > 0 ? "发现 \(n) 堂可识别的新回放" : "没有新的可识别回放")
            } else {
                show(r.message ?? "检查失败：\(r.errorType ?? "未知")", error: true)
            }
        } catch { show(error.localizedDescription, error: true) }
    }

    var recognitionSelection: [String] {
        (inventory?.ready ?? []).filter { selection.contains($0.subId) && $0.selectable == true }
            .map(\.subId).sorted()
    }

    func startRecognition(agyModel: String?) async {
        let selected = recognitionSelection
        guard let bridge, let control = inventory?.control, !selected.isEmpty, !starting else { return }
        if personal && !installer.ready {
            show("请先在设置的「本地识别」中下载或校验语音模型。", error: true)
            showSetup = true
            return
        }
        starting = true
        defer { starting = false }
        do {
            let timeout = max(900.0, TimeInterval(selected.count) * 480.0)
            var args = ["start", "--control", control, "--sub-ids", selected.joined(separator: ",")]
            if let agyModel { args += ["--agy-model", agyModel] } else { args.append("--deepseek") }
            let r = try await bridge.run(args, as: ActionResponse.self, timeout: timeout)
            if r.ok {
                show(agyModel == nil ? "已按 AI 服务设置启动识别" : "已启动 Gemini 流程")
                selectedQueue = nil
                await loadInventory()
                await refreshStatus()
                section = .recognize
            } else {
                show(r.message ?? r.errorType ?? "启动失败", error: true)
            }
        } catch { show(error.localizedDescription, error: true) }
    }

    // MARK: notes

    func openExternalSummary(subId: String) async {
        await loadNotes(syncIfEmpty: false)
        guard let row = noteRows.first(where: { $0.isExternal && $0.subId == subId }) else { return }
        selectedNote = row
        section = .notes
    }

    private func importReadySummary(control: String) async {
        guard let bridge, !importingExternalSummary else { return }
        importingExternalSummary = true
        defer { importingExternalSummary = false }
        do {
            let result = try await bridge.run(["import-external-summary", "--control", control, "--ready"],
                                              as: ExternalSummaryImport.self, timeout: 90)
            guard self.bridge?.projectRoot == bridge.projectRoot else { return }
            guard result.ok, let sid = result.subId else {
                show(result.message ?? "导入成稿失败：\(result.errorType ?? "未知")", error: true)
                return
            }
            guard result.changed == true else { return }
            clearNoteCache("g" + sid)
            await loadNotes(syncIfEmpty: false)
            let row = noteRows.first { $0.isExternal && $0.subId == sid }
            if selectedNote?.id == row?.id, let row { selectedNote = row }
            show("已导入外部成稿")
        } catch {
            show(error.localizedDescription, error: true)
        }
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
        var seen: [String] = []
        var seenSet: Set<String> = []
        for r in rows where seenSet.insert(r.courseTitle).inserted { seen.append(r.courseTitle) }
        courses = seen

        var terms: [String] = []
        var seenTerms: Set<String> = []
        for r in rows.sorted(by: { $0.term > $1.term }) where seenTerms.insert(r.termLabel).inserted {
            terms.append(r.termLabel)
        }
        termLabels = terms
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

    func loadNotes(syncIfEmpty: Bool = true) async {
        guard let bridge else { return }
        async let annotationsLoad: Void = loadAnnotations()
        do {
            let previousSync = notes?.syncedAt
            let fresh = try await bridge.run(["notes-list"], as: NotesList.self, timeout: 60)
            _ = await annotationsLoad
            guard !Task.isCancelled, self.bridge?.projectRoot == bridge.projectRoot else { return }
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
            if !personal && syncIfEmpty && fresh.syncedAt == nil { await syncNotes() }
        } catch {
            _ = await annotationsLoad
            guard !Task.isCancelled, self.bridge?.projectRoot == bridge.projectRoot else { return }
            show(error.localizedDescription, error: true)
        }
    }

    func loadAnnotations() async {
        guard let bridge else { return }
        if let res = try? await bridge.run(["annotations-list"], as: AnnotationsListResponse.self, timeout: 25),
           res.ok, let list = res.annotations,
           self.bridge?.projectRoot == bridge.projectRoot {
            if annotations != list {
                annotations = list
                annotationsVersion &+= 1
            }
        }
    }

    func upsertAnnotation(_ raw: [String: Any]) async {
        guard let bridge, let payload = try? JSONSerialization.data(withJSONObject: raw) else { return }
        do {
            let res = try await bridge.run(["annotations-upsert"], input: payload, as: AnnotationUpsertResponse.self, timeout: 25)
            guard res.ok, let saved = res.annotation else {
                show("保存批注失败：\(res.message ?? res.errorType ?? "批注校验未通过")", error: true)
                await loadAnnotations()
                annotationsVersion &+= 1
                return
            }
            if let idx = annotations.firstIndex(where: { $0.id == saved.id }) {
                annotations[idx] = saved
            } else {
                annotations.append(saved)
            }
        } catch {
            show("保存批注失败：\(error.localizedDescription)", error: true)
            await loadAnnotations()
            annotationsVersion &+= 1
        }
    }

    func deleteAnnotation(id: String) async {
        guard let bridge else { return }
        annotations.removeAll { $0.id == id }
        do {
            let _ = try await bridge.run(["annotations-delete", "--id", id], as: ActionResponse.self, timeout: 25)
        } catch {
            show("删除批注失败：\(error.localizedDescription)", error: true)
            await loadAnnotations()
        }
    }

    func annotations(for row: NoteRow) -> [NoteAnnotation] {
        annotations.filter { $0.lectureKey == row.subId }
    }

    func findRowForAnnotation(lectureKey: String, noteId: String) -> NoteRow? {
        if !noteId.isEmpty, let exact = noteRows.first(where: { $0.id == noteId }) {
            return exact
        }
        return noteRows.first(where: { !$0.isLocal && $0.subId == lectureKey })
            ?? noteRows.first(where: { $0.subId == lectureKey })
    }

    func syncNotes(includeAnnotations: Bool = false, shareTitles: Bool = false, updateSharedTitles: Bool = false) async {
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
                if includeAnnotations && r.annotations?.ok != false { await loadAnnotations() }
                let hasFailure = (r.partialFailure == true) || !(r.failedItems ?? []).isEmpty
                show(r.message ?? "笔记已同步", error: hasFailure)
            } else {
                show(r.message ?? "同步失败：\(r.errorType ?? "未知")", error: true)
            }
        } catch { show(error.localizedDescription, error: true) }
    }

    func fetchNote(_ row: NoteRow) async throws -> Data {
        try await fetchNoteDocument(row).payload
    }

    func fetchNoteDocument(_ row: NoteRow) async throws -> NoteDocument {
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
            guard self.bridge?.projectRoot == bridge.projectRoot else { throw CancellationError() }
            // A sync may invalidate the shared read while this reader is still waiting.
            return try await fetchNoteDocument(row)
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

    func noteSearchIndex() async throws -> NoteSearchIndex {
        guard let bridge else { throw BridgeError(message: "未找到项目目录") }
        let root = bridge.projectRoot
        let revision = noteSearchRevision
        if let noteSearchTask,
           let key = noteSearchTaskKey,
           key.projectRoot == root,
           key.revision == revision,
           (indexedCorpus?.checked.timeIntervalSinceNow ?? 0) > -30 {
            let index = try await noteSearchTask.value
            guard self.bridge?.projectRoot == root, self.noteSearchRevision == revision else {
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
            guard self.bridge?.projectRoot == root, self.noteSearchRevision == revision else {
                throw CancellationError()
            }
            if previous != nil {
                for id in index.reindexedIDs { clearNoteCache(id) }
            }
            indexedCorpus = (root, index, Date())
            return index
        } catch {
            if self.bridge?.projectRoot == root && self.noteSearchRevision == revision {
                noteSearchTask = nil
                noteSearchTaskKey = nil
            }
            throw error
        }
    }

    func exportSelfTest(_ dir: URL) async {
        let rows = noteRows.filter { !$0.isLocal }
        guard let first = rows.first, let term = rows.map(\.term).max() else { return }
        do {
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try await exporter.export(try await fetchNote(first), to: dir.appending(path: "single.pdf"), transcript: true)
            let termRows = rows.filter { $0.term == term }.sorted { ($0.courseTitle, $0.date) < ($1.courseTitle, $1.date) }
            var items: [PDFExporter.Item] = []
            for r in termRows { items.append(.init(row: r, payload: try await fetchNote(r))) }
            _ = try await exporter.exportBatch(items, folder: nil, merged: dir.appending(path: "merged.pdf"), transcript: false) { _ in }
            try Data("ok \(termRows.count)".utf8).write(to: dir.appending(path: "done.txt"))
        } catch {
            try? Data("error \(error.localizedDescription)".utf8).write(to: dir.appending(path: "done.txt"))
        }
    }

    func approve(control: String, summarySha: String, version: String?, notes: String) async -> Bool {
        guard let bridge else { return false }
        do {
            let args = ["approve", "--control", control, "--summary-sha256", summarySha, "--confirm", "--notes", notes]
                + (version.map { ["--version", $0] } ?? [])
            let r = try await bridge.run(args, as: ActionResponse.self)
            if r.ok { show("已审核通过，可在“同步”页推送") } else { show(r.message ?? r.errorType ?? "审核未保存", error: true) }
            await refreshPublication()
            return r.ok
        } catch { show(error.localizedDescription, error: true); return false }
    }

    func unapprove(_ control: String) async {
        guard let bridge else { return }
        if let r = try? await bridge.run(["unapprove", "--control", control], as: ActionResponse.self), !r.ok {
            show(r.message ?? "无法撤回", error: true)
        }
        await loadNotes()
    }

    func checkRemote() async {
        guard !personal else { return }
        guard let bridge else { return }
        do {
            remote = try await bridge.run(["remote"], as: RemoteInfo.self, timeout: 90)
            remoteError = nil
        } catch { remoteError = error.localizedDescription }
    }

    func dryRun(control: String) async -> DryRunResult? {
        guard let bridge else { return nil }
        do {
            let r = try await bridge.run(["push", "--control", control, "--dry-run"], as: ActionResponse.self, timeout: 900)
            if let res = r.result { return res }
            show(r.message ?? r.errorType ?? "检查失败", error: true)
        } catch { show(error.localizedDescription, error: true) }
        return nil
    }

    func compare(control: String) async -> CompareResult? {
        guard let bridge else { return nil }
        do { return try await bridge.run(["compare", "--control", control], as: CompareResult.self, timeout: 120) }
        catch { show(error.localizedDescription, error: true); return nil }
    }

    func keepRemote(control: String) async {
        guard let bridge else { return }
        do {
            let r = try await bridge.run(["keep-remote", "--control", control], as: ActionResponse.self, timeout: 120)
            r.ok ? show("已保留云端版本，本机结果不会写入 data") : show(r.message ?? r.errorType ?? "操作失败", error: true)
        } catch { show(error.localizedDescription, error: true) }
        await loadNotes(); await checkRemote()
    }

    func refreshPublication() async {
        guard !personal else { return }
        guard let bridge else { return }
        do {
            let previous = publication
            let fresh = try await bridge.run(["push-batch-status"], as: PublicationState.self)
            guard !Task.isCancelled, self.bridge?.projectRoot == bridge.projectRoot else { return }
            if publication != fresh {
                publication = fresh
            }
            if publicationError != nil { publicationError = nil }
            let batchFinished = previous?.batch?.status == "running" && fresh.batch?.status != "running"
            let newlyCompleted = fresh.local.contains { row in
                row.publicationStatus == "completed" && previous?.local.first { $0.control == row.control }?.publicationStatus != "completed"
            }
            if batchFinished {
                let done = fresh.batch?.items.filter { $0.status == "completed" }.count ?? 0
                show("批量推送已结束，成功 \(done)/\(fresh.batch?.items.count ?? 0) 堂", error: fresh.batch?.status != "completed")
            }
            if previous != nil && newlyCompleted { await syncNotes(); await checkRemote() }
        } catch {
            guard !Task.isCancelled, self.bridge?.projectRoot == bridge.projectRoot else { return }
            // Keep the last safe snapshot, but say that it is old.
            publicationError = error.localizedDescription
        }
    }

    func pushMany(_ items: [BatchPushItem], email: Bool) async -> Bool {
        guard let bridge, !startingPush else { return false }
        startingPush = true
        defer { startingPush = false }
        do {
            let encoder = JSONEncoder()
            encoder.keyEncodingStrategy = .convertToSnakeCase
            let encoded = String(data: try encoder.encode(items), encoding: .utf8)!
            var args = ["push-many", "--items", encoded]
            if email { args.append("--email") }
            let result = try await bridge.run(args, as: ActionResponse.self)
            guard result.ok else { show(result.message ?? result.errorType ?? "批量推送未开始", error: true); return false }
            show("已加入推送队列，共 \(items.count) 堂")
            await refreshPublication()
            return true
        } catch { show(error.localizedDescription, error: true); return false }
    }

    func refreshMCPStatus() async {
        guard let bridge else { return }
        if let info = try? await bridge.run(["mcp-status"], as: MCPStatusInfo.self, timeout: 30) {
            mcpStatus = info
        }
    }

    func installMCP(agent: String? = nil, label: String? = nil) async {
        guard let bridge, !mcpBusy else { return }
        mcpBusy = true
        defer { mcpBusy = false }
        do {
            var cmd = ["mcp-install"]
            if let agent { cmd += ["--agent", agent] }
            let info = try await bridge.run(cmd, as: MCPStatusInfo.self, timeout: 30)
            mcpStatus = info
            if let label {
                show("已为 \(label) 接入只读笔记 MCP")
            } else {
                show("已接入 \(info.connectedCount) 个本机 Agent（只读笔记 MCP）")
            }
        } catch { show(error.localizedDescription, error: true) }
    }

    func uninstallMCP(agent: String? = nil, label: String? = nil) async {
        guard let bridge, !mcpBusy else { return }
        mcpBusy = true
        defer { mcpBusy = false }
        do {
            var cmd = ["mcp-uninstall"]
            if let agent { cmd += ["--agent", agent] }
            let info = try await bridge.run(cmd, as: MCPStatusInfo.self, timeout: 30)
            mcpStatus = info
            if let label {
                show("已从 \(label) 移除 iCourseNotes MCP")
            } else {
                show("已从本机 Agent 移除 iCourseNotes MCP")
            }
        } catch { show(error.localizedDescription, error: true) }
    }

    func push(control: String, email: Bool, overwrite: String? = nil) async {
        guard let bridge else { return }
        var args = ["push", "--control", control]
        if email { args.append("--email") }
        if let overwrite { args += ["--overwrite-remote", overwrite] }
        do {
            let r = try await bridge.run(args, as: ActionResponse.self)
            guard r.ok else { show(r.message ?? r.errorType ?? "推送未开始", error: true); return }
            show("开始推送")
            await refreshPublication()
        } catch { show(error.localizedDescription, error: true) }
    }
}
