import SwiftUI

/// Reference-equatable command target so `.focusedSceneValue` never churns SwiftUI focus state on re-render.
@MainActor
final class NoteSearchFocusTarget: Equatable {
    var action: (() -> Void)?
    nonisolated static func == (lhs: NoteSearchFocusTarget, rhs: NoteSearchFocusTarget) -> Bool { lhs === rhs }
    func invoke() { action?() }
}

private struct FocusNoteSearchKey: FocusedValueKey {
    typealias Value = NoteSearchFocusTarget
}

extension FocusedValues {
    var focusNoteSearch: NoteSearchFocusTarget? {
        get { self[FocusNoteSearchKey.self] }
        set { self[FocusNoteSearchKey.self] = newValue }
    }
}

struct NoteMeta: Sendable {
    var reviewVersion: String?
    var canReprocess = false
    var summarySha: String?
    var publishable = false
    var blockReason: String?
    var status: String?
    var approved = false
    var isLocal = false
    var control: String?

    init() {}
    init(_ o: [String: Any]) {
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

struct NotesScreen: View {
    @State private var profile: GitHubProfile?

    @Environment(AppModel.self) private var model
    let toolbarBridge: NotesToolbarBridge
    let isActive: Bool
    @AppStorage("readerScale") private var scale = 1.0
    @AppStorage("notesSidebarVisible") private var sidebarVisible = true
    @AppStorage("notesSidebarWidth") private var sidebarWidth = 224.0
    @State private var liveSidebarWidth: Double?
    @State private var dragStartWidth: Double?
    @State private var hoveringDivider = false
    @State private var tocToggleSignal = 0
    @State private var summaryToggleSignal = 0
    @State private var visibilityToggleSignal = 0
    @State private var summaryViewOpen = false
    @State private var annotationsHidden = false
    @State private var query = ""
    @FocusState private var searchFocused: Bool
    @State private var searchInCourse = false
    @State private var relatedPassages = false
    @State private var awaitingCatalog: UUID?
    @State private var semanticRevision = 0
    @State private var historyAnchor: NoteRow?
    @State private var searchResults: [NoteSearchResult] = []
    @State private var completedSearch: SearchKey?
    @State private var searchMessage: String?
    @State private var readerRequest: ReaderRequest?
    @State private var searchReturn: ReaderRequest?
    @State private var relatedLookupResponse: RelatedLookupResponse?
    @State private var relatedLookupTask: Task<Void, Never>?
    @State private var loadedDocument: NoteDocument?
    @State private var payloadVersion = 0
    @State private var loadedRequest: ReaderLoadKey?
    @State private var reloadRevision = 0
    @State private var loading = false
    @State private var loadError: String?
    @State private var report = RenderReport()
    @State private var showApproval = false
    @AppStorage("readerCourseOrder") private var courseOrderRaw = ""
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @AppStorage("noteTerm") private var chosenTerm = ""
    /// Courses the reader opened or closed by hand ("term|course" → open?), remembered across launches.
    @AppStorage("courseExpansion") private var expansionRaw = "{}"
    @State private var expandedMap: [String: Bool] = [:]
    @State private var expansionLoaded = false
    @State private var focusSearchTarget = NoteSearchFocusTarget()

    private struct SearchKey: Equatable {
        let query: String
        let courseID: String?
        let term: String?
        let revision: Int
        let semanticRevision: Int
        let related: Bool
        let before: String?
    }

    private struct ReaderLoadKey: Equatable {
        let row: NoteRow?
        let revision: Int
    }

    private struct CourseGroup: Identifiable {
        let key: String
        let title: String
        let courseID: String
        let count: Int
        let expanded: Bool
        let notes: [NoteRow]
        var id: String { key }
    }

    private var searchKey: SearchKey {
        let course = searchInCourse ? (historyAnchor ?? model.selectedNote) : nil
        return SearchKey(query: query.trimmingCharacters(in: .whitespacesAndNewlines),
                         courseID: course?.courseId, term: course?.term, revision: model.noteSearchRevision,
                         semanticRevision: semanticRevision, related: relatedPassages, before: historyAnchor?.date)
    }

    private var positionKey: String { ReaderPosition.storageKey(model.bridge?.projectRoot) }
    private var readerLoadKey: ReaderLoadKey { .init(row: model.selectedNote, revision: reloadRevision) }
    private var loadedNoteID: NoteRow.ID? { loadedRequest?.row?.id }
    private var meta: NoteMeta { loadedDocument?.meta ?? NoteMeta() }
    private var hasCurrentDocument: Bool { loadedDocument != nil && loadedRequest == readerLoadKey }

    private var canExportCurrent: Bool { !loading && hasCurrentDocument }

    private var adjacentNotes: (previous: NoteRow?, next: NoteRow?) {
        guard let current = model.selectedNote else { return (nil, nil) }
        var byLecture: [String: NoteRow] = [:]
        for row in model.noteRows where row.courseId == current.courseId && row.term == current.term {
            if byLecture[row.subId] == nil || !row.isLocal { byLecture[row.subId] = row }
        }
        byLecture[current.subId] = current
        let rows = byLecture.values.sorted {
            ($0.date, $0.archiveOrder ?? 0, $0.title, $0.subId) < ($1.date, $1.archiveOrder ?? 0, $1.title, $1.subId)
        }
        guard let index = rows.firstIndex(of: current) else { return (nil, nil) }
        return (index > 0 ? rows[index - 1] : nil,
                index + 1 < rows.count ? rows[index + 1] : nil)
    }

    private func syncToolbarBridge() {
        let canExport = canExportCurrent
        let canReturn = searchReturn != nil
        if toolbarBridge.canExportCurrent != canExport { toolbarBridge.canExportCurrent = canExport }
        if toolbarBridge.canReturnToReading != canReturn { toolbarBridge.canReturnToReading = canReturn }
        if toolbarBridge.summaryOpen != summaryViewOpen { toolbarBridge.summaryOpen = summaryViewOpen }
        if toolbarBridge.annotationsHidden != annotationsHidden { toolbarBridge.annotationsHidden = annotationsHidden }
        toolbarBridge.onExportPDF = { transcript in exportCurrent(transcript: transcript) }
        toolbarBridge.onExportMarkdown = { exportCurrentMarkdown() }
        toolbarBridge.onReturnToReading = { returnToReading() }
        toolbarBridge.onToggleToc = { tocToggleSignal += 1 }
        toolbarBridge.onToggleSummary = { summaryToggleSignal += 1 }
        toolbarBridge.onToggleAnnotationsVisible = { visibilityToggleSignal += 1 }
        focusSearchTarget.action = {
            if !sidebarVisible {
                sidebarVisible = true
                Task { @MainActor in searchFocused = true }
            } else {
                searchFocused = true
            }
        }
    }

    private var sidebarDivider: some View {
        Rectangle()
            .fill(Color(nsColor: .separatorColor))
            .frame(width: 1)
            .overlay {
                Color.clear
                    .frame(width: 7)
                    .contentShape(Rectangle())
                    .onHover { inside in
                        if inside && !hoveringDivider {
                            hoveringDivider = true
                            NSCursor.resizeLeftRight.push()
                        } else if !inside && hoveringDivider {
                            hoveringDivider = false
                            NSCursor.pop()
                        }
                    }
                    .gesture(
                        DragGesture(minimumDistance: 1, coordinateSpace: .global)
                            .onChanged { value in
                                if dragStartWidth == nil { dragStartWidth = liveSidebarWidth ?? sidebarWidth }
                                let base = dragStartWidth ?? sidebarWidth
                                liveSidebarWidth = min(280, max(200, base + value.translation.width))
                            }
                            .onEnded { _ in
                                if let w = liveSidebarWidth {
                                    sidebarWidth = w
                                    liveSidebarWidth = nil
                                }
                                dragStartWidth = nil
                            }
                    )
            }
    }

    private func navigate(_ direction: ReaderDirection) {
        guard canExportCurrent, model.exporting == nil else { return }
        let notes = adjacentNotes
        if let target = direction == .previous ? notes.previous : notes.next { model.selectedNote = target }
    }

    var body: some View {
        @Bindable var model = model
        let width = min(280, max(200, liveSidebarWidth ?? sidebarWidth))
        HStack(spacing: 0) {
            HStack(spacing: 0) {
                VStack(spacing: 0) {
                    sidebarHeader
                    list.clipped()
                    SidebarAccount(profile: profile, personal: model.personal)
                }
                .frame(width: width)
                .background(AppTheme.sidebarBackground)
                sidebarDivider
            }
            .frame(width: sidebarVisible ? width + 1 : 0, alignment: .trailing)
            .clipped()
            .allowsHitTesting(sidebarVisible)
            .accessibilityHidden(!sidebarVisible)
            reader
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .animation(reduceMotion ? nil : .easeInOut(duration: 0.23), value: sidebarVisible)
        .onChange(of: sidebarVisible) { _, visible in
            if !visible {
                searchFocused = false
                if hoveringDivider { NSCursor.pop(); hoveringDivider = false }
            }
        }
        .navigationTitle("")
        .task(id: model.bridge?.projectRoot) {
            relatedLookupTask?.cancel()
            relatedLookupTask = nil
            relatedLookupResponse = nil
            searchReturn = nil
            readerRequest = nil
            profile = nil
            guard let bridge = model.bridge, !bridge.personal else { return }
            let account = try? await bridge.run(["github-profile"], as: GitHubProfile.self, timeout: 9)
            if !Task.isCancelled { profile = account }
        }
        .focusedSceneValue(\.focusNoteSearch, isActive ? focusSearchTarget : nil)
        .onAppear {
            loadExpansionIfNeeded()
            syncToolbarBridge()
            openLastNote()
        }
        .onChange(of: isActive) { _, active in
            if !active && hoveringDivider { NSCursor.pop(); hoveringDivider = false }
            if active { syncToolbarBridge() }
        }
        .onChange(of: canExportCurrent) { _, _ in syncToolbarBridge() }
        .onChange(of: loadedNoteID) { _, _ in syncToolbarBridge() }
        .onChange(of: payloadVersion) { _, _ in syncToolbarBridge() }
        .onChange(of: searchReturn?.id) { _, _ in syncToolbarBridge() }
        .onDisappear {
            relatedLookupTask?.cancel()
            relatedLookupTask = nil
            if hoveringDivider { NSCursor.pop(); hoveringDivider = false }
            focusSearchTarget.action = nil
            toolbarBridge.canExportCurrent = false
            toolbarBridge.canReturnToReading = false
            toolbarBridge.showTocButton = false
            toolbarBridge.tocOpen = false
            toolbarBridge.onExportPDF = nil
            toolbarBridge.onExportMarkdown = nil
            toolbarBridge.onReturnToReading = nil
            toolbarBridge.onToggleToc = nil
        }
        .sheet(isPresented: $model.showBatchExport) { BatchExportSheet() }
        .sheet(isPresented: $model.showBatchMarkdownExport) { BatchMarkdownExportSheet() }
        .onChange(of: model.reviewRevision) { _, _ in
            if let row = model.selectedNote, row.isLocal { reloadNote(row) }
        }
        .sheet(isPresented: $showApproval) {
            if let row = model.selectedNote, let control = row.control, let sha = meta.summarySha {
                ApprovalSheet(row: row, control: control, summarySha: sha, version: meta.reviewVersion, report: report) {
                    reloadNote(row)
                    Task { await model.loadNotes() }
                }
            }
        }
        .onChange(of: query) { _, value in if value.isEmpty { historyAnchor = nil } }
        .task(id: searchKey) { await search(searchKey) }
        .onReceive(NotificationCenter.default.publisher(for: SemanticReader.finished)) { event in
            guard let id = event.object as? UUID, id == awaitingCatalog else { return }
            awaitingCatalog = nil
            if event.userInfo?["ready"] as? Bool == true { semanticRevision += 1 }
            else { searchMessage = "语义索引不可用，已保留关键词结果" }
        }
        .task(id: readerLoadKey) { [request = readerLoadKey] in await load(request) }
        .onChange(of: model.selectedNote) { _, row in
            relatedLookupTask?.cancel()
            relatedLookupTask = nil
            relatedLookupResponse = nil
            guard let row else { return }
            if !row.isLocal { chosenTerm = row.termLabel }
            UserDefaults.standard.set(row.id, forKey: positionKey + ".lastNote")
            // Opening a note (e.g. from 待处理) reveals it once; a later manual collapse is kept.
            if !row.isLocal {
                setCourseExpanded(true, key: row.termLabel + "|" + row.courseTitle)
            }
        }
        .onChange(of: model.noteRows.count) { _, _ in
            openLastNote()
        }
    }

    // MARK: list

    private func openLastNote() {
        guard model.selectedNote == nil else { return }
        let last = UserDefaults.standard.string(forKey: positionKey + ".lastNote")
        model.selectedNote = model.noteRows.first { $0.id == last } ?? model.noteRows.first { !$0.isLocal }
    }

    private func semanticScores(_ query: String, index: NoteSearchIndex) async -> [Float] {
        guard let bridge = model.bridge, model.activeLecture == nil,
              model.currentQueue?.coordinatorAlive != true else { return [] }
        return await SemanticReader.shared.scores(for: query, index: index, rows: model.noteRows, bridge: bridge)
    }

    private func search(_ key: SearchKey) async {
        awaitingCatalog = nil
        guard !key.query.isEmpty else { return }
        do {
            try await Task.sleep(for: .milliseconds(220))
            let index = try await model.noteSearchIndex()
            guard !Task.isCancelled, key == searchKey else { return }
            let rows = searchRows(key)
            let literal = await Task.detached(priority: .userInitiated) {
                key.related ? [] : index.search(key.query, rows: rows)
            }.value
            guard !Task.isCancelled, key == searchKey else { return }
            var messages: [String] = []
            var matches = literal
            if key.related || (literal.isEmpty && key.query.count >= 2) {
                let scores = await semanticScores(key.query, index: index)
                guard !Task.isCancelled, key == searchKey else { return }
                if scores.isEmpty && SemanticReader.shared.isBuilding(index.catalogID) {
                    awaitingCatalog = index.catalogID
                    messages.append("正在准备语义索引，完成后自动补充结果")
                }
                matches = await Task.detached(priority: .userInitiated) {
                    index.related(key.query, rows: rows, similarities: scores)
                }.value
                guard !Task.isCancelled, key == searchKey else { return }
                if !key.related && !matches.isEmpty { messages.append("未找到原文，显示相关段落") }
            }
            searchResults = matches
            if let correction = matches.compactMap(\.correction).first { messages.append("相关概念 · " + correction) }
            if index.omitted > 0 { messages.append("部分笔记正文暂时无法读取") }
            searchMessage = messages.isEmpty ? nil : messages.joined(separator: " · ")
            completedSearch = key
        } catch {
            guard !Task.isCancelled, key == searchKey else { return }
            searchResults = searchRows(key).filter { NoteSearchIndex.metadataMatches($0, query: key.query) }
                .map { NoteSearchResult(row: $0, heading: nil, excerpt: nil) }
            searchMessage = "暂时无法搜索正文，仅列出标题匹配"
            completedSearch = key
        }
    }

    private func searchRows(_ key: SearchKey) -> [NoteRow] {
        model.noteRows.filter { row in
            guard key.courseID == nil || (row.courseId == key.courseID && row.term == key.term) else { return false }
            guard let before = key.before else { return true }
            return !row.date.isEmpty && row.date < before
        }
    }

    private func open(_ result: NoteSearchResult) {
        if let current = model.selectedNote, searchReturn == nil {
            searchReturn = ReaderRequest(noteID: current.id,
                                         position: ReaderPosition.load(current.id, key: positionKey))
        }
        readerRequest = result.excerpt.map { _ in
            ReaderRequest(noteID: result.row.id, query: result.anchor ?? searchKey.query, heading: result.heading)
        }
        model.selectedNote = result.row
    }

    private func returnToReading() {
        guard let target = searchReturn else { return }
        searchReturn = nil
        guard let row = model.noteRows.first(where: { $0.id == target.noteID }) else { return }
        query = ""
        readerRequest = target
        model.selectedNote = row
    }

    private func handleLookupRelated(_ request: RelatedLookupRequest) {
        relatedLookupTask?.cancel()
        let workspace = model.bridge?.projectRoot
        let expectedNote = model.selectedNote
        guard let expectedNote, expectedNote.id == request.sourceNoteId else { return }
        let rowsSnapshot = model.noteRows
        let lookupRevision = model.noteSearchRevision
        relatedLookupTask = Task {
            do {
                var items: [RelatedNoteItem] = []
                if !request.annotationsOnly {
                    let index = try await model.noteSearchIndex()
                    guard !Task.isCancelled, model.bridge?.projectRoot == workspace else { return }
                    let scores = await semanticScores(request.query, index: index)
                    guard !Task.isCancelled else { return }
                    items = await Task.detached(priority: .userInitiated) {
                        index.lookupRelated(request, rows: rowsSnapshot, sourceRow: expectedNote, similarities: scores)
                    }.value
                }
                var marks = request.annotationIds.compactMap { id in model.annotations.first { $0.id == id } }
                if !Task.isCancelled, let bridge = model.bridge, bridge.projectRoot == workspace,
                   model.activeLecture == nil, model.currentQueue?.coordinatorAlive != true {
                    let ranker = RelatedReranker.shared
                    items = await ranker.rank(items, query: request.query, bridge: bridge) { $0.rankText }
                    marks = await ranker.rank(marks, query: request.query, bridge: bridge) { mark in
                        let fields = [mark.heading, mark.note, mark.formulaTex, mark.quote, mark.labels?.joined(separator: " ")]
                        return String(fields.compactMap { $0 }.joined(separator: " ").prefix(4096))
                    }
                }
                guard !Task.isCancelled,
                      model.bridge?.projectRoot == workspace,
                      model.selectedNote?.id == expectedNote.id else { return }
                guard model.noteSearchRevision == lookupRevision else { throw CancellationError() }
                relatedLookupResponse = RelatedLookupResponse(
                    token: UUID(),
                    requestId: request.requestId,
                    sourceNoteId: request.sourceNoteId,
                    ok: true,
                    message: nil,
                    notes: items, annotationIds: marks.map(\.id)
                )
            } catch {
                guard !Task.isCancelled,
                      model.bridge?.projectRoot == workspace,
                      model.selectedNote?.id == expectedNote.id else { return }
                relatedLookupResponse = RelatedLookupResponse(
                    token: UUID(),
                    requestId: request.requestId,
                    sourceNoteId: request.sourceNoteId,
                    ok: false,
                    message: "暂时无法检索相关笔记",
                    notes: []
                )
            }
        }
    }

    private func handleOpenRelatedTarget(noteId: String, heading: String?, anchor: String?, returnPosition: ReaderPosition?) {
        let localID = NoteRow.readerID(noteId)
        guard let target = model.noteRows.first(where: { $0.id == localID })
            ?? (localID.hasPrefix("l") && !localID.contains(":") ? model.noteRows.first(where: { $0.id == "d" + localID.dropFirst() }) : nil) else {
            model.show("未在本机库中找到对应笔记", error: true)
            return
        }
        if let current = model.selectedNote, searchReturn == nil {
            searchReturn = ReaderRequest(noteID: current.id,
                                         position: returnPosition ?? ReaderPosition.load(current.id, key: positionKey))
        }
        summaryViewOpen = false
        syncToolbarBridge()
        if !target.termLabel.isEmpty { chosenTerm = target.termLabel }
        readerRequest = ReaderRequest(noteID: target.id, query: anchor, heading: heading)
        model.selectedNote = target
    }

    /// Term labels newest first (pre-sorted in AppModel).
    private var termLabels: [String] { model.termLabels }
    /// The chosen term, defaulting to the newest (current) one.
    private var activeTerm: String { termLabels.contains(chosenTerm) ? chosenTerm : (termLabels.first ?? "") }

    private var list: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 2) {
                if !searchKey.query.isEmpty {
                    searchList
                } else {
                    courseList
                }
            }
            .padding(.horizontal, 10)
            .padding(.top, 2)
            .padding(.bottom, 16)
        }
        .overlay {
            if model.notes == nil || (model.syncing && model.noteRows.isEmpty) { ProgressView() }
        }
    }

