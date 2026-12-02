import SwiftUI

private struct FocusNoteSearchKey: FocusedValueKey {
    typealias Value = () -> Void
}

extension FocusedValues {
    var focusNoteSearch: (() -> Void)? {
        get { self[FocusNoteSearchKey.self] }
        set { self[FocusNoteSearchKey.self] = newValue }
    }
}

struct NoteMeta {
    var summarySha: String?
    var publishable = false
    var blockReason: String?
    var status: String?
    var approved = false
    var isLocal = false
    var control: String?

    init() {}
    init(_ data: Data) {
        guard let o = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }
        summarySha = o["summary_sha256"] as? String
        publishable = o["publishable"] as? Bool ?? false
        blockReason = o["publish_block_reason"] as? String
        status = o["status"] as? String
        approved = o["approved"] as? Bool ?? false
        isLocal = o["source"] as? String == "local"
        control = o["control"] as? String
    }
}

struct NotesScreen: View {
    @Environment(AppModel.self) private var model
    let toolbarBridge: NotesToolbarBridge
    @AppStorage("readerScale") private var scale = 1.0
    @AppStorage("notesSidebarVisible") private var sidebarVisible = true
    @AppStorage("notesSidebarWidth") private var sidebarWidth = 224.0
    @State private var dragStartWidth: Double?
    @State private var hoveringDivider = false
    @State private var query = ""
    @FocusState private var searchFocused: Bool
    @State private var searchInCourse = false
    @State private var searchResults: [NoteSearchResult] = []
    @State private var completedSearch: SearchKey?
    @State private var searchMessage: String?
    @State private var readerRequest: ReaderRequest?
    @State private var searchReturn: ReaderRequest?
    @State private var payload: Data?
    @State private var loadedNoteID: NoteRow.ID?
    @State private var meta = NoteMeta()
    @State private var loading = false
    @State private var loadError: String?
    @State private var report = RenderReport()
    @State private var showApproval = false
    @AppStorage("noteTerm") private var chosenTerm = ""
    /// Courses the reader opened or closed by hand ("term|course" → open?), remembered across launches.
    @AppStorage("courseExpansion") private var expansionRaw = "{}"

    private struct SearchKey: Equatable {
        let query: String
        let courseID: String?
        let term: String?
        let revision: Int
    }

    private enum CourseListRow: Identifiable {
        case course(key: String, title: String, courseID: String, count: Int, expanded: Bool)
        case note(NoteRow)

        var id: String {
            switch self {
            case .course(let key, _, _, _, _): return "course:" + key
            case .note(let row): return "note:" + row.id
            }
        }
    }

    private var searchKey: SearchKey {
        let course = searchInCourse ? model.selectedNote : nil
        return SearchKey(query: query.trimmingCharacters(in: .whitespacesAndNewlines),
                         courseID: course?.courseId, term: course?.term, revision: model.noteSearchRevision)
    }

    private var positionKey: String { ReaderPosition.storageKey(model.bridge?.projectRoot) }

