import SwiftUI

struct NotesScreen: View {
    @AppStorage("questionWidth") private var questionWidth = 390.0
    @State private var dragWidth: Double?
    @State private var initialPanelWidth: CGFloat?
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
    @State private var completedSearch: NoteSearchKey?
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
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @AppStorage("noteTerm") private var chosenTerm = ""
    /// Courses the reader opened or closed by hand ("term|course" → open?), remembered across launches.
    @AppStorage("courseExpansion") private var expansionRaw = "{}"
    @State private var expandedMap: [String: Bool] = [:]
    @State private var expansionLoaded = false
    @State private var focusSearchTarget = NoteSearchFocusTarget()

    private var searchKey: NoteSearchKey {
        let course = searchInCourse ? (historyAnchor ?? model.selectedNote) : nil
        return NoteSearchKey(
            query: query.trimmingCharacters(in: .whitespacesAndNewlines),
            courseID: course?.courseId,
            term: course?.term,
            revision: model.noteSearchRevision,
            semanticRevision: semanticRevision,
            related: relatedPassages,
            before: historyAnchor?.date
        )
    }

    private var positionKey: String { ReaderPosition.storageKey(model.bridge?.projectRoot) }
    private var readerLoadKey: ReaderLoadKey { .init(row: model.selectedNote, revision: reloadRevision &+ model.handoutRevision) }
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
        return (index > 0 ? rows[index - 1] : nil, index + 1 < rows.count ? rows[index + 1] : nil)
    }

    private var readerLayout: some View {
        let width = min(280, max(200, liveSidebarWidth ?? sidebarWidth))
        return HStack(spacing: 0) {
            NotesSidebarView(
                profile: profile,
                chosenTerm: $chosenTerm,
                expansionRaw: $expansionRaw,
                expandedMap: $expandedMap,
                expansionLoaded: $expansionLoaded,
                query: $query,
                searchFocused: $searchFocused,
                searchInCourse: $searchInCourse,
                relatedPassages: $relatedPassages,
                historyAnchor: $historyAnchor,
                searchKey: searchKey,
                completedSearch: completedSearch,
                searchMessage: searchMessage,
                searchResults: searchResults,
                width: width,
                sidebarWidth: $sidebarWidth,
                liveSidebarWidth: $liveSidebarWidth,
                dragStartWidth: $dragStartWidth,
                hoveringDivider: $hoveringDivider,
                onOpenSearchResult: open
            )
            .frame(width: sidebarVisible ? width + 1 : 0, alignment: .trailing)
            .clipped()
            .allowsHitTesting(sidebarVisible)
            .accessibilityHidden(!sidebarVisible)

            NoteReaderPane(
                toolbarBridge: toolbarBridge,
                loadedDocument: loadedDocument,
                payloadVersion: payloadVersion,
                loadedNoteID: loadedNoteID,
                positionKey: positionKey,
                readerRequest: $readerRequest,
                searchReturn: $searchReturn,
                chosenTerm: $chosenTerm,
                scale: scale,
                isActive: isActive,
                canExportCurrent: canExportCurrent,
                hasCurrentDocument: hasCurrentDocument,
                loading: loading,
                loadError: loadError,
                tocToggleSignal: tocToggleSignal,
                summaryToggleSignal: summaryToggleSignal,
                visibilityToggleSignal: visibilityToggleSignal,
                summaryViewOpen: $summaryViewOpen,
                annotationsHidden: $annotationsHidden,
                relatedLookupResponse: relatedLookupResponse,
                adjacentNotes: adjacentNotes,
                report: $report,
                showApproval: $showApproval,
                onNavigate: navigate,
                onSyncToolbarBridge: syncToolbarBridge,
                onLookupRelated: handleLookupRelated,
                onOpenRelatedTarget: { id, heading, anchor, position in
                    handleOpenRelatedTarget(noteId: id, heading: heading, anchor: anchor, returnPosition: position)
                },
                onReloadNote: reloadNote
            )
            .frame(minWidth: toolbarBridge.questions.open ? 420 : 0, maxWidth: .infinity, maxHeight: .infinity)
            if toolbarBridge.questions.open, let bridge = model.bridge, let row = model.selectedNote {
                questionSidebar(bridge, row)
            }
        }
        .onChange(of: model.bridge?.projectRoot) { _, _ in
            toolbarBridge.questions.reset()
            toolbarBridge.questions.open = false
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
            toolbarBridge.onReturnToReading = nil
            toolbarBridge.onToggleToc = nil
        }
    }

    var body: some View {
        @Bindable var model = model
        readerLayout
        .sheet(isPresented: $model.showBatchExport) { ExportSheet() }
        .sheet(isPresented: $model.showCurrentExport) {
            if canExportCurrent, let row = model.selectedNote, let payload = loadedDocument?.payload {
                ExportSheet(current: .init(row: row, payload: payload))
            } else {
                VStack {
                    Text("请等待笔记加载完成后再导出。")
                    Button("关闭") { model.showCurrentExport = false }
                }.padding()
            }
        }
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

    private func syncToolbarBridge() {
        toolbarBridge.canUndoHandout = meta.canUndoHandout
        let canExport = canExportCurrent
        let canReturn = searchReturn != nil
        if toolbarBridge.canExportCurrent != canExport { toolbarBridge.canExportCurrent = canExport }
        if toolbarBridge.canReturnToReading != canReturn { toolbarBridge.canReturnToReading = canReturn }
        if toolbarBridge.summaryOpen != summaryViewOpen { toolbarBridge.summaryOpen = summaryViewOpen }
        if toolbarBridge.annotationsHidden != annotationsHidden { toolbarBridge.annotationsHidden = annotationsHidden }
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

    private func navigate(_ direction: ReaderDirection) {
        guard canExportCurrent, model.exporting == nil else { return }
        let notes = adjacentNotes
        if let target = direction == .previous ? notes.previous : notes.next { model.selectedNote = target }
    }

    private func openLastNote() {
        guard model.selectedNote == nil else { return }
        let last = UserDefaults.standard.string(forKey: positionKey + ".lastNote")
        model.selectedNote = model.noteRows.first { $0.id == last } ?? model.noteRows.first { !$0.isLocal }
    }

    private func search(_ key: NoteSearchKey) async {
        awaitingCatalog = nil
        guard !key.query.isEmpty else { return }
        do {
            try await Task.sleep(for: .milliseconds(220))
            let index = try await model.noteSearchIndex()
            guard !Task.isCancelled, key == searchKey else { return }
            let rows = NotesSearchRunner.filteredRows(in: model.noteRows, for: key)
            let literal = await Task.detached(priority: .userInitiated) {
                key.related ? [] : index.search(key.query, rows: rows)
            }.value
            guard !Task.isCancelled, key == searchKey else { return }
            var messages: [String] = []
            var matches = literal
            if key.related || (literal.isEmpty && key.query.count >= 2) {
                let scores = await NotesSearchRunner.semanticScores(for: key.query, index: index, model: model)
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
            searchResults = NotesSearchRunner.filteredRows(in: model.noteRows, for: key)
                .filter { NoteSearchIndex.metadataMatches($0, query: key.query) }
                .map { NoteSearchResult(row: $0, heading: nil, excerpt: nil) }
            searchMessage = "暂时无法搜索正文，仅列出标题匹配"
            completedSearch = key
        }
    }

    private func questionSidebar(_ bridge: Bridge, _ row: NoteRow) -> some View {
        let chat = toolbarBridge.questions
        return HStack(spacing: 0) {
            if !chat.headings.isEmpty && !summaryViewOpen {
                SQOutline(items: chat.headings, active: chat.section) { id in
                    guard let index = chat.headings.firstIndex(where: { $0.id == id }) else { return }
                    let pos = ReaderPosition(heading: chat.headings[index].title, index: index, offset: 0, fraction: 0)
                    readerRequest = ReaderRequest(noteID: row.id, position: pos)
                }
            }
            Color.clear.frame(width: 1)
                .overlay {
                    Color.clear.frame(width: 8).contentShape(Rectangle())
                        .onHover { inside in
                            if inside { NSCursor.resizeLeftRight.push() } else { NSCursor.pop() }
                        }
                        .gesture(DragGesture(coordinateSpace: .global)
                            .onChanged { drag in
                                let start = initialPanelWidth ?? toolbarBridge.questionPanelWidth
                                initialPanelWidth = start
                                dragWidth = min(720, max(300, start - drag.translation.width))
                            }
                            .onEnded { _ in
                                questionWidth = dragWidth ?? questionWidth
                                initialPanelWidth = nil
                                dragWidth = nil
                            })
                }
            SQPanel(session: chat, bridge: bridge, row: row, reader: toolbarBridge.readerSession) { source in
                let firstLine = source.quote.split(whereSeparator: \.isNewline).first.map(String.init) ?? ""
                let query = String(firstLine.replacingOccurrences(of: "$", with: "").prefix(240))
                handleOpenRelatedTarget(noteId: source.noteID, heading: source.heading,
                                        anchor: query.isEmpty ? nil : query, returnPosition: nil,
                                        questionAnchor: source.anchor)
            }
            .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { width in
                if width > 0 { toolbarBridge.questionPanelWidth = width }
            }
            .frame(minWidth: 290, idealWidth: dragWidth ?? questionWidth, maxWidth: dragWidth ?? questionWidth)
            .layoutPriority(1)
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
                    let scores = await NotesSearchRunner.semanticScores(for: request.query, index: index, model: model)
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
                    notes: items,
                    annotationIds: marks.map(\.id)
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

    private func handleOpenRelatedTarget(noteId: String, heading: String?, anchor: String?,
                                         returnPosition: ReaderPosition?, questionAnchor: String? = nil) {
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
        readerRequest = ReaderRequest(noteID: target.id, query: anchor, heading: heading, questionAnchor: questionAnchor)
        model.selectedNote = target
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
