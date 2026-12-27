import SwiftUI

struct ReaderLoadKey: Equatable {
    let row: NoteRow?
    let revision: Int
}

struct NoteReaderPane: View {
    @Environment(AppModel.self) private var model

    let toolbarBridge: NotesToolbarBridge
    let loadedDocument: NoteDocument?
    let payloadVersion: Int
    let loadedNoteID: NoteRow.ID?
    let positionKey: String
    @Binding var readerRequest: ReaderRequest?
    @Binding var searchReturn: ReaderRequest?
    @Binding var chosenTerm: String
    let scale: Double
    let isActive: Bool
    let canExportCurrent: Bool
    let hasCurrentDocument: Bool
    let loading: Bool
    let loadError: String?
    let tocToggleSignal: Int
    let summaryToggleSignal: Int
    let visibilityToggleSignal: Int
    @Binding var summaryViewOpen: Bool
    @Binding var annotationsHidden: Bool
    let relatedLookupResponse: RelatedLookupResponse?
    let adjacentNotes: (previous: NoteRow?, next: NoteRow?)
    @Binding var report: RenderReport
    @Binding var showApproval: Bool

    let onNavigate: (ReaderDirection) -> Void
    let onSyncToolbarBridge: () -> Void
    let onLookupRelated: (RelatedLookupRequest) -> Void
    let onOpenRelatedTarget: (String, String?, String?, ReaderPosition?) -> Void
    let onReloadNote: (NoteRow) -> Void

    @AppStorage("questionCopy") private var questionCopy = true
    @State private var undo = false
    @AppStorage("hideHandouts") private var hidden = false
    @AppStorage(NativeReaderScroll.preferenceKey) private var nativeReaderScroll = NativeReaderScroll.defaultEnabled
    private func refresh(_ row: NoteRow) {
        onReloadNote(row)
        Task { await model.loadNotes(syncIfEmpty: false) }
    }

    private func handoutDialogs(_ row: NoteRow, _ bridge: Bridge) -> some View {
        Color.clear.frame(height: 0)
        .onChange(of: toolbarBridge.undoSignal) { undo = true }
        .confirmationDialog("恢复上一版？没有上一版时将显示原摘要。", isPresented: $undo) {
            Button("撤销本次润色", role: .destructive) {
                Task {
                    do { try await bridge.handout(row, request: nil); refresh(row) }
                    catch { model.show(error.localizedDescription, error: true) }
                }
            }
        }
    }

    private var meta: NoteMeta { loadedDocument?.meta ?? NoteMeta() }

    var body: some View {
        let visible = hasCurrentDocument || summaryViewOpen
        let annsJSON = NoteAnnotation.encodeSnakeCase(model.annotations)
        return VStack(spacing: 0) {
            if let row = model.selectedNote, let bridge = model.bridge, hasCurrentDocument, !summaryViewOpen {
                handoutDialogs(row, bridge)
            }
            if !model.personal, meta.isLocal, meta.control != nil, canExportCurrent, !summaryViewOpen { reviewBanner }
            ZStack {
                AppTheme.paperBackground
                NoteWebView(payload: loadedDocument?.payload, payloadVersion: payloadVersion,
                            noteID: loadedNoteID,
                            positionKey: positionKey, request: readerRequest, scale: scale,
                            accent: model.accent.rawValue,
                            isActive: isActive && visible,
                            questionOpen: toolbarBridge.questions.open,
                            questionCopy: questionCopy,
                            onQuestion: { body in
                                if let row = model.selectedNote {
                                    toolbarBridge.questions.receive(body, row: row, copy: questionCopy)
                                }
                            },
                            tocToggleSignal: tocToggleSignal,
                            summaryToggleSignal: summaryToggleSignal,
                            visibilityToggleSignal: visibilityToggleSignal,
                            hideHandouts: hidden,
                            nativeScroll: nativeReaderScroll, readerSession: toolbarBridge.readerSession,
                            annotationsInitiallyHidden: annotationsHidden,
                            openHandout: { index, page in
                                guard let row = model.selectedNote, let bridge = model.bridge else { return }
                                let shelf = MaterialShelf(bridge: bridge, course: row.courseId)
                                do {
                                    guard meta.citations.indices.contains(index) else {
                                        model.showMaterials(for: row.courseId)
                                        return
                                    }
                                    let citation = meta.citations[index]
                                    guard let item = try shelf.load().first(where: { $0.digest == citation.digest }) else {
                                        throw BridgeError(message: "引用的原资料已移除。")
                                    }
                                    shelf.openDocument(item) { model.show($0, error: true) }
                                    if page > 0 { model.show("引用页 · 第 \(page) 页") }
                                } catch { model.show(error.localizedDescription, error: true) }
                            },
                            annotationsJSON: annsJSON,
                            annotationsVersion: model.annotationsVersion,
                            relatedLookupResponse: relatedLookupResponse,
                            summaryCourseHint: nil,
                            neighbors: ReaderNeighbors(previous: readerLabel(adjacentNotes.previous),
                                                       next: readerLabel(adjacentNotes.next)),
                            report: $report, onNavigate: onNavigate,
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
                                onSyncToolbarBridge()
                                if !target.termLabel.isEmpty { chosenTerm = target.termLabel }
                                readerRequest = ReaderRequest(noteID: target.id, query: quote, heading: heading, annotationId: annId)
                                model.selectedNote = target
                            },
                            onLookupRelated: onLookupRelated,
                            onOpenRelatedTarget: onOpenRelatedTarget,
                            onSummaryViewChange: { open in
                                if summaryViewOpen != open {
                                    summaryViewOpen = open
                                    onSyncToolbarBridge()
                                }
                            },
                            onAnnotationsVisibilityChange: { hidden in
                                if annotationsHidden != hidden {
                                    annotationsHidden = hidden
                                    onSyncToolbarBridge()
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
                    // A mode change replaces only this reader, leaving the notes list intact.
                    .id(nativeReaderScroll)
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
                        onReloadNote(row)
                    }
                }
                Button("前往工作台同步") { model.showWorkbench(.sync) }.buttonStyle(.borderedProminent)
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
        .background(AppTheme.paperBackground)
        .overlay(alignment: .bottom) { Divider() }
    }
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