    @ViewBuilder private var courseList: some View {
        let local = model.noteRows.filter(\.isLocal)
        if !local.isEmpty {
            Text(model.personal ? "个人笔记" : "本机新结果")
                .font(.caption.weight(.semibold))
                .foregroundStyle(.secondary)
                .padding(.horizontal, 8)
                .padding(.top, 4)
                .padding(.bottom, 2)
            ForEach(local) { row in
                SidebarNoteButton(row: row, showCourse: true, selected: model.selectedNote == row, accent: model.accent) {
                    model.selectedNote = row
                }
            }
            Spacer().frame(height: 10)
        }
        let groups = courseGroups
        ForEach(Array(groups.enumerated()), id: \.element.id) { index, group in
            VStack(alignment: .leading, spacing: 2) {
                SidebarCourseHeading(title: group.title, courseID: group.courseID,
                                     count: group.count, expanded: group.expanded, key: group.key) {
                    var transaction = Transaction()
                    transaction.disablesAnimations = true
                    withTransaction(transaction) { setCourseExpanded(!group.expanded, key: group.key) }
                } insert: { source, before in
                    guard let order = CourseOrder.moving(source, to: group.key, before: before,
                                                         in: groups.map(\.key)) else { return false }
                    withAnimation(reduceMotion ? nil : .easeOut(duration: 0.18)) { saveCourseOrder(order) }
                    return true
                }
                .help("单击展开或收起，按住拖到课程上半部或下半部排序")
                .contextMenu {
                    Button("上移") { moveCourse(groups, index, -1) }.disabled(index == 0)
                    Button("下移") { moveCourse(groups, index, 1) }.disabled(index + 1 == groups.count)
                    Divider()
                    Button("恢复本学期默认顺序") { saveCourseOrder([]) }
                }
                if group.expanded {
                    VStack(alignment: .leading, spacing: 1.5) {
                        ForEach(group.notes) { row in
                            SidebarNoteButton(row: row, showCourse: false, selected: model.selectedNote == row, accent: model.accent) {
                                model.selectedNote = row
                            }
                        }
                    }
                    .padding(.leading, 16)
                    .overlay(alignment: .leading) {
                        Rectangle()
                            .fill(AppTheme.guideLine)
                            .frame(width: 1)
                            .padding(.leading, 12)
                            .padding(.vertical, 4)
                    }
                }
            }
            .padding(.top, index == 0 ? 0 : 10)
        }
    }

