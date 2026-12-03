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
        didSet { if section == .notes && oldValue != .notes && notes == nil { Task { await loadNotes() } } }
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
            noteSearchTask = nil
            noteSearchRevision += 1
        }
    }
    private(set) var noteSearchRevision = 0
    @ObservationIgnored private var noteSearchTask: Task<NoteSearchIndex, Error>?
    @ObservationIgnored private var notePayloadCache: [NoteRow.ID: Data] = [:]
    @ObservationIgnored private var noteCacheOrder: [NoteRow.ID] = []
    var syncing = false
    var selectedNote: NoteRow?
    var remote: RemoteInfo?
    var remoteError: String?
    var publication: PublicationState?
    var publicationError: String?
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

    var toast: Toast?
    var exporting: (done: Int, total: Int, label: String)?
    var showBatchExport = false
    var showBatchMarkdownExport = false
    @ObservationIgnored private var pdfExporter: PDFExporter?
    var exporter: PDFExporter {
        if let pdfExporter { return pdfExporter }
        let e = PDFExporter(); pdfExporter = e; return e
    }
    private var pollTask: Task<Void, Never>?
    private var cloudTask: Task<Void, Never>?

    init() {
        if let root = Bridge.locateProject() { bridge = Bridge(projectRoot: root) }
    }

    func startup() {
        guard bridge != nil else { return }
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
        UserDefaults.standard.set(url.path, forKey: "projectRoot")
        bridge = Bridge.locateProject().map(Bridge.init)
        clearNoteCache()
        notes = nil
        selectedNote = nil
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
        let age = cloud.map { Date().timeIntervalSince1970 - $0.checkedAt } ?? .infinity
        if age > seconds { Task { await refreshCloud(); await checkRemote() } }
    }

    func refreshCloud() async {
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
                await self?.refreshStatus()
                await self?.refreshPublication()
                let running = self?.currentQueue?.coordinatorAlive ?? false
                try? await Task.sleep(for: .seconds(running || self?.publicationBusy == true ? 4 : 12))
            }
        }
    }

    func refreshStatus() async {
        guard let bridge else { return }
        var args = ["status"]
        if let sel = selectedQueue { args += ["--queue", sel] }
        if let sub = activeLecture?.subId ?? currentQueue?.currentSubId { args += ["--history-sub", sub] }
        do {
            status = try await bridge.run(args, as: StatusResponse.self, timeout: 40)
            statusError = nil
            if currentQueue?.coordinatorAlive == true { macmon.start() } else { macmon.stop() }
            // A lecture that just finished recognition must appear in 笔记 for review.
            let ready = Set((status?.queues ?? []).flatMap(\.lectures).filter { $0.status == "awaiting_content_review" }.map(\.subId))
            let listed = Set((notes?.local ?? []).map(\.subId))
            if !ready.isSubset(of: listed) { await loadNotes() }
        } catch {
            statusError = error.localizedDescription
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
            if r.ok { show(afterCurrent ? "将在本堂完成后暂停队列" : "已请求暂停，检查点保存后停止") }
            else if r.needsConfirmation != true { show(r.message ?? r.errorType ?? "暂停失败", error: true) }
            await refreshStatus()
            return r
        } catch { show(error.localizedDescription, error: true); return nil }
    }

    func resume(_ queue: QueueInfo, retryFailed: Bool) async {
        guard let bridge else { return }
        busyAction = "resume"
        defer { busyAction = nil }
        var args = ["resume", "--control", queue.control]
        if retryFailed { args.append("--retry-failed") }
        do {
            let r = try await bridge.run(args, as: ActionResponse.self)
            r.ok ? show(retryFailed ? "已重新启动失败课次（复用已保存的块）" : "已从断点续跑") : show(r.message ?? r.errorType ?? "续跑失败", error: true)
            try? await Task.sleep(for: .seconds(1.5))
            await refreshStatus()
        } catch { show(error.localizedDescription, error: true) }
    }

    // MARK: scan

    func loadInventory() async {
        guard let bridge else { return }
        if let r = try? await bridge.run(["inventory"], as: InventoryResponse.self), r.ok {
            inventory = r
            selection = Set((r.ready ?? []).filter { $0.selectable == true }.map(\.subId))
        }
    }

    func scan() async {
        guard let bridge, !scanning else { return }
        scanning = true; scanStarted = Date()
        defer { scanning = false; scanStarted = nil }
        do {
            let r = try await bridge.run(["scan"], as: InventoryResponse.self, timeout: 960)
            if r.ok {
                inventory = r
                selection = Set((r.ready ?? []).filter { $0.selectable == true }.map(\.subId))
                let n = r.ready?.count ?? 0
                show(n > 0 ? "发现 \(n) 堂可识别的新回放" : "没有新的可识别回放")
            } else {
                show(r.message ?? "检查失败：\(r.errorType ?? "未知")", error: true)
            }
        } catch { show(error.localizedDescription, error: true) }
    }

    func startRecognition() async {
        guard let bridge, let control = inventory?.control, !selection.isEmpty else { return }
        starting = true
        defer { starting = false }
        do {
            let timeout = max(900.0, TimeInterval(selection.count) * 480.0)
            let r = try await bridge.run(["start", "--control", control, "--sub-ids", selection.sorted().joined(separator: ",")],
                                         as: ActionResponse.self, timeout: timeout)
            if r.ok {
                show("识别已启动")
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

    var noteRows: [NoteRow] {
        var rows: [NoteRow] = []
        for l in notes?.local ?? [] {
            rows.append(NoteRow(subId: l.subId, courseId: l.courseId, courseTitle: l.courseTitle, date: l.date ?? "",
                                title: l.title ?? "", source: .local(control: l.control), status: l.status, figures: nil, emailed: false,
                                approved: l.approved ?? false, term: l.term ?? "", termLabel: l.termLabel ?? "其他"))
        }
        for n in notes?.lectures ?? [] {
            rows.append(NoteRow(subId: n.subId, courseId: n.courseId, courseTitle: n.courseTitle, date: n.date ?? "",
                                title: n.title ?? "", source: n.source == "archive" ? .archive : .data,
                                status: n.source == "archive" ? "imported" : "published", figures: n.figures, emailed: n.emailed ?? false,
                                term: n.term ?? "", termLabel: n.termLabel ?? "其他", archiveOrder: n.order))
        }
        return rows.sorted {
            if $0.courseId == $1.courseId, let a = $0.archiveOrder, let b = $1.archiveOrder { return a < b }
            return $0.date == $1.date ? $0.isLocal && !$1.isLocal : $0.date > $1.date
        }
    }

    var courses: [String] {
        var seen: [String] = []
        for r in noteRows where !seen.contains(r.courseTitle) { seen.append(r.courseTitle) }
        return seen
    }

    func clearNoteCache(_ id: NoteRow.ID? = nil) {
        if let id {
            notePayloadCache.removeValue(forKey: id)
            noteCacheOrder.removeAll { $0 == id }
        } else {
            notePayloadCache.removeAll()
            noteCacheOrder.removeAll()
        }
    }

    func loadNotes() async {
        guard let bridge else { return }
        do {
            let previousSync = notes?.syncedAt
            notes = try await bridge.run(["notes-list"], as: NotesList.self, timeout: 60)
            if previousSync != notes?.syncedAt { clearNoteCache() }
            if notes?.syncedAt == nil { await syncNotes() }
        } catch { show(error.localizedDescription, error: true) }
    }

    func syncNotes() async {
        guard let bridge, !syncing else { return }
        syncing = true
        defer { syncing = false }
        do {
            let r = try await bridge.run(["notes-sync"], as: ActionResponse.self, timeout: 400)
            if r.ok {
                clearNoteCache()
                notes = try await bridge.run(["notes-list"], as: NotesList.self, timeout: 60)
                show("已同步 data 最新笔记")
            } else {
                show(r.message ?? "同步失败：\(r.errorType ?? "未知")", error: true)
            }
        } catch { show(error.localizedDescription, error: true) }
    }

    func fetchNote(_ row: NoteRow, bypassCache: Bool = false) async throws -> Data {
        if !bypassCache, let cached = notePayloadCache[row.id] {
            return cached
        }
        guard let bridge else { throw BridgeError(message: "未找到项目目录") }
        let args = row.control.map { ["note", "--control", $0] } ?? ["note", "--sub-id", row.subId]
        let data = try await bridge.raw(args, timeout: 60)
        guard let obj = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw BridgeError(message: "笔记数据无效")
        }
        if obj["ok"] as? Bool != true {
            throw BridgeError(message: obj["message"] as? String ?? "读取失败：\(obj["error_type"] as? String ?? "未知")")
        }
        let payload = try JSONSerialization.data(withJSONObject: obj["note"] ?? [:])
        notePayloadCache[row.id] = payload
        noteCacheOrder.removeAll { $0 == row.id }
        noteCacheOrder.append(row.id)
        if noteCacheOrder.count > 24, let evicted = noteCacheOrder.first {
            noteCacheOrder.removeFirst()
            notePayloadCache.removeValue(forKey: evicted)
        }
        return payload
    }

    func noteSearchIndex() async throws -> NoteSearchIndex {
        if let noteSearchTask { return try await noteSearchTask.value }
        guard let bridge else { throw BridgeError(message: "未找到项目目录") }
        let revision = noteSearchRevision
        let task = Task.detached {
            let corpus = try await bridge.run(["notes-search-corpus"], as: NoteSearchCorpus.self, timeout: 90)
            guard corpus.ok else { throw BridgeError(message: "无法读取本机笔记") }
            return NoteSearchIndex(corpus)
        }
        noteSearchTask = task
        do { return try await task.value }
        catch {
            if revision == noteSearchRevision { noteSearchTask = nil }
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

    func approve(control: String, summarySha: String, notes: String) async -> Bool {
        guard let bridge else { return false }
        do {
            let r = try await bridge.run(["approve", "--control", control, "--summary-sha256", summarySha, "--confirm", "--notes", notes],
                                         as: ActionResponse.self)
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
        guard let bridge else { return }
        do {
            let previous = publication
            let fresh = try await bridge.run(["push-batch-status"], as: PublicationState.self)
            publication = fresh
            publicationError = nil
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