    private var canExportCurrent: Bool {
        guard let selectedNote = model.selectedNote else { return false }
        return !loading && payload != nil && loadedNoteID == selectedNote.id
    }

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
        toolbarBridge.canExportCurrent = canExportCurrent
        toolbarBridge.canReturnToReading = searchReturn != nil
        toolbarBridge.onExportPDF = { transcript in exportCurrent(transcript: transcript) }
        toolbarBridge.onExportMarkdown = { exportCurrentMarkdown() }
        toolbarBridge.onReturnToReading = { returnToReading() }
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
                                if dragStartWidth == nil { dragStartWidth = sidebarWidth }
                                let base = dragStartWidth ?? sidebarWidth
                                sidebarWidth = min(280, max(200, base + value.translation.width))
                            }
                            .onEnded { _ in dragStartWidth = nil }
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
        HStack(spacing: 0) {
            if sidebarVisible {
                VStack(spacing: 0) {
                    sidebarHeader
                    list.clipped()
                }
                .frame(width: min(280, max(200, sidebarWidth)))
                .background(Self.sidebarBackground)
                sidebarDivider
            }
            reader
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .navigationTitle("")
        .focusedSceneValue(\.focusNoteSearch, {
            if !sidebarVisible {
                sidebarVisible = true
                Task { @MainActor in searchFocused = true }
            } else {
                searchFocused = true
            }
        })
        .onAppear { syncToolbarBridge() }
        .onChange(of: canExportCurrent) { _, _ in syncToolbarBridge() }
        .onChange(of: loadedNoteID) { _, _ in syncToolbarBridge() }
        .onChange(of: payload) { _, _ in syncToolbarBridge() }
        .onChange(of: searchReturn?.id) { _, _ in syncToolbarBridge() }
        .onDisappear {
            if hoveringDivider { NSCursor.pop(); hoveringDivider = false }
            toolbarBridge.canExportCurrent = false
            toolbarBridge.canReturnToReading = false
            toolbarBridge.onExportPDF = nil
            toolbarBridge.onExportMarkdown = nil
            toolbarBridge.onReturnToReading = nil
        }
        .sheet(isPresented: $model.showBatchExport) { BatchExportSheet() }
        .sheet(isPresented: $model.showBatchMarkdownExport) { BatchMarkdownExportSheet() }
        .sheet(isPresented: $showApproval) {
            if let row = model.selectedNote, let control = row.control, let sha = meta.summarySha {
                ApprovalSheet(row: row, control: control, summarySha: sha, report: report) {
                    Task { await load(row); await model.loadNotes() }
                }
            }
        }
        .task(id: searchKey) { await search(searchKey) }
        .onChange(of: model.selectedNote) { _, row in
            if let row {
                if !row.isLocal { chosenTerm = row.termLabel }
                UserDefaults.standard.set(row.id, forKey: positionKey + ".lastNote")
                Task { await load(row) }
            } else {
                payload = nil
                loadedNoteID = nil
                loading = false
                loadError = nil
            }
            // Opening a note (e.g. from 待处理) reveals it once; a later manual collapse is kept.
            if let row, !row.isLocal {
                setCourseExpanded(true, key: row.termLabel + "|" + row.courseTitle)
            }
        }
        .task {
            openLastNote()
            if let row = model.selectedNote, payload == nil { await load(row) }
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

    private func search(_ key: SearchKey) async {
        guard !key.query.isEmpty else { return }
        do {
            try await Task.sleep(for: .milliseconds(220))
            let index = try await model.noteSearchIndex()
            guard !Task.isCancelled, key == searchKey else { return }
            searchResults = index.search(key.query, rows: searchRows(key))
            searchMessage = index.omitted > 0 ? "部分笔记正文暂时无法读取" : nil
            completedSearch = key
        } catch {
            guard !Task.isCancelled, key == searchKey else { return }
            searchResults = searchRows(key).filter { NoteSearchIndex.metadataMatches($0, query: key.query) }
                .map { NoteSearchResult(row: $0, heading: nil, excerpt: nil) }
            searchMessage = "暂时无法搜索正文"
            completedSearch = key
        }
    }

    private func searchRows(_ key: SearchKey) -> [NoteRow] {
        model.noteRows.filter { key.courseID == nil || ($0.courseId == key.courseID && $0.term == key.term) }
    }

    private func open(_ result: NoteSearchResult) {
        if let current = model.selectedNote, searchReturn == nil {
            searchReturn = ReaderRequest(noteID: current.id,
                                         position: ReaderPosition.load(current.id, key: positionKey))
        }
        readerRequest = result.excerpt.map { _ in
            ReaderRequest(noteID: result.row.id, query: searchKey.query, heading: result.heading)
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

    /// Term labels newest first.
    private var termLabels: [String] {
        var seen: [String] = []
        for r in model.noteRows.sorted(by: { $0.term > $1.term }) where !seen.contains(r.termLabel) { seen.append(r.termLabel) }
        return seen
    }
    /// The chosen term, defaulting to the newest (current) one.
    private var activeTerm: String { termLabels.contains(chosenTerm) ? chosenTerm : (termLabels.first ?? "") }

    private static let sidebarBackground = Color(nsColor: NSColor(name: nil) { appearance in
        if appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua {
            return NSColor(srgbRed: 0x22 / 255.0, green: 0x20 / 255.0, blue: 0x1c / 255.0, alpha: 1)
        }
        return NSColor(srgbRed: 0xf3 / 255.0, green: 0xef / 255.0, blue: 0xe7 / 255.0, alpha: 1)
    })

    private static let readerBackground = Color(nsColor: NSColor(name: nil) { appearance in
        if appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua {
            return NSColor(srgbRed: 0x1b / 255.0, green: 0x1a / 255.0, blue: 0x18 / 255.0, alpha: 1)
        }
        return NSColor(srgbRed: 0xfb / 255.0, green: 0xf9 / 255.0, blue: 0xf4 / 255.0, alpha: 1)
    })

    private var list: some View {
        @Bindable var model = model
        return List(selection: $model.selectedNote) {
            if !searchKey.query.isEmpty {
                searchList
            } else {
                courseList
            }
        }
        .listStyle(.sidebar)
        .scrollContentBackground(.hidden)
        .overlay {
            if model.notes == nil || (model.syncing && model.noteRows.isEmpty) { ProgressView() }
        }
    }

    @ViewBuilder private var courseList: some View {
        let local = model.noteRows.filter(\.isLocal)
        if !local.isEmpty {
            Section("本机新结果") { ForEach(local) { NoteListRow(row: $0, showCourse: true).tag($0) } }
        }
        // Keep headings and lectures in one flat list. The native outline can misplace a
        // following course heading when it updates a preceding course's children.
        ForEach(courseRows) { entry in
            switch entry {
            case .course(let key, let title, let courseID, let count, let expanded):
                courseHeading(key: key, title: title, courseID: courseID, count: count, expanded: expanded)
            case .note(let row):
                NoteListRow(row: row, showCourse: false).padding(.leading, 22).tag(row)
            }
        }
    }

    private func courseHeading(key: String, title: String, courseID: String, count: Int, expanded: Bool) -> some View {
        Button {
            var transaction = Transaction()
            transaction.disablesAnimations = true
            withTransaction(transaction) { setCourseExpanded(!expanded, key: key) }
        } label: {
            HStack(spacing: 6) {
                Image(systemName: expanded ? "chevron.down" : "chevron.right")
                    .font(.system(size: 9, weight: .semibold)).foregroundStyle(.secondary)
                    .frame(width: 12).accessibilityHidden(true)
                Circle().fill(courseTint(courseID)).frame(width: 6, height: 6).accessibilityHidden(true)
                Text(title).font(.system(size: 13, weight: .medium)).lineLimit(1)
                Spacer(minLength: 0)
                Text("\(count)").font(.caption).foregroundStyle(.tertiary).monospacedDigit()
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .selectionDisabled()
        .accessibilityLabel("\(title)，\(count) 堂笔记")
        .accessibilityValue(expanded ? "已展开" : "已收起")
    }

    private var sidebarHeader: some View {
        VStack(alignment: .leading, spacing: 8) {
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
            .padding(.horizontal, 8).padding(.vertical, 6)
            .background(.fill, in: RoundedRectangle(cornerRadius: 7))
            .overlay {
                if searchFocused {
                    RoundedRectangle(cornerRadius: 7).strokeBorder(Color.accentColor, lineWidth: 2)
                        .allowsHitTesting(false)
                }
            }
            if !searchKey.query.isEmpty {
                Picker("搜索范围", selection: $searchInCourse) {
                    Text("全部笔记").tag(false)
                    if model.selectedNote != nil { Text("当前课程").tag(true) }
                }
                .pickerStyle(.segmented).labelsHidden()
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 8)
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
        } else {
            if let searchMessage { Text(searchMessage).font(.caption).foregroundStyle(.secondary) }
            if searchResults.isEmpty {
                Text("没有匹配的笔记").foregroundStyle(.secondary)
            }
            ForEach(searchResults) { result in
                Button { open(result) } label: {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(result.row.courseTitle).font(.callout.weight(.medium)).lineLimit(1)
                        Text([shortDate(result.row.date), result.heading ?? sessionLabel(result.row.title, date: result.row.date)]
                            .filter { !$0.isEmpty }.joined(separator: " · "))
                            .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                        if let excerpt = result.excerpt { Text(excerpt).font(.caption).lineLimit(3) }
                    }
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.vertical, 2)
                    .frame(maxWidth: .infinity, alignment: .leading).contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
        }
    }

    private var courseRows: [CourseListRow] {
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
        return courses.flatMap { course -> [CourseListRow] in
            guard var items = byCourse[course], let first = items.first else { return [] }
            let key = term + "|" + course
            let expanded = state[key] ?? (key == selectedCourse)
            let heading = CourseListRow.course(key: key, title: course, courseID: first.courseId,
                                               count: items.count, expanded: expanded)
            if !expanded { return [heading] }
            if items.allSatisfy(\.isArchive) { items.sort { ($0.archiveOrder ?? 0) < ($1.archiveOrder ?? 0) } }
            return [heading] + items.map(CourseListRow.note)
        }
    }

    private func setCourseExpanded(_ expanded: Bool, key: String) {
        var state = expansionState
        guard state[key] != expanded else { return }
        state[key] = expanded
        expansionRaw = (try? String(data: JSONEncoder().encode(state), encoding: .utf8)) ?? "{}"
    }

    private var expansionState: [String: Bool] {
        (try? JSONDecoder().decode([String: Bool].self, from: Data(expansionRaw.utf8))) ?? [:]
    }

    // MARK: reader

    private var reader: some View {
        let adjacent = adjacentNotes
        let visiblePayload = loadedNoteID == model.selectedNote?.id ? payload : nil
        return VStack(spacing: 0) {
            if meta.isLocal, meta.control != nil, canExportCurrent { reviewBanner }
            ZStack {
                Self.readerBackground
                NoteWebView(payload: visiblePayload, noteID: visiblePayload == nil ? nil : loadedNoteID,
                            positionKey: positionKey, request: readerRequest, scale: scale,
                            neighbors: ReaderNeighbors(previous: readerLabel(adjacent.previous),
                                                       next: readerLabel(adjacent.next)),
                            report: $report, onNavigate: navigate)
                if loading { ProgressView().controlSize(.large) }
                if let loadError {
                    EmptyState(icon: "exclamationmark.triangle", title: "无法读取笔记", message: loadError)
                        .background(Self.readerBackground)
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
                Button("撤回审核") { Task { await model.unapprove(meta.control ?? ""); if let r = model.selectedNote { await load(r) } } }
                Button("去同步") { model.section = .sync }.buttonStyle(.borderedProminent)
            } else if meta.publishable {
                Button("审核通过…") { showApproval = true }.buttonStyle(.borderedProminent)
            }
        }
        .padding(.horizontal, 18).padding(.vertical, 10)
        .background(.bar)
        .overlay(alignment: .bottom) { Divider() }
    }

    private func exportCurrent(transcript: Bool) {
        guard canExportCurrent, let row = model.selectedNote, let payload else { return }
        Task { await model.exportCurrent(row, payload: payload, transcript: transcript) }
    }

    private func exportCurrentMarkdown() {
        guard canExportCurrent, let row = model.selectedNote, let payload else { return }
        Task { await model.exportCurrentMarkdown(row, payload: payload) }
    }

    private func load(_ row: NoteRow) async {
        guard model.selectedNote == row else { return }
        loading = true; loadError = nil
        defer { if model.selectedNote == row { loading = false } }
        do {
            let data = try await model.fetchNote(row)
            guard model.selectedNote == row else { return }
            payload = data
            loadedNoteID = row.id
            meta = NoteMeta(data)
        } catch {
            guard model.selectedNote == row else { return }
            loadError = error.localizedDescription
            payload = nil; meta = NoteMeta()
        }
    }
}

struct NoteListRow: View {
    let row: NoteRow
    var showCourse = true
    var body: some View {
        if row.isArchive && row.date.isEmpty {
            VStack(alignment: .leading, spacing: 2) {
                if showCourse { Text(row.courseTitle).font(.caption).foregroundStyle(.secondary) }
                Text(row.title).lineLimit(2)
            }
            .padding(.vertical, 3)
        } else if showCourse {
            VStack(alignment: .leading, spacing: 1) {
                HStack(spacing: 6) {
                    Circle().fill(courseTint(row.courseId)).frame(width: 5, height: 5)
                    Text(row.courseTitle).lineLimit(1)
                    Spacer(minLength: 0)
                    badge
                }
                Text("\(shortDate(row.date)) \(weekday(row.date)) · \(sessionLabel(row.title, date: row.date))")
                    .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                    .padding(.leading, 11)
            }
            .padding(.vertical, 2)
        } else {
            HStack(spacing: 6) {
                Text(shortDate(row.date)).font(.system(size: 12.5)).monospacedDigit()
                    .frame(width: 58, alignment: .leading)
                Text(weekday(row.date)).font(.system(size: 11)).foregroundStyle(.secondary)
                    .frame(width: 26, alignment: .leading)
                Text(sessionLabel(row.title, date: row.date)).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
                Spacer(minLength: 0)
                badge
            }
        }
    }

    @ViewBuilder private var badge: some View {
        if row.isLocal {
            // Not yet in data: the one state in this list that needs the user.
            HStack(spacing: 4) {
                Circle().fill(Color.orange).frame(width: 6, height: 6)
                Text(row.approved ? "待推送" : "待审核").font(.caption2.weight(.medium))
            }
            .foregroundStyle(.orange)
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
                        if await model.approve(control: control, summarySha: summarySha, notes: notes) { done(); dismiss() }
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