    private var sidebarHeader: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("iCourseNotes")
                .font(.system(size: 18, weight: .bold))
                .tracking(-0.5)
                .padding(.vertical, 4)
            if searchKey.query.isEmpty { termMenu }
            HStack(spacing: 6) {
                Image(systemName: "magnifyingglass").foregroundStyle(.secondary).accessibilityHidden(true)
                TextField("搜索笔记、课程或日期", text: $query)
                    .textFieldStyle(.plain)
                    .focused($searchFocused)
                    .onExitCommand {
                        if query.isEmpty { searchFocused = false } else { query = "" }
                    }
                if !query.isEmpty {
                    Button {
                        query = ""
                        searchFocused = true
                    } label: {
                        Image(systemName: "xmark.circle.fill")
                            .foregroundStyle(.secondary)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("清除搜索")
                }
            }
            .font(.callout)
            .padding(.horizontal, 9).padding(.vertical, 6)
            .background(AppTheme.paperBackground, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .strokeBorder(searchFocused ? AppTheme.accent(for: model.accent) : AppTheme.cardBorder,
                                  lineWidth: searchFocused ? 1.5 : 0.8)
                    .allowsHitTesting(false)
            }
            .overlay {
                if searchFocused {
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .stroke(AppTheme.accentSoft(for: model.accent), lineWidth: 2.5)
                        .padding(-1.5)
                        .allowsHitTesting(false)
                }
            }
            if !searchKey.query.isEmpty {
                Picker("匹配方式", selection: $relatedPassages) {
                    Text("综合搜索").tag(false)
                    Text("相关段落").tag(true)
                }
                .pickerStyle(.segmented).labelsHidden()
                Picker("搜索范围", selection: $searchInCourse) {
                    Text("全部笔记").tag(false)
                    if model.selectedNote != nil { Text("当前课程").tag(true) }
                }
                .pickerStyle(.segmented).labelsHidden()
                .onChange(of: searchInCourse) { _, _ in historyAnchor = nil }
                if searchInCourse, let row = historyAnchor ?? model.selectedNote, !row.date.isEmpty {
                    Toggle("仅看 " + row.date + " 之前", isOn: Binding(
                        get: { historyAnchor != nil },
                        set: { historyAnchor = $0 ? row : nil }))
                    .toggleStyle(.checkbox).font(.caption)
                }
            }
        }
        .padding(.horizontal, 12).padding(.vertical, 10)
    }

    private var termMenu: some View {
        Menu {
            Picker("学期", selection: $chosenTerm) {
                ForEach(termLabels, id: \.self) { t in
                    Text(t == termLabels.first ? "\(t)（本学期）" : t).tag(t)
                }
            }
            .pickerStyle(.inline)
        } label: {
            HStack(spacing: 4) {
                Text(activeTerm.isEmpty ? "学期" : activeTerm)
                Image(systemName: "chevron.down").font(.system(size: 8, weight: .semibold))
            }
            .font(.caption.weight(.medium)).foregroundStyle(.secondary)
        }
        .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden)
        .help("切换学期")
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder private var searchList: some View {
        if completedSearch != searchKey {
            HStack { ProgressView().controlSize(.small); Text("正在搜索笔记…") }
                .foregroundStyle(.secondary)
                .padding(.horizontal, 8).padding(.vertical, 6)
        } else {
            if let searchMessage {
                Text(searchMessage).font(.caption).foregroundStyle(.secondary)
                    .padding(.horizontal, 8).padding(.vertical, 4)
            }
            if searchResults.isEmpty {
                Text("没有匹配的笔记").foregroundStyle(.secondary)
                    .padding(.horizontal, 8).padding(.vertical, 6)
            }
            ForEach(searchResults) { result in
                SidebarSearchRow(result: result, query: searchKey.query, selected: model.selectedNote == result.row, accent: model.accent) {
                    open(result)
                }
            }
        }
    }

    private var courseOrderScope: String { positionKey + "|" + activeTerm }

    private func saveCourseOrder(_ ids: [String]) {
        var order = CourseOrder(courseOrderRaw)
        courseOrderRaw = order.save(ids, scope: courseOrderScope)
    }

    private func moveCourse(_ groups: [CourseGroup], _ index: Int, _ offset: Int) {
        guard groups.indices.contains(index + offset) else { return }
        var ids = groups.map(\.key)
        ids.swapAt(index, index + offset)
        saveCourseOrder(ids)
    }

    private var courseGroups: [CourseGroup] {
        let term = activeTerm
        let rows = model.noteRows.filter { !$0.isLocal && $0.termLabel == term }
            .sorted { $0.term == $1.term ? $0.date > $1.date : $0.term > $1.term }
        var courses: [String] = []
        var byCourse: [String: [NoteRow]] = [:]
        for row in rows {
            if byCourse[row.courseTitle] == nil { courses.append(row.courseTitle) }
            byCourse[row.courseTitle, default: []].append(row)
        }

        let state = expansionState
        let selectedCourse = model.selectedNote.map { $0.termLabel + "|" + $0.courseTitle }
        let groups = courses.compactMap { course -> CourseGroup? in
            guard var items = byCourse[course], let first = items.first else { return nil }
            let key = term + "|" + course
            let expanded = state[key] ?? (key == selectedCourse)
            if items.allSatisfy(\.isArchive) { items.sort { ($0.archiveOrder ?? 0) < ($1.archiveOrder ?? 0) } }
            return CourseGroup(key: key, title: course, courseID: first.courseId,
                               count: items.count, expanded: expanded, notes: items)
        }
        return CourseOrder(courseOrderRaw).sorted(groups, scope: courseOrderScope, id: \.key)
    }

    private func loadExpansionIfNeeded() {
        guard !expansionLoaded else { return }
        expansionLoaded = true
        expandedMap = (try? JSONDecoder().decode([String: Bool].self, from: Data(expansionRaw.utf8))) ?? [:]
    }

    private func setCourseExpanded(_ expanded: Bool, key: String) {
        loadExpansionIfNeeded()
        guard expandedMap[key] != expanded else { return }
        expandedMap[key] = expanded
        expansionRaw = (try? String(data: JSONEncoder().encode(expandedMap), encoding: .utf8)) ?? "{}"
    }

    private var expansionState: [String: Bool] {
        expansionLoaded ? expandedMap : ((try? JSONDecoder().decode([String: Bool].self, from: Data(expansionRaw.utf8))) ?? [:])
    }

    // MARK: reader

    private var reader: some View {
        let adjacent = adjacentNotes
        let visible = hasCurrentDocument || summaryViewOpen
        let annsJSON = NoteAnnotation.encodeSnakeCase(model.annotations)
        return VStack(spacing: 0) {
            if !model.personal, meta.isLocal, meta.control != nil, canExportCurrent, !summaryViewOpen { reviewBanner }
            ZStack {
                AppTheme.paperBackground
                NoteWebView(payload: loadedDocument?.payload, payloadVersion: payloadVersion,
                            noteID: loadedNoteID,
                            positionKey: positionKey, request: readerRequest, scale: scale,
                            accent: model.accent.rawValue,
                            isActive: isActive && visible,
                            tocToggleSignal: tocToggleSignal,
                            summaryToggleSignal: summaryToggleSignal,
                            visibilityToggleSignal: visibilityToggleSignal,
                            annotationsJSON: annsJSON,
                            annotationsVersion: model.annotationsVersion,
                            relatedLookupResponse: relatedLookupResponse,
                            summaryCourseHint: nil,
                            neighbors: ReaderNeighbors(previous: readerLabel(adjacent.previous),
                                                       next: readerLabel(adjacent.next)),
                            report: $report, onNavigate: navigate,
                            onTocDrawerChange: { active, open in
                                if toolbarBridge.showTocButton != active { toolbarBridge.showTocButton = active }
                                if toolbarBridge.tocOpen != open { toolbarBridge.tocOpen = open }
                            },
                            onAnnotationUpsert: { raw in
                                Task { await model.upsertAnnotation(raw) }
                            },
                            onAnnotationDelete: { id in
                                Task { await model.deleteAnnotation(id: id) }
                            },
                            onOpenAnnotationTarget: { annId, lectureKey, noteId, heading, quote, returnPos in
                                guard let target = model.findRowForAnnotation(lectureKey: lectureKey, noteId: noteId) else {
                                    model.show("未在本机库中找到对应课次笔记", error: true)
                                    return
                                }
                                if let current = model.selectedNote, searchReturn == nil {
                                    searchReturn = ReaderRequest(noteID: current.id,
                                        position: returnPos ?? ReaderPosition.load(current.id, key: positionKey))
                                }
                                summaryViewOpen = false
                                syncToolbarBridge()
                                if !target.termLabel.isEmpty { chosenTerm = target.termLabel }
                                readerRequest = ReaderRequest(noteID: target.id, query: quote, heading: heading, annotationId: annId)
                                model.selectedNote = target
                            },
                            onLookupRelated: { request in
                                handleLookupRelated(request)
                            },
                            onOpenRelatedTarget: { noteId, heading, anchor, returnPos in
                                handleOpenRelatedTarget(noteId: noteId, heading: heading, anchor: anchor, returnPosition: returnPos)
                            },
                            onSummaryViewChange: { open in
                                if summaryViewOpen != open {
                                    summaryViewOpen = open
                                    syncToolbarBridge()
                                }
                            },
                            onAnnotationsVisibilityChange: { hidden in
                                if annotationsHidden != hidden {
                                    annotationsHidden = hidden
                                    syncToolbarBridge()
                                }
                            },
                            onExportAnnotationSummary: { format, title, itemsJSON in
                                let decoder = JSONDecoder()
                                decoder.keyDecodingStrategy = .convertFromSnakeCase
                                let subset = (try? decoder.decode([NoteAnnotation].self, from: Data(itemsJSON.utf8)))
                                Task {
                                    await model.exportAnnotationsChecklist(format: format, title: title, subset: subset, rawItemsJSON: itemsJSON)
                                }
                            })
                    // Keep the rendered document available while the next read is in flight.
                    .opacity(visible ? 1 : 0)
                    .allowsHitTesting(visible)
                    .accessibilityHidden(!visible)
                if loading { ProgressView().controlSize(.large) }
                if let loadError {
                    EmptyState(icon: "exclamationmark.triangle", title: "无法读取笔记", message: loadError)
                        .background(AppTheme.paperBackground)
                }
            }
        }
    }

    private func readerLabel(_ row: NoteRow?) -> String? {
        guard let row else { return nil }
        return [shortDate(row.date), sessionLabel(row.title, date: row.date)]
            .filter { !$0.isEmpty }.joined(separator: "　")
    }

    private var reviewBanner: some View {
        HStack(spacing: 12) {
            Image(systemName: meta.approved ? "checkmark.seal.fill" : "eye")
                .font(.title3).foregroundStyle(meta.approved ? Color.green : Color.accentColor)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 1) {
                Text(meta.approved ? "已审核通过，等待推送" : meta.publishable ? "本机新结果 · 读完后请审核" : (meta.blockReason ?? Labels.status(meta.status)))
                    .font(.callout.weight(.semibold))
                Text(meta.approved ? "在“同步”页推送到 GitHub data" : meta.publishable ? "审核只记录在本机，推送前不会离开这台电脑" : "")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            if report.katexErrors > 0 {
                Label("\(report.katexErrors) 处公式无法渲染", systemImage: "exclamationmark.triangle.fill").font(.caption).foregroundStyle(.orange)
            }
            if report.unformattedMath {
                Label("检测到未排版的数学表达式", systemImage: "exclamationmark.triangle.fill").font(.caption).foregroundStyle(.orange)
            }
            if meta.approved {
                Button("撤回审核") {
                    guard let row = model.selectedNote, let control = meta.control else { return }
                    Task {
                        await model.unapprove(control)
                        reloadNote(row)
                    }
                }
                Button("去同步") { model.section = .sync }.buttonStyle(.borderedProminent)
            } else if meta.publishable {
                if meta.canReprocess, let control = meta.control, let version = meta.reviewVersion {
                    if model.reprocessing == control {
                        ProgressView().controlSize(.small)
                        Text("正在处理…").foregroundStyle(.secondary)
                    } else {
                        ReprocessMenu(control: control, version: version).id(control + version)
                    }
                }
                Button("审核通过…") { showApproval = true }.buttonStyle(.borderedProminent)
                    .disabled(model.reprocessing != nil)
            }
        }
        .padding(.horizontal, 18).padding(.vertical, 10)
        .background(.bar)
        .overlay(alignment: .bottom) { Divider() }
    }

    private func exportCurrent(transcript: Bool) {
        guard canExportCurrent, let row = model.selectedNote, let payload = loadedDocument?.payload else { return }
        Task { await model.exportCurrent(row, payload: payload, transcript: transcript) }
    }

    private func exportCurrentMarkdown() {
        guard canExportCurrent, let row = model.selectedNote, let payload = loadedDocument?.payload else { return }
        Task { await model.exportCurrentMarkdown(row, payload: payload) }
    }

    private func reloadNote(_ row: NoteRow) {
        model.clearNoteCache(row.id)
        if model.selectedNote?.id == row.id { reloadRevision &+= 1 }
    }

    private func load(_ request: ReaderLoadKey) async {
        guard !Task.isCancelled, request == readerLoadKey else { return }
        loadError = nil
        guard let row = request.row else {
            loadedDocument = nil
            loadedRequest = nil
            loading = false
            return
        }
        if loadedRequest == request, loadedDocument != nil {
            loading = false
            return
        }
        loading = true
        defer { if !Task.isCancelled, request == readerLoadKey { loading = false } }
        do {
            let document = try await model.fetchNoteDocument(row)
            guard !Task.isCancelled, request == readerLoadKey else { return }
            if loadedDocument?.id != document.id {
                loadedDocument = document
                payloadVersion &+= 1
            }
            loadedRequest = request
        } catch {
            guard !Task.isCancelled, request == readerLoadKey else { return }
            loadError = error.localizedDescription
        }
    }
}

