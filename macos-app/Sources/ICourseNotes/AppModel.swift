import AppKit
import Foundation
import Observation
import SwiftUI

enum AppSection { case notes, workbench }

enum WorkbenchTab: String, CaseIterable {
    case recognize, sync, materials, api, courses, prompts, settings, campus, resources, ready, health, updates

    var settingsPage: AccountSettingsPage? {
        switch self {
        case .recognize, .sync, .materials: nil
        case .settings: .workspace
        case .campus: .campus
        case .courses: .courses
        case .api: .api
        case .prompts: .prompts
        case .resources: .resources
        case .ready: .ready
        case .health: .health
        case .updates: .updates
        }
    }

    var isConfiguration: Bool { settingsPage != nil }
}

struct Toast: Identifiable, Equatable {
    let id = UUID()
    let text: String
    let isError: Bool
}

@MainActor @Observable
final class AppModel {
    let account = LocalAccount.current
    var canSwitchWorkspace: Bool {
        recognitionStore.polish?.running != true && !scanning && !starting && !syncing && !publicationBusy && !installer.running &&
        !startingPush && busyAction == nil && exporting == nil && status?.workerActive != true &&
        !(status?.queues ?? []).contains { $0.coordinatorAlive }
    }
    let agy = AgyCatalog()
    var activeLibrary: ModelLibrary?
    @ObservationIgnored private var loadedLibraryRoot: URL?
    @ObservationIgnored private var activeLibraryTask: (root: URL, task: Task<Bool, Never>)?
    var keychainAccessDenied = false

    func setActiveLibrary(_ library: ModelLibrary?) {
        activeLibrary = library
        loadedLibraryRoot = bridge?.projectRoot
        activeLibraryTask = nil
    }

    /// Loads AI model library metadata on demand so startup/reading never touches the credentials keychain item.
    /// Returns true only when model configuration was actually read; failures leave the workspace retryable.
    @discardableResult
    func ensureActiveLibraryLoaded() async -> Bool {
        guard let bridge else { return false }
        let root = bridge.projectRoot
        if let active = activeLibraryTask, active.root == root {
            return await active.task.value
        }
        guard loadedLibraryRoot != root else { return true }
        let creds = bridge.credentials
        let task = Task { [weak self] () -> Bool in
            let result: Result<ModelLibrary?, Error> = await Task.detached(priority: .userInitiated) {
                Result { try AISettings.read(creds.read()).library }
            }.value
            guard let self, self.bridge?.projectRoot == root else { return false }
            self.activeLibraryTask = nil
            switch result {
            case .success(let library):
                if self.loadedLibraryRoot != root {
                    self.loadedLibraryRoot = root
                    self.activeLibrary = library
                }
                return true
            case .failure(let error):
                let message = (error as? DesktopCredentials.Failure)?.message
                    ?? (error as? BridgeError)?.message
                    ?? "无法读取模型配置，请在设置中检查凭据。"
                self.show(message, error: true)
                return false
            }
        }
        activeLibraryTask = (root, task)
        return await task.value
    }
    var hasUnsavedAISettings = false
    let recognitionStore = RecognitionStore()
    let notesStore = NotesLibraryStore()
    let syncStore = SyncCloudStore()
    let mcpStore = MCPStore()

    var section: AppSection = .notes {
        didSet { macmon.setPublishing(isRecognizeActive) }
    }
    private(set) var workbenchTab: WorkbenchTab = .recognize {
        didSet { macmon.setPublishing(isRecognizeActive) }
    }
    var isRecognizeActive: Bool {
        section == .workbench && workbenchTab == .recognize
    }

    func showReader() {
        section = .notes
    }

    var materialCourseID: String?

    func showMaterials(for course: String) {
        materialCourseID = course
        showWorkbench(.materials)
    }

    func showWorkbench(_ tab: WorkbenchTab? = nil) {
        guard bridge != nil else { return }
        let target = tab ?? workbenchTab
        workbenchTab = personal && target == .sync ? .recognize : target
        section = .workbench
    }

