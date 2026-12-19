import SwiftUI
import PDFKit
import UniformTypeIdentifiers

struct MaterialPDF: NSViewRepresentable {
    let document: PDFDocument
    let page: Int
    func makeNSView(context: Context) -> PDFView {
        let view = PDFView()
        view.autoScales = true
        view.displayMode = .singlePageContinuous
        return view
    }
    final class Coordinator { var target: Int? }
    func makeCoordinator() -> Coordinator { Coordinator() }
    func updateNSView(_ view: PDFView, context: Context) {
        guard view.document !== document || context.coordinator.target != page else { return }
        context.coordinator.target = page
        if view.document !== document { view.document = document }
        if let target = document.page(at: page) { view.go(to: target) }
    }
}

struct MaterialPanel: View {
    @Environment(\.dismiss) private var dismiss
    let bridge: Bridge
    let course: String
    let title: String
    var row: NoteRow?
    var automatic: ((HandoutRequest?) -> Void)?
    var existing: HandoutRequest?
    var citation: HandoutCitation?
    var legacyPage: Int?
    var completed: () -> Void = {}
    @State private var items: [CourseMaterial] = []
    @State private var selected: UUID?
    @State private var findPages = true
    @State private var searchIDs: Set<UUID> = []
    @State private var ranges: [UUID: String] = [:]
    @State private var instructions = ""
    @State private var pdf: PDFDocument?
    @State private var plain = ""
    @State private var page = 0
    @State private var busy = false
    @State private var error = ""
    @State private var report = ""
    @State private var removing: CourseMaterial?
    @State private var confirm = false
    @State private var available = true
    @AppStorage("handoutModel") private var variant = "gemini-4-hydrogen-medium"