private struct SidebarCourseHeading: View {
    let title: String
    let courseID: String
    let count: Int
    let expanded: Bool
    let key: String
    let toggle: () -> Void
    let insert: (String, Bool) -> Bool
    @State private var lifted = false
    @State private var insertBefore: Bool?
    @State private var hovered = false

    var body: some View {
        Button(action: toggle) {
            HStack(spacing: 6) {
                Image(systemName: expanded ? "chevron.down" : "chevron.right")
                    .font(.system(size: 9, weight: .semibold)).foregroundStyle(.secondary)
                    .frame(width: 12).accessibilityHidden(true)
                Circle().fill(courseTint(courseID)).frame(width: 6, height: 6).accessibilityHidden(true)
                Text(title).font(.system(size: 13, weight: .medium)).lineLimit(1)
                Spacer(minLength: 0)
                Text("\(count)").font(.caption).foregroundStyle(.tertiary).monospacedDigit()
            }
            .padding(.horizontal, 6).padding(.vertical, 5)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(hovered ? AppTheme.hoverFill : Color.clear,
                        in: RoundedRectangle(cornerRadius: 7, style: .continuous))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovered = $0 }
        .background(lifted ? AppTheme.paperBackground : .clear, in: RoundedRectangle(cornerRadius: 7))
        .shadow(color: .black.opacity(lifted ? 0.16 : 0), radius: 4, y: 2)
        .overlay {
            CourseDragHandle(key: key, title: title, click: toggle, lift: { lifted = $0 },
                             indicate: { insertBefore = $0 }, insert: insert)
        }
        .overlay(alignment: insertBefore == true ? .top : .bottom) {
            if insertBefore != nil {
                Capsule().fill(Color.accentColor).frame(height: 2).allowsHitTesting(false)
            }
        }
        .accessibilityLabel("\(title)，\(count) 堂笔记")
        .accessibilityValue(expanded ? "已展开" : "已收起")
    }
}