    var accent: AppAccent = AppAccent(rawValue: LocalAccount.current.defaults.string(forKey: "appAccent") ?? "") ?? .clay {
        didSet { account.defaults.set(accent.rawValue, forKey: "appAccent") }
    }
    var bridge: Bridge?
    var macmon: Macmon { recognitionStore.macmon }

    // progress & scan forwarding
    var status: StatusResponse? {
        get { recognitionStore.status }
        set { recognitionStore.status = newValue }
    }
    var statusError: String? {
        get { recognitionStore.statusError }
        set { recognitionStore.statusError = newValue }
    }
    var selectedQueue: String? {
        get { recognitionStore.selectedQueue }
        set { recognitionStore.selectedQueue = newValue }
    }
    var busyAction: String? {
        get { recognitionStore.busyAction }
        set { recognitionStore.busyAction = newValue }
    }
    var inventory: InventoryResponse? {
        get { recognitionStore.inventory }
        set { recognitionStore.inventory = newValue }
    }
    var scanning: Bool {
        get { recognitionStore.scanning }
        set { recognitionStore.scanning = newValue }
    }
    var scanStarted: Date? {
        get { recognitionStore.scanStarted }
        set { recognitionStore.scanStarted = newValue }
    }
    var selection: Set<String> {
        get { recognitionStore.selection }
        set { recognitionStore.selection = newValue }
    }
    var starting: Bool {
        get { recognitionStore.starting }
        set { recognitionStore.starting = newValue }
    }
    var currentQueue: QueueInfo? { recognitionStore.currentQueue }
    var activeLecture: LectureRun? { recognitionStore.activeLecture }
    var recognitionSelection: [String] { recognitionStore.recognitionSelection }

    // notes & annotations forwarding
    var notes: NotesList? {
        get { notesStore.notes }
        set { notesStore.notes = newValue }
    }
    var handoutRevision = 0
    var noteRows: [NoteRow] { notesStore.noteRows }
    var courseSequence: CourseSequence { notesStore.sequence }
    var courses: [String] { courseSequence.titles }
    var termLabels: [String] { notesStore.termLabels }
    var noteSearchRevision: Int { notesStore.noteSearchRevision }
    var syncing: Bool {
        get { notesStore.syncing }
        set { notesStore.syncing = newValue }
    }
    var lastSyncReport: ActionResponse? {
        get { notesStore.lastSyncReport }
        set { notesStore.lastSyncReport = newValue }
    }
    var selectedNote: NoteRow? {
        get { notesStore.selectedNote }
        set { notesStore.selectedNote = newValue }
    }
    var noteCourse: String {
        get { notesStore.noteCourse }
        set { notesStore.noteCourse = newValue }
    }
    var annotations: [NoteAnnotation] { notesStore.annotations }
    var annotationsVersion: Int { notesStore.annotationsVersion }

    // publication, remote, review, and cloud forwarding
    var remote: RemoteInfo? {
        get { syncStore.remote }
        set { syncStore.remote = newValue }
    }
    var remoteError: String? {
        get { syncStore.remoteError }
        set { syncStore.remoteError = newValue }
    }
    var publication: PublicationState? {
        get { syncStore.publication }
        set { syncStore.publication = newValue }
    }
    var publicationError: String? {
        get { syncStore.publicationError }
        set { syncStore.publicationError = newValue }
    }
    var reprocessing: String? {
        get { syncStore.reprocessing }
        set { syncStore.reprocessing = newValue }
    }
    var reviewRevision: Int {
        get { syncStore.reviewRevision }
        set { syncStore.reviewRevision = newValue }
    }
    var startingPush: Bool {
        get { syncStore.startingPush }
        set { syncStore.startingPush = newValue }
    }
    var publicationBusy: Bool { syncStore.publicationBusy }
    var cloud: CloudStatus? {
        get { syncStore.cloud }
        set { syncStore.cloud = newValue }
    }
    var cloudError: String? {
        get { syncStore.cloudError }
        set { syncStore.cloudError = newValue }
    }
    var cloudChecking: Bool {
        get { syncStore.cloudChecking }
        set { syncStore.cloudChecking = newValue }
    }

