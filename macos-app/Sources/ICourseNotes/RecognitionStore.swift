import Foundation
import Observation

/// Recognition queue, inventory scanning, local ASR launch, and hardware telemetry state.
@MainActor @Observable
final class RecognitionStore {
    let macmon = Macmon()

    var status: StatusResponse?
    var statusError: String?
    var selectedQueue: String?
    var busyAction: String?

    var handouts: [String: HandoutRequest] = [:]
    var inventory: InventoryResponse? {
        didSet {
            if inventory?.control != oldValue?.control || inventory?.started == true { handouts.removeAll() }
        }
    }
    var scanning = false
    var scanStarted: Date?
    var selection: Set<String> = []
    var starting = false

    @ObservationIgnored private var externalImportAttempts: [String: Double] = [:]
    @ObservationIgnored private var observedGeminiSummaries: [String: String] = [:]
    private var importingExternalSummary = false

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

    var recognitionSelection: [String] {
        (inventory?.ready ?? []).filter { selection.contains($0.subId) && $0.selectable == true }
            .map(\.subId).sorted()
    }

    func resetWorkspaceState() {
        handouts.removeAll()
        externalImportAttempts = [:]
        observedGeminiSummaries = [:]
    }

    func refreshStatus(
        bridge: Bridge?,
        personal: Bool,
        isRecognizeActive: Bool,
        getNoteRows: () -> [NoteRow],
        getSelectedNote: () -> NoteRow?,
        selectNote: (NoteRow) -> Void,
        clearNoteCache: (NoteRow.ID?) -> Void,
        loadNotes: (_ syncIfEmpty: Bool) async -> Void,
        cleanAudio: (Bridge) -> Void,
        showToast: (String, Bool) -> Void,
        isCurrentProject: (URL) -> Bool
    ) async {
        guard let bridge else { return }
        let queue = selectedQueue
        var args = ["status"]
        if let queue { args += ["--queue", queue] }
        if let sub = activeLecture?.subId ?? currentQueue?.currentSubId { args += ["--history-sub", sub] }
        do {
            let fresh = try await bridge.run(args, as: StatusResponse.self, timeout: 40)
            guard !Task.isCancelled, isCurrentProject(bridge.projectRoot), selectedQueue == queue else { return }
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
                macmon.setPublishing(isRecognizeActive)
                macmon.start()
            } else {
                macmon.stop()
            }
            // A lecture that just finished recognition must appear in 笔记 for review.
            let noteRows = getNoteRows()
            let ready = Set((fresh.queues ?? []).flatMap(\.lectures).filter { $0.status == "awaiting_content_review" || (personal && $0.status == "completed") }.map(\.subId))
            let listed = Set(noteRows.filter { personal || $0.isLocal }.map(\.subId))
            for row in finished { clearNoteCache("l" + row.subId) }
            if !finished.isEmpty || !ready.isSubset(of: listed) { await loadNotes(true) }
            let gemini = (fresh.queues ?? []).flatMap(\.lectures).filter {
                $0.agyModel != nil && $0.status == "completed" && $0.summaryVersion != nil &&
                observedGeminiSummaries[$0.control] != $0.summaryVersion
            }
            if !gemini.isEmpty {
                for lecture in gemini {
                    observedGeminiSummaries[lecture.control] = lecture.summaryVersion
                    clearNoteCache("g" + lecture.subId)
                }
                await loadNotes(false)
                if let selectedNote = getSelectedNote(), selectedNote.isExternal,
                   let updated = getNoteRows().first(where: { $0.id == selectedNote.id }) {
                    selectNote(updated)
                }
            }
            for item in fresh.externalSummariesReady ?? [] where externalImportAttempts[item.control] != item.readyAt {
                guard !importingExternalSummary, isCurrentProject(bridge.projectRoot) else { continue }
                externalImportAttempts[item.control] = item.readyAt
                await importReadySummary(
                    control: item.control,
                    bridge: bridge,
                    isCurrentProject: isCurrentProject,
                    clearNoteCache: clearNoteCache,
                    loadNotes: loadNotes,
                    getNoteRows: getNoteRows,
                    getSelectedNote: getSelectedNote,
                    selectNote: selectNote,
                    showToast: showToast
                )
            }
        } catch {
            guard !Task.isCancelled, isCurrentProject(bridge.projectRoot), selectedQueue == queue else { return }
            let message = error.localizedDescription
            if statusError != message { statusError = message }
        }
    }

    private func importReadySummary(
        control: String,
        bridge: Bridge,
        isCurrentProject: (URL) -> Bool,
        clearNoteCache: (NoteRow.ID?) -> Void,
        loadNotes: (_ syncIfEmpty: Bool) async -> Void,
        getNoteRows: () -> [NoteRow],
        getSelectedNote: () -> NoteRow?,
        selectNote: (NoteRow) -> Void,
        showToast: (String, Bool) -> Void
    ) async {
        guard !importingExternalSummary else { return }
        importingExternalSummary = true
        defer { importingExternalSummary = false }
        do {
            let result = try await bridge.run(["import-external-summary", "--control", control, "--ready"],
                                              as: ExternalSummaryImport.self, timeout: 90)
            guard isCurrentProject(bridge.projectRoot) else { return }
            guard result.ok, let sid = result.subId else {
                showToast(result.message ?? "导入成稿失败：\(result.errorType ?? "未知")", true)
                return
            }
            guard result.changed == true else { return }
            clearNoteCache("g" + sid)
            await loadNotes(false)
            let row = getNoteRows().first { $0.isExternal && $0.subId == sid }
            if getSelectedNote()?.id == row?.id, let row { selectNote(row) }
            showToast("已导入外部成稿", false)
        } catch {
            showToast(error.localizedDescription, true)
        }
    }

    func pause(
        _ queue: QueueInfo,
        force: Bool = false,
        afterCurrent: Bool = false,
        bridge: Bridge?,
        showToast: (String, Bool) -> Void,
        refresh: () async -> Void
    ) async -> ActionResponse? {
        guard let bridge else { return nil }
        busyAction = "pause"
        defer { busyAction = nil }
        var args = ["pause", "--control", queue.control]
        if force { args.append("--force") }
        if afterCurrent { args.append("--after-current") }
        do {
            let r = try await bridge.run(args, as: ActionResponse.self)
            if r.ok { showToast(afterCurrent || r.afterCurrent == true ? "将在本堂完成后暂停队列" : "已请求暂停，检查点保存后停止", false) }
            else if r.needsConfirmation != true { showToast(r.message ?? r.errorType ?? "暂停失败", true) }
            await refresh()
            return r
        } catch {
            showToast(error.localizedDescription, true)
            return nil
        }
    }

    func editQueue(
        _ queue: QueueInfo,
        id: String,
        action: String,
        bridge: Bridge?,
        showToast: (String, Bool) -> Void,
        refresh: () async -> Void
    ) async {
        guard let bridge, busyAction == nil else { return }
        busyAction = "edit-queue"
        defer { busyAction = nil }
        do {
            let result = try await bridge.run(["edit-queue", "--control", queue.control, "--sub-id", id, "--action", action], as: ActionResponse.self)
            if !result.ok { showToast(result.message ?? "无法调整队列", true) }
            await refresh()
        } catch { showToast(error.localizedDescription, true) }
    }

    func resume(
        _ queue: QueueInfo,
        retryFailed: Bool,
        only: String? = nil,
        confirmReviewRetry: Bool = false,
        bridge: Bridge?,
        showToast: (String, Bool) -> Void,
        refresh: () async -> Void
    ) async -> ActionResponse? {
        guard let bridge else { return nil }
        busyAction = "resume"
        defer { busyAction = nil }
        var args = ["resume", "--control", queue.control]
        if let only { args += ["--only", only] }
        if retryFailed { args.append("--retry-failed") }
        if confirmReviewRetry { args.append("--confirm-review-retry") }
        do {
            let api = FileManager.default.fileExists(atPath: URL(fileURLWithPath: queue.control).appending(path: "handout-routing.json").path)
            let r = try await bridge.run(args, as: ActionResponse.self, handoutAPI: api)
            if !r.ok && r.needsConfirmation == true { return r }
            r.ok ? showToast(retryFailed ? "已重新启动失败课次（复用已保存的块）" : "已从断点续跑", false)
                 : showToast(r.message ?? r.errorType ?? "续跑失败", true)
            try? await Task.sleep(for: .seconds(1.5))
            await refresh()
            return r
        } catch {
            showToast(error.localizedDescription, true)
            return nil
        }
    }

    func loadInventory(bridge: Bridge?, personal: Bool) async {
        guard let bridge else { return }
        if let r = try? await bridge.run(["inventory"], as: InventoryResponse.self), r.ok {
            inventory = r
            selection = personal || r.temporaryCourses == true ? [] : Set((r.ready ?? []).filter { $0.selectable == true }.map(\.subId))
        }
    }

    func scan(courseIDs: String? = nil, bridge: Bridge?, personal: Bool, showToast: (String, Bool) -> Void) async {
        guard let bridge, !scanning else { return }
        scanning = true
        scanStarted = Date()
        defer { scanning = false; scanStarted = nil }
        do {
            let r = try await bridge.run(["scan"] + (courseIDs.map { ["--course-ids", $0] } ?? []), as: InventoryResponse.self, timeout: 960)
            if r.ok {
                inventory = r
                selection = personal || r.temporaryCourses == true ? [] : Set((r.ready ?? []).filter { $0.selectable == true }.map(\.subId))
                let n = r.ready?.count ?? 0
                showToast(n > 0 ? "发现 \(n) 堂可识别的新回放" : "没有新的可识别回放", false)
            } else {
                showToast(r.message ?? "检查失败：\(r.errorType ?? "未知")", true)
            }
        } catch { showToast(error.localizedDescription, true) }
    }

    func startRecognition(
        agyModel: String?,
        bridge: Bridge?,
        personal: Bool,
        installerReady: Bool,
        onNeedSetup: () -> Void,
        onStarted: () async -> Void,
        showToast: (String, Bool) -> Void
    ) async {
        let selected = recognitionSelection
        guard let bridge, let control = inventory?.control, !selected.isEmpty, !starting else { return }
        if personal && !installerReady {
            showToast("请先在设置的「本地识别」中下载或校验语音模型。", true)
            onNeedSetup()
            return
        }
        starting = true
        defer { starting = false }
        do {
            let timeout = max(900.0, TimeInterval(selected.count) * 480.0)
            var args = ["start", "--control", control, "--sub-ids", selected.joined(separator: ",")]
            if let agyModel { args += ["--agy-model", agyModel] } else { args.append("--deepseek") }
            let selectedModel = agyModel ?? AgyModel.selection()
            let plans = handouts.filter { selected.contains($0.key) }.mapValues { plan in
                if plan.api != nil { return plan }
                return HandoutRequest(course: plan.course, model: selectedModel, instructions: plan.instructions,
                               pages: plan.pages, search: plan.search)
            }
            if !plans.isEmpty { args.append("--handouts") }
            let input = plans.isEmpty ? nil : try await Task.detached { try JSONEncoder().encode(plans) }.value
            let r = try await bridge.run(args, input: input, as: ActionResponse.self, timeout: timeout,
                                         handoutAPI: plans.values.contains { $0.api != nil })
            if r.ok {
                handouts.removeAll()
                showToast(agyModel == nil ? "已按 AI 服务设置启动识别" : "已启动 Antigravity 流程", false)
                selectedQueue = nil
                await loadInventory(bridge: bridge, personal: personal)
                await onStarted()
            } else {
                showToast(r.message ?? r.errorType ?? "启动失败", true)
            }
        } catch { showToast(error.localizedDescription, true) }
    }
}