private struct SidebarNoteButton: View {
    let row: NoteRow
    var showCourse = false
    let selected: Bool
    let accent: AppAccent
    let action: () -> Void
    @State private var hovered = false

    var body: some View {
        Button(action: action) {
            NoteListRow(row: row, showCourse: showCourse, selected: selected, accent: accent)
                .padding(.leading, 10)
                .padding(.trailing, 8)
                .padding(.vertical, 5)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(selected ? AppTheme.accentSoft(for: accent) : (hovered ? AppTheme.hoverFill : Color.clear),
                            in: RoundedRectangle(cornerRadius: 7, style: .continuous))
                .overlay(alignment: .leading) {
                    if selected {
                        RoundedRectangle(cornerRadius: 1.5, style: .continuous)
                            .fill(AppTheme.accent(for: accent))
                            .frame(width: 2.5)
                            .padding(.vertical, 5)
                            .padding(.leading, 2)
                    }
                }
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovered = $0 }
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}

private struct SidebarSearchRow: View {
    let result: NoteSearchResult
    let query: String
    let selected: Bool
    let accent: AppAccent
    let action: () -> Void
    @State private var hovered = false

    var body: some View {
        Button(action: action) {
            VStack(alignment: .leading, spacing: 3) {
                Text(result.row.courseTitle)
                    .font(.callout.weight(selected ? .semibold : .medium))
                    .foregroundStyle(selected ? AppTheme.accent(for: accent) : Color.primary)
                    .lineLimit(1)
                Text([shortDate(result.row.date), result.heading ?? sessionLabel(result.row.title, date: result.row.date)]
                    .filter { !$0.isEmpty }.joined(separator: " · "))
                    .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                if let excerpt = result.excerpt { SearchExcerpt(text: excerpt, query: query) }
            }
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 10).padding(.vertical, 6)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(selected ? AppTheme.accentSoft(for: accent) : (hovered ? AppTheme.hoverFill : Color.clear),
                        in: RoundedRectangle(cornerRadius: 7, style: .continuous))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovered = $0 }
    }
}