    // read-only MCP access for agents
    var mcpStatus: MCPStatusInfo? {
        get { mcpStore.mcpStatus }
        set { mcpStore.mcpStatus = newValue }
    }
    var mcpBusy: Bool {
        get { mcpStore.mcpBusy }
        set { mcpStore.mcpBusy = newValue }
    }

    // ticked-off attention items (persisted; see Attention.swift)
    var acknowledged: Set<String> = Set(LocalAccount.current.defaults.stringArray(forKey: "acknowledgedAttention") ?? []) {
        didSet { account.defaults.set(Array(acknowledged), forKey: "acknowledgedAttention") }
    }

    var toast: Toast?
    var exporting: (done: Int, total: Int, label: String)?
    var showBatchExport = false
    var showCurrentExport = false
    var exportIncludeAnnotations: Bool = (LocalAccount.current.defaults.object(forKey: "exportIncludeAnnotations") as? Bool) ?? true {
        didSet { account.defaults.set(exportIncludeAnnotations, forKey: "exportIncludeAnnotations") }
    }
    @ObservationIgnored private var pdfExporter: PDFExporter?
    var exporter: PDFExporter {
        if let pdfExporter { return pdfExporter }
        let e = PDFExporter(); pdfExporter = e; return e
    }
    @ObservationIgnored private var lastPollAt: Double = 0
    private var pollTask: Task<Void, Never>?
    @ObservationIgnored private var pollRefresh: (id: UUID, task: Task<Void, Never>)?

    let installer = ModelInstaller()
    var showSetup = false
    var personal: Bool { bridge?.personal == true }

    init() {
        configureBridge()
    }

    private func configureBridge() {
        bridge = Bridge.locateProject().map(Bridge.configured)
        notesStore.loadOrder(root: bridge?.projectRoot, defaults: account.defaults)
    }

    private func isCurrentProject(_ root: URL) -> Bool {
        bridge?.projectRoot == root
    }

    func stopWorkspace() {
        let oldRoot = bridge?.projectRoot
        pollTask?.cancel()
        pollRefresh?.task.cancel()
        pollRefresh = nil
        syncStore.stopPolling()
        notesStore.stopWorkspaceState()
        macmon.stop()
        activeLibrary = nil
        loadedLibraryRoot = nil
        activeLibraryTask = nil
        keychainAccessDenied = false
        if let oldRoot { DesktopCredentials.invalidateDatabaseCache(for: oldRoot) }
        bridge = nil
    }

    private func cleanAudio(_ bridge: Bridge) {
        guard bridge.personal, let days = LocalAccount.current.defaults.object(forKey: "audioRetention") as? Int, days >= 0 else { return }
        Task.detached(priority: .utility) {
            let _: WorkspaceReport? = try? bridge.exchange("mac_health.py", in: bridge.projectRoot,
                request: ["personal": true, "model": ModelInstaller.location.path, "audioDays": days], timeout: 90)
        }
    }

    func retryPersonalWorkspace() {
        keychainAccessDenied = false
        startup(allowKeychainRetry: true)
    }

    func startup(allowKeychainRetry: Bool = false) {
        guard let bridge else { return }
        if bridge.personal {
            Task {
                do {
                    _ = try await Task.detached { try PersonalWorkspace.prepare(at: bridge.projectRoot, allowRetry: allowKeychainRetry) }.value
                    guard self.bridge?.projectRoot == bridge.projectRoot else { return }
                    keychainAccessDenied = false
                    showSetup = !LocalAccount.current.defaults.bool(forKey: "personalSetupComplete")
                    cleanAudio(bridge)
                    installer.inspect(bridge)
                    startPolling()
                    await loadNotes(syncIfEmpty: false)
                    await loadInventory()
                } catch let error as DesktopCredentials.Failure {
                    if error.isAuthorizationDenied { keychainAccessDenied = true }
                    show(error.message, error: true)
                } catch {
                    show((error as? BridgeError)?.message ?? "无法打开个人工作区，请检查钥匙串与目录权限。", error: true)
                }
            }
            return
        }
        keychainAccessDenied = false
        startPolling()
        startCloudPolling()
        // Launch arguments (e.g. `--args -section notes -noteSub 695615`) open a view directly.
        let d = UserDefaults.standard
        if let target = d.string(forKey: "section") {
            if target == "workbench" { showWorkbench() }
            else if let tab = WorkbenchTab(rawValue: target) { showWorkbench(tab) }
        }
        Task {
            await loadNotes(); await loadInventory()
            if let sub = d.string(forKey: "noteSub") { selectedNote = noteRows.first { $0.subId == sub } }
            // Verification hook: export one note and the newest term (merged) without dialogs.
            if let dir = d.string(forKey: "exportTestDir") { await exportSelfTest(URL(fileURLWithPath: dir)) }
        }
    }