    private var shelf: MaterialShelf { MaterialShelf(bridge: bridge, course: course) }
    private var polishing: Bool { row != nil || automatic != nil }

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                VStack(alignment: .leading, spacing: 4) {
                    Text(polishing ? (row == nil ? "识别后润色" : "讲义润色") : "课程资料").font(.title2.bold())
                    Text(title).lineLimit(1).foregroundStyle(.secondary)
                }
                Spacer()
                Menu {
                    Button("文件或文件夹 · 保存副本…") { add(copy: true) }
                    Button("文件或文件夹 · 引用路径…") { add(copy: false) }
                } label: { Label("导入资料", systemImage: "plus") }.fixedSize()
            }.padding(18)
            Divider()
            HStack(spacing: 0) {
                VStack(alignment: .leading, spacing: 12) {
                    if polishing {
                        Picker("选页", selection: $findPages) {
                            Text("AI 找页并润色").tag(true)
                            Text("手动填页").tag(false)
                        }.pickerStyle(.segmented).labelsHidden()
                        if findPages {
                            HStack {
                                Text("搜索范围 · \(searchIDs.count) 份 PDF").foregroundStyle(.secondary)
                                Spacer()
                                Button("全选") { searchIDs = Set(items.filter { !$0.text }.map(\.id)) }
                                Button("清空") { searchIDs.removeAll() }
                            }.controlSize(.small)
                        }
                    }
                    if items.isEmpty {
                        ContentUnavailableView("还没有资料", systemImage: "books.vertical",
                            description: Text("可多选文件或文件夹，含子目录中的 PDF、MD 和 TXT。\n资料只保存在本机，按课程独立管理。"))
                    } else {
                        ScrollView {
                            VStack(spacing: 8) {
                                ForEach(items) { item in materialRow(item) }
                            }
                        }
                    }
                    if polishing { options }
                }.padding(14).frame(width: 332)
                Divider()
                VStack {
                    if let pdf {
                        MaterialPDF(document: pdf, page: page)
                    } else if !plain.isEmpty {
                        ScrollView { Text(plain).textSelection(.enabled).padding() }
                    } else {
                        ContentUnavailableView("原页预览", systemImage: "doc.text.magnifyingglass")
                    }
                    if let item = items.first(where: { $0.id == selected }) {
                        metadata(item)
                    }
                }.frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            Divider()
            HStack {
                if busy { ProgressView().controlSize(.small); Text("正在处理，请稍候…") }
                if error.isEmpty && !report.isEmpty { Text(report).font(.callout) }
                if !error.isEmpty { Text(error).foregroundStyle(.red).font(.callout).textSelection(.enabled) }
                Spacer()
                if let automatic, existing != nil {
                    Button("取消自动润色") { automatic(nil); dismiss() }
                }
                Button("关闭") { dismiss() }.keyboardShortcut(.cancelAction)
                if polishing {
                    Button(automatic == nil ? "开始润色" : "保存设置") { confirm = true }
                        .keyboardShortcut(.defaultAction).disabled((findPages ? searchIDs.isEmpty : ranges.isEmpty) || !available)
                }
            }.padding(16)
        }.frame(width: 890, height: 636).disabled(busy).interactiveDismissDisabled(busy)
        .onAppear { initialize() }
        .confirmationDialog("移除这份课程资料？", isPresented: Binding(get: { removing != nil }, set: { if !$0 { removing = nil } }),
                            presenting: removing) { item in
            Button("移除", role: .destructive) {
                do {
                    try shelf.remove(item)
                    items = try shelf.load()
                    searchIDs.remove(item.id)
                    ranges[item.id] = nil
                    preview(items.first)
                } catch { self.error = error.localizedDescription }
            }
        } message: { item in
            Text(item.reference == nil ? "删除资料库内的副本。已有补充保留，但引用无法打开。" : "仅解除引用，原文件不受影响。")
        }
        .confirmationDialog(automatic == nil ? "将原摘要和勾选资料发送给 Antigravity？" : "允许本课识别完成后自动发送？",
                            isPresented: $confirm) {
            Button(automatic == nil ? "发送并生成" : "确认配置") { Task { await submit() } }
        } message: {
            if findPages {
                Text("先在本机提取勾选 PDF 的文字，将各页节选和本讲摘要交给所选模型找页。再提交匹配的原页图片（最多 12 页）、摘要和附加要求生成补充。共两次调用。未匹配时停止，补充仅存本机，可撤销。")
            } else {
                Text("仅提交所选 PDF 页、勾选的完整文本和附加要求，以及本讲原摘要。补充只存本机，不改作业、原文或发布内容。重新生成将替换当前补充，可撤销上一次。")
            }
        }
    }

    @ViewBuilder private var options: some View {
        Divider()
        HandoutModelPicker(bridge: bridge, variant: $variant, available: $available)
        TextField("附加要求（可选）", text: $instructions, axis: .vertical).lineLimit(2...4)
        Button("填入课程提示词") {
            Task {
                do {
                    let snapshot = try await bridge.run(["summary-prompts-get"], as: SummaryPromptsSnapshot.self)
                    guard let text = snapshot.courseInstructions[course]?.instructions, !text.isEmpty else {
                        throw BridgeError(message: "本课程尚未设置提示词。")
                    }
                    instructions = text
                } catch { self.error = error.localizedDescription }
            }
        }.controlSize(.small)
        Text(findPages ? "按本讲摘要匹配原页。扫描件在本机识别，文本资料请用手动模式。" : "按印刷页码填写，每讲最多 24 页。选中的文本将全文发送。")
            .font(.caption).foregroundStyle(.secondary)
    }

    private func materialRow(_ item: CourseMaterial) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                if polishing && findPages && !item.text {
                    Toggle("搜索", isOn: Binding(get: { searchIDs.contains(item.id) }, set: { on in
                        if on { searchIDs.insert(item.id) } else { searchIDs.remove(item.id) }
                    })).labelsHidden()
                } else if polishing && !findPages {
                    Toggle("使用", isOn: Binding(get: { ranges[item.id] != nil }, set: { on in
                        ranges[item.id] = on ? "" : nil
                        if on { preview(item) }
                    })).labelsHidden()
                }
                Button { preview(item) } label: {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(item.name).lineLimit(2).font(.headline)
                        Text([item.kind, item.text ? "文本" : "\(item.count) 页",
                              item.reference == nil ? "副本" : "路径", item.preferred ? "默认" : ""]
                            .filter { !$0.isEmpty }.joined(separator: " · ")).font(.caption).foregroundStyle(.secondary)
                    }.frame(maxWidth: .infinity, alignment: .leading).contentShape(Rectangle())
                }.buttonStyle(.plain)
                Menu {
                    Button("设为默认资料") {
                        update(item) { $0.preferred = true }
                    }
                    if item.reference != nil {
                        Button("重新定位原文件…") {
                            let panel = NSOpenPanel()
                            if panel.runModal() == .OK, let url = panel.url {
                                do {
                                    try shelf.relink(item, to: url)
                                    items = try shelf.load()
                                    preview(items.first { $0.id == item.id })
                                } catch { self.error = error.localizedDescription }
                            }
                        }
                    }
                    Button("在 Finder 中显示") { NSWorkspace.shared.activateFileViewerSelecting([shelf.url(item)]) }
                    Button("移除…", role: .destructive) { removing = item }
                } label: { Image(systemName: "ellipsis") }.menuStyle(.borderlessButton).fixedSize()
            }
            if !findPages && ranges[item.id] != nil && !item.text {
                HStack {
                    TextField("例  12–18, 23", text: Binding(get: { ranges[item.id] ?? "" }, set: { ranges[item.id] = $0 }))
                        .onSubmit { jump(item) }
                    Button("定位") { jump(item) }
                    if let pages = try? item.numbers(ranges[item.id] ?? ""), pages.count > 1 {
                        Menu("\(pages.count) 页") {
                            ForEach(pages, id: \.self) { number in
                                Button("第 \(number) 页") { preview(item, number: number) }
                            }
                        }.fixedSize()
                    }
                }
            }
        }.padding(10).background(selected == item.id ? Color.accentColor.opacity(0.11) : Color.secondary.opacity(0.06),
                                in: RoundedRectangle(cornerRadius: 8))
    }

    private func metadata(_ item: CourseMaterial) -> some View {
        VStack(alignment: .leading) {
            HStack {
                TextField("资料名", text: Binding(get: { items.first { $0.id == item.id }?.name ?? "" },
                      set: { value in update(item) { $0.name = value } }))
                Picker("类型", selection: Binding(get: { item.kind }, set: { value in update(item) { $0.kind = value } })) {
                    ForEach(["讲义","教材","参考书","其他"], id: \.self) { Text($0) }
                }.labelsHidden().frame(width: 95)
            }
            if !item.text {
                HStack {
                    Text("PDF 页 = 印刷页 +")
                    TextField("偏移", value: Binding(get: { item.offset }, set: { value in
                        update(item) { $0.offset = min(item.count - 1, max(-10000, value)) }
                    }), format: .number).frame(width: 56)
                    Spacer()
                    if let citation, citation.digest == item.digest {
                        Menu("引用页") {
                            ForEach(citation.pages, id: \.self) { number in
                                Button("第 \(number) 页") { page = number + item.offset - 1 }
                            }
                        }.fixedSize()
                    }
                }.font(.callout)
            }
        }.padding(12)
    }

    private func update(_ item: CourseMaterial, change: (inout CourseMaterial) -> Void) {
        var next = items
        guard let index = next.firstIndex(where: { $0.id == item.id }) else { return }
        let wasDefault = next[index].preferred
        change(&next[index])
        if !wasDefault && next[index].preferred {
            for i in next.indices where i != index { next[i].preferred = false }
        }
        do { try shelf.save(next); items = next }
        catch { self.error = error.localizedDescription }
    }

    private func initialize() {
        do {
            items = try shelf.load()
            let preferred = items.first(where: \.preferred) ?? items.first
            searchIDs = Set(items.filter { !$0.text }.map(\.id))
            findPages = items.isEmpty || !searchIDs.isEmpty
            if let existing {
                findPages = existing.search != nil
                if let search = existing.search { searchIDs = Set(search.sources.map(\.id)) }
                variant = existing.model
                instructions = existing.instructions
                for (id, pages) in Dictionary(grouping: existing.pages, by: \.id) {
                    ranges[id] = pages.map { String($0.number) }.joined(separator: ", ")
                }
            } else if polishing, let preferred { ranges[preferred.id] = "" }
            if let citation {
                guard let item = items.first(where: { $0.digest == citation.digest }) else {
                    throw BridgeError(message: "引用的原资料已移除。")
                }
                preview(item, number: citation.pages.first)
            } else {
                preview(preferred, number: legacyPage)
                if legacyPage != nil && error.isEmpty {
                    error = "旧补充没有文件标识，请核对默认讲义及页码。"
                }
            }
        } catch { self.error = error.localizedDescription }
    }

    private func preview(_ item: CourseMaterial?, number: Int? = nil) {
        selected = item?.id
        plain = ""; pdf = nil; error = ""
        guard let item else { return }
        do {
            let data = try shelf.verified(item)
            if item.text { plain = String(decoding: data, as: UTF8.self) }
            else {
                page = number.map { $0 + item.offset - 1 } ?? 0
                guard (0..<item.count).contains(page) else { throw BridgeError(message: "引用页超出范围，请核对页码偏移。") }
                pdf = PDFDocument(data: data)
            }
        } catch { self.error = error.localizedDescription }
    }

    private func jump(_ item: CourseMaterial) {
        do { preview(item, number: try item.numbers(ranges[item.id] ?? "").first) }
        catch { self.error = error.localizedDescription }
    }

    private func add(copy: Bool) {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = true
        panel.message = "可多选文件或文件夹，递归导入 PDF、MD、TXT，跳过重复内容。"
        panel.allowedContentTypes = [.folder, .pdf, .plainText, UTType(filenameExtension: "md") ?? .text]
        guard panel.runModal() == .OK else { return }
        let library = shelf, urls = panel.urls
        busy = true
        error = ""
        report = ""
        Task {
            defer { busy = false }
            let batch = await Task.detached { library.importSelection(urls, copy: copy) }.value
            do { items = try library.load() }
            catch { self.error = error.localizedDescription; return }
            if let first = batch.added.first {
                searchIDs.formUnion(batch.added.filter { !$0.text }.map(\.id))
                if searchIDs.isEmpty { findPages = false }
                if polishing && ranges.isEmpty && batch.added.count == 1 { ranges[first.id] = "" }
                preview(first, number: legacyPage)
            }
            let counts = "已导入 \(batch.added.count) 份，重复 \(batch.duplicates) 份"
            if let failure = batch.failures.first {
                error = "\(counts)，失败 \(batch.failures.count) 份。\(failure)"
            } else {
                report = batch.added.isEmpty && batch.duplicates == 0 ? "未找到 PDF、MD 或 TXT 文件。" : counts
            }
        }
    }

    private func submit() async {
        busy = true; error = ""
        defer { busy = false }
        do {
            let library = shelf, selected = ranges, model = variant, extra = instructions
            let plan: HandoutRequest
            if findPages {
                let sources = items.filter { searchIDs.contains($0.id) && !$0.text }
                guard !sources.isEmpty, sources.count == searchIDs.count, extra.count <= 2000 else {
                    throw BridgeError(message: "请重新选择 PDF，附加要求限 2000 字。")
                }
                let search = HandoutSearch(scope: library.folder.deletingLastPathComponent().lastPathComponent,
                                           sources: sources.map { .init(id: $0.id, digest: $0.digest, offset: $0.offset) })
                plan = HandoutRequest(course: course, model: model, instructions: extra, pages: [], search: search)
            } else {
                plan = try await Task.detached {
                    try library.request(selected, model: model, instructions: extra)
                }.value
            }
            if let automatic { automatic(plan) }
            if let row {
                try await bridge.handout(row, request: plan)
                completed()
            }
            dismiss()
        } catch { self.error = error.localizedDescription }
    }
}

extension Bridge {
    func handout(_ row: NoteRow, request: HandoutRequest?) async throws {
        var args = ["handout", request == nil ? "undo" : "generate", "--sub-id", row.subId]
        if let control = row.control { args += ["--control", control] }
        if row.isExternal { args.append("--external") }
        let result = try await run(args, input: try request.map { try JSONEncoder().encode($0) },
                                   as: ActionResponse.self, timeout: request?.search == nil ? 960 : 2040)
        guard result.ok else { throw BridgeError(message: result.message ?? result.errorType ?? "未能更新讲义补充。") }
    }
}

extension MaterialShelf {
    init(bridge: Bridge, course: String) {
        self.init(root: URL.applicationSupportDirectory.appending(path: "iCourseNotes/CourseMaterials"),
                  scope: bridge.courseKey, course: course)
    }
}