struct NoteListRow: View {
    @Environment(AppModel.self) private var model
    let row: NoteRow
    var showCourse = true
    var selected = false
    var accent: AppAccent = .clay
    var body: some View {
        let accentColor = AppTheme.accent(for: accent)
        if row.isArchive && row.date.isEmpty {
            VStack(alignment: .leading, spacing: 2) {
                if showCourse { Text(row.courseTitle).font(.caption).foregroundStyle(.secondary) }
                Text(row.title)
                    .font(.system(size: 12.5, weight: selected ? .semibold : .regular))
                    .foregroundStyle(selected ? accentColor : Color.primary)
                    .lineLimit(2)
            }
            .padding(.vertical, 1)
        } else if showCourse {
            VStack(alignment: .leading, spacing: 1) {
                HStack(spacing: 6) {
                    Circle().fill(courseTint(row.courseId)).frame(width: 5, height: 5)
                    Text(row.courseTitle)
                        .font(.system(size: 13, weight: selected ? .semibold : .regular))
                        .foregroundStyle(selected ? accentColor : Color.primary)
                        .lineLimit(1)
                    Spacer(minLength: 0)
                    badge
                }
                Text("\(shortDate(row.date)) \(weekday(row.date)) · \(sessionLabel(row.title, date: row.date))")
                    .font(.caption)
                    .foregroundStyle(selected ? accentColor.opacity(0.78) : Color.secondary)
                    .lineLimit(1)
                    .padding(.leading, 11)
            }
            .padding(.vertical, 1)
        } else {
            HStack(spacing: 6) {
                Text(shortDate(row.date))
                    .font(.system(size: 12.5, weight: selected ? .semibold : .regular))
                    .foregroundStyle(selected ? accentColor : Color.primary)
                    .monospacedDigit()
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
                    .frame(minWidth: 62, alignment: .leading)
                let session = sessionLabel(row.title, date: row.date)
                let scheduled = session.isEmpty || (session.hasPrefix("第") && session.hasSuffix("节"))
                if scheduled {
                    Text(weekday(row.date))
                        .font(.system(size: 11))
                        .foregroundStyle(selected ? accentColor.opacity(0.78) : Color.secondary)
                        .fixedSize()
                }
                Text(session)
                    .font(.system(size: scheduled ? 11 : 12))
                    .foregroundStyle(selected ? accentColor : Color.primary)
                    .lineLimit(1)
                    .help(session)
                Spacer(minLength: 0)
                badge
            }
        }
    }