    func setProject(_ url: URL) {
        guard recognitionStore.polish?.running != true else {
            show("请等讲义润色结束后切换项目。", error: true)
            return
        }
        guard Bridge.availableProject(url, for: account) else {
            show("此项目已关联其他本机账号", error: true)
            return
        }
        let oldRoot = bridge?.projectRoot
        pollTask?.cancel()
        pollRefresh?.task.cancel()
        pollRefresh = nil
        lastPollAt = 0
        activeLibrary = nil
        loadedLibraryRoot = nil
        activeLibraryTask = nil
        keychainAccessDenied = false
        if let oldRoot { DesktopCredentials.invalidateDatabaseCache(for: oldRoot) }
        account.defaults.set(url.path, forKey: "projectRoot")
        configureBridge()
        recognitionStore.resetWorkspaceState()
        notesStore.resetForWorkspaceChange()
        mcpStore.reset()
        if bridge == nil { show("所选目录不是 iCourse 项目根目录", error: true) } else { startup() }
    }

    func show(_ text: String, error: Bool = false) {
        toast = Toast(text: text, isError: error)
        let id = toast?.id
        Task { try? await Task.sleep(for: .seconds(error ? 7 : 4)); if toast?.id == id { toast = nil } }
    }

    // MARK: polling coordination

    func startCloudPolling() {
        syncStore.startCloudPolling(bridge: { [weak self] in self?.bridge }, personal: { [weak self] in self?.personal == true })
    }

    func refreshCloudIfStale(after seconds: Double = 300) {
        syncStore.refreshCloudIfStale(after: seconds, bridge: bridge, personal: personal)
    }