    @ViewBuilder private var badge: some View {
        if row.isLocal && !model.personal {
            // Not yet in data: the one state in this list that needs the user.
            HStack(spacing: 4) {
                Circle().fill(Color.orange).frame(width: 6, height: 6)
                Text(row.approved ? "待推送" : "待审核").font(.caption2.weight(.medium))
            }
            .foregroundStyle(.orange)
        } else if row.isExternal {
            Image(systemName: "sparkles")
                .font(.system(size: 10, weight: .medium))
                .foregroundStyle(AppTheme.accent(for: accent).opacity(selected ? 0.95 : 0.72))
                .help("Gemini 外部成稿")
                .accessibilityLabel("外部成稿")
        }
    }
}

func courseTint(_ id: String) -> Color {
    let palette: [Color] = [
        Color(red: 0.36, green: 0.55, blue: 0.85), Color(red: 0.36, green: 0.68, blue: 0.62),
        Color(red: 0.84, green: 0.55, blue: 0.36), Color(red: 0.62, green: 0.50, blue: 0.82),
        Color(red: 0.80, green: 0.45, blue: 0.52), Color(red: 0.55, green: 0.66, blue: 0.40),
    ]
    return palette[(Int(id) ?? 0) % palette.count]
}

struct ApprovalSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let row: NoteRow
    let control: String
    let summarySha: String
    let version: String?
    let report: RenderReport
    let done: () -> Void

    @State private var notes = ""
    @State private var working = false

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            VStack(alignment: .leading, spacing: 4) {
                Text("审核通过").font(.title2.weight(.semibold))
                Text("\(row.courseTitle) · \(shortDate(row.date))").foregroundStyle(.secondary)
            }
            Text("确认已阅读这份笔记，并同意将它加入待推送列表。")
                .font(.callout).foregroundStyle(.secondary)
            TextField("备注（可选）", text: $notes, axis: .vertical).lineLimit(2...4).textFieldStyle(.roundedBorder)
            Text("审核绑定你刚读过的这份内容（\(summarySha.prefix(10))），并只保存在本机；推送在“同步”页单独进行。")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack {
                if report.katex > 0 { Text("\(report.katex) 处公式 · \(report.katexErrors) 处错误 · \(report.figures) 张图").font(.caption).foregroundStyle(.tertiary) }
                Spacer()
                Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("审核通过") {
                    working = true
                    Task {
                        if await model.approve(control: control, summarySha: summarySha, version: version, notes: notes) { done(); dismiss() }
                        working = false
                    }
                }
                .buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
                .disabled(working)
            }
        }
        .padding(24)
        .frame(width: 460)
    }
}