    func refreshCloud() async {
        await syncStore.refreshCloud(bridge: bridge, personal: personal)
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
        guard let bridge, Date().timeIntervalSince1970 - lastPollAt >= 2 else { return }
        if bridge.personal, DesktopCredentials.isDatabaseAccessDenied(for: bridge.projectRoot) {
            keychainAccessDenied = true
            return
        }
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

    // MARK: recognition actions

    func refreshStatus() async {
        await recognitionStore.refreshStatus(
            bridge: bridge,
            personal: personal,
            getNoteRows: { noteRows },
            getSelectedNote: { selectedNote },
            selectNote: { selectedNote = $0 },
            clearNoteCache: { clearNoteCache($0) },
            loadNotes: { syncIfEmpty in await self.loadNotes(syncIfEmpty: syncIfEmpty) },
            cleanAudio: { cleanAudio($0) },
            showToast: { msg, err in show(msg, error: err) },
            isCurrentProject: { isCurrentProject($0) }
        )
    }

    func pause(_ queue: QueueInfo, force: Bool = false, afterCurrent: Bool = false) async -> ActionResponse? {
        await recognitionStore.pause(
            queue,
            force: force,
            afterCurrent: afterCurrent,
            bridge: bridge,
            showToast: { msg, err in show(msg, error: err) },
            refresh: { await refreshStatus() }
        )
    }

    func editQueue(_ queue: QueueInfo, id: String, action: String) async {
        await recognitionStore.editQueue(
            queue,
            id: id,
            action: action,
            bridge: bridge,
            showToast: { msg, err in show(msg, error: err) },
            refresh: { await refreshStatus() }
        )
    }

    @discardableResult
    func resume(_ queue: QueueInfo, retryFailed: Bool, only: String? = nil, confirmReviewRetry: Bool = false) async -> ActionResponse? {
        await recognitionStore.resume(
            queue,
            retryFailed: retryFailed,
            only: only,
            confirmReviewRetry: confirmReviewRetry,
            bridge: bridge,
            showToast: { msg, err in show(msg, error: err) },
            refresh: { await refreshStatus() }
        )
    }

    func loadInventory() async {
        await recognitionStore.loadInventory(bridge: bridge, personal: personal)
    }

    func scan(courseIDs: String? = nil) async {
        await recognitionStore.scan(
            courseIDs: courseIDs,
            bridge: bridge,
            personal: personal,
            showToast: { msg, err in show(msg, error: err) }
        )
    }

    func startRecognition(agyModel: String?) async {
        await recognitionStore.startRecognition(
            agyModel: agyModel,
            bridge: bridge,
            personal: personal,
            installerReady: installer.ready,
            onNeedSetup: { showReader(); showSetup = true },
            onStarted: {
                await refreshStatus()
            },
            showToast: { msg, err in show(msg, error: err) }
        )
    }

    // MARK: notes actions

    func openExternalSummary(subId: String) async {
        await loadNotes(syncIfEmpty: false)
        guard let row = noteRows.first(where: { $0.isExternal && $0.subId == subId }) else { return }
        selectedNote = row
        showReader()
    }

    func clearNoteCache(_ id: NoteRow.ID? = nil) {
        notesStore.clearNoteCache(id)
    }

    func loadNotes(syncIfEmpty: Bool = true) async {
        await notesStore.loadNotes(
            syncIfEmpty: syncIfEmpty,
            bridge: bridge,
            personal: personal,
            isCurrentProject: { isCurrentProject($0) },
            showToast: { msg, err in show(msg, error: err) }
        )
    }

    func loadAnnotations() async {
        await notesStore.loadAnnotations(bridge: bridge, isCurrentProject: { isCurrentProject($0) })
    }

    func upsertAnnotation(_ raw: [String: Any]) async {
        await notesStore.upsertAnnotation(
            raw,
            bridge: bridge,
            isCurrentProject: { isCurrentProject($0) },
            showToast: { msg, err in show(msg, error: err) }
        )
    }

    func deleteAnnotation(id: String) async {
        await notesStore.deleteAnnotation(
            id: id,
            bridge: bridge,
            isCurrentProject: { isCurrentProject($0) },
            showToast: { msg, err in show(msg, error: err) }
        )
    }

    func annotations(for row: NoteRow) -> [NoteAnnotation] {
        notesStore.annotations(for: row)
    }

    func findRowForAnnotation(lectureKey: String, noteId: String) -> NoteRow? {
        notesStore.findRowForAnnotation(lectureKey: lectureKey, noteId: noteId)
    }

    func syncNotes(includeAnnotations: Bool = false, shareTitles: Bool = false, updateSharedTitles: Bool = false) async {
        await notesStore.syncNotes(
            includeAnnotations: includeAnnotations,
            shareTitles: shareTitles,
            updateSharedTitles: updateSharedTitles,
            bridge: bridge,
            personal: personal,
            isCurrentProject: { isCurrentProject($0) },
            showToast: { msg, err in show(msg, error: err) }
        )
    }

    func fetchNote(_ row: NoteRow) async throws -> Data {
        try await notesStore.fetchNote(row, bridge: bridge, isCurrentProject: { isCurrentProject($0) })
    }

    func fetchNoteDocument(_ row: NoteRow) async throws -> NoteDocument {
        try await notesStore.fetchNoteDocument(row, bridge: bridge, isCurrentProject: { isCurrentProject($0) })
    }

    func noteSearchIndex() async throws -> NoteSearchIndex {
        try await notesStore.noteSearchIndex(bridge: bridge, isCurrentProject: { isCurrentProject($0) })
    }

    func exportSelfTest(_ dir: URL) async {
        let rows = noteRows.filter { !$0.isLocal }
        guard let first = rows.first, let term = rows.map(\.term).max() else { return }
        do {
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try await exporter.export(try await fetchNote(first), to: dir.appending(path: "single.pdf"), transcript: true)
            let termRows = courseSequence.exportRows(rows.filter { $0.term == term })
            var items: [PDFExporter.Item] = []
            for r in termRows { items.append(.init(row: r, payload: try await fetchNote(r))) }
            _ = try await exporter.exportBatch(items, folder: nil, merged: dir.appending(path: "merged.pdf"), transcript: false) { _ in }
            try Data("ok \(termRows.count)".utf8).write(to: dir.appending(path: "done.txt"))
        } catch {
            try? Data("error \(error.localizedDescription)".utf8).write(to: dir.appending(path: "done.txt"))
        }
    }

    // MARK: sync, review, and remote actions

    func approve(control: String, summarySha: String, version: String?, notes: String) async -> Bool {
        await syncStore.approve(
            control: control,
            summarySha: summarySha,
            version: version,
            notes: notes,
            bridge: bridge,
            showToast: { msg, err in show(msg, error: err) },
            refreshPub: { await refreshPublication() }
        )
    }

    func unapprove(_ control: String) async {
        await syncStore.unapprove(
            control,
            bridge: bridge,
            showToast: { msg, err in show(msg, error: err) },
            loadNotes: { await loadNotes() }
        )
    }

    func reprocess(_ control: String, version: String, variant: String?, stage: String) async {
        await syncStore.reprocess(
            control,
            version: version,
            variant: variant,
            stage: stage,
            bridge: bridge,
            isCurrentProject: { isCurrentProject($0) },
            clearNoteCache: { clearNoteCache() },
            loadNotes: { await loadNotes(syncIfEmpty: false) },
            refreshPub: { await refreshPublication() },
            showToast: { msg, err in show(msg, error: err) }
        )
    }

    func checkRemote() async {
        await syncStore.checkRemote(bridge: bridge, personal: personal)
    }

    func dryRun(control: String) async -> DryRunResult? {
        await syncStore.dryRun(control: control, bridge: bridge, showToast: { msg, err in show(msg, error: err) })
    }

    func compare(control: String) async -> CompareResult? {
        await syncStore.compare(control: control, bridge: bridge, showToast: { msg, err in show(msg, error: err) })
    }

    func keepRemote(control: String) async {
        await syncStore.keepRemote(
            control: control,
            bridge: bridge,
            personal: personal,
            showToast: { msg, err in show(msg, error: err) },
            loadNotes: { await loadNotes() }
        )
    }

    func refreshPublication() async {
        await syncStore.refreshPublication(
            bridge: bridge,
            personal: personal,
            isCurrentProject: { isCurrentProject($0) },
            syncNotes: { await syncNotes() },
            showToast: { msg, err in show(msg, error: err) }
        )
    }

    func pushMany(_ items: [BatchPushItem], email: Bool) async -> Bool {
        await syncStore.pushMany(
            items,
            email: email,
            bridge: bridge,
            showToast: { msg, err in show(msg, error: err) },
            refreshPub: { await refreshPublication() }
        )
    }

    func push(control: String, email: Bool, overwrite: String? = nil) async {
        await syncStore.push(
            control: control,
            email: email,
            overwrite: overwrite,
            bridge: bridge,
            showToast: { msg, err in show(msg, error: err) },
            refreshPub: { await refreshPublication() }
        )
    }

    // MARK: MCP actions

    func refreshMCPStatus() async {
        await mcpStore.refreshStatus(bridge: bridge)
    }

    func installMCP(agent: String? = nil, label: String? = nil) async {
        await mcpStore.install(agent: agent, label: label, bridge: bridge, showToast: { msg, err in show(msg, error: err) })
    }

    func uninstallMCP(agent: String? = nil, label: String? = nil) async {
        await mcpStore.uninstall(agent: agent, label: label, bridge: bridge, showToast: { msg, err in show(msg, error: err) })
    }
}
