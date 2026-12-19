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
    var embedded = false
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
    @AppStorage("recognitionProvider") private var provider = SummaryProvider.deepSeek
    @State private var useAPI = false
    @State private var api: HandoutAPI?
    @State private var textOnly = true
    @State private var apiError = ""
    @State private var overrideModel = ""
    private var apiModel: String { overrideModel.isEmpty ? (api?.model ?? "") : overrideModel }
    @State private var editing = false
    @State private var filter = ""
    @Environment(AppModel.self) private var app
    @AppStorage(AgyModel.key) private var variant = AgyModel.selection()

    private var shelf: MaterialShelf { MaterialShelf(bridge: bridge, course: course) }
    private var polishing: Bool { row != nil || automatic != nil }

    private var destination: String {
        if useAPI { return api.map { "\($0.name) · \(apiModel)" } ?? "未配置 API" }
        return "Antigravity · " + app.agy.label(variant)
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                if embedded {
                    Text("共 \(items.count) 份资料").foregroundStyle(.secondary)
                } else {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(polishing ? (row == nil ? "识别后润色" : "讲义润色") : title).font(.title3.weight(.semibold)).lineLimit(1)
                        Text(polishing ? title : "课程资料 · \(items.count) 份").font(.callout).lineLimit(1).foregroundStyle(.secondary)
                    }
                }
                Spacer()
                if !items.isEmpty {
                    HStack(spacing: 6) {
                        Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                        TextField("搜索资料", text: $filter).textFieldStyle(.plain)
                        if !filter.isEmpty {
                            Button { filter = "" } label: { Image(systemName: "xmark.circle.fill") }.buttonStyle(.plain)
                        }
                    }.padding(6).frame(width: 180).background(.quaternary, in: RoundedRectangle(cornerRadius: 7))
                    importMenu
                }
            }.padding(.horizontal, 18).padding(.vertical, 12)
            Divider()
            if items.isEmpty {
                ContentUnavailableView {
                    Label("添加课程资料", systemImage: "folder.badge.plus")
                } description: {
                    Text("选择 PDF、Markdown、TXT 或整个文件夹。资料只保存在本机。")
                } actions: {
                    HStack {
                        Button("引用原文件…") { add(copy: false) }
                        Button("保存独立副本…") { add(copy: true) }.buttonStyle(.borderedProminent)
                    }
                }
            } else {
                workspace
            }
            if !embedded || busy || !error.isEmpty || !report.isEmpty {
                Divider()
                footer
            }
        }.frame(minWidth: embedded ? 0 : 820, idealWidth: embedded ? nil : 930, maxWidth: embedded ? .infinity : 1240, minHeight: embedded ? 0 : (polishing ? 630 : 560), idealHeight: embedded ? nil : 650, maxHeight: embedded ? .infinity : 900)
        .disabled(busy).interactiveDismissDisabled(busy)
        .onAppear { initialize() }
        .task(id: useAPI) {
            guard polishing else { return }
            if useAPI {
                do { api = try bridge.handoutService().handout; apiError = "" }
                catch { api = nil; apiError = "请在工作台 → AI 服务中配置讲义润色模型和密钥。" }
            } else { await app.agy.refresh(bridge) }
        }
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
        .confirmationDialog(automatic == nil ? "发送给 \(destination)？" : "识别后自动发送给 \(destination)？",
                            isPresented: $confirm, titleVisibility: .visible) {
            Button(automatic == nil ? "发送并生成" : "确认配置") { Task { await submit() } }
        } message: {
            if findPages {
                Text("先在本机提取勾选 PDF 的文字，将各页节选和本讲摘要交给所选模型找页。再提交匹配的\(useAPI && textOnly ? "页面文字" : "原页图片")（最多 12 页）、摘要和附加要求生成补充。共两次调用。未匹配时停止，补充仅存本机，可撤销。")
            } else {
                Text("仅提交所选 PDF 页\(useAPI && textOnly ? "文字" : "图片")、勾选的完整文本和附加要求，以及本讲原摘要。补充只存本机，不改作业、原文或发布内容。重新生成将替换当前补充，可撤销上一次。")
            }
        }
    }

    private var importMenu: some View {
        Menu {
            Button("文件或文件夹 · 保存副本…") { add(copy: true) }
            Button("文件或文件夹 · 引用路径…") { add(copy: false) }
        } label: { Label("导入资料", systemImage: "plus") }.fixedSize()
    }

    private var workspace: some View {
        HStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 12) {
                if polishing {
                    Picker("选页", selection: $findPages) {
                        Text("AI 找页并润色").tag(true)
                        Text("手动填页").tag(false)
                    }.pickerStyle(.segmented).labelsHidden()
                    if findPages {
                        HStack {
                            Text("已选 \(searchIDs.count) 份 PDF").foregroundStyle(.secondary)
                            Spacer()
                            Button("全选 PDF") { searchIDs = Set(items.filter { !$0.text }.map(\.id)) }
                            Button("清空") { searchIDs.removeAll() }
                        }.controlSize(.small)
                    }
                }
                let matches = items.filter { filter.isEmpty || $0.name.localizedCaseInsensitiveContains(filter) }
                ScrollView {
                    LazyVStack(spacing: 2) {
                        ForEach(matches) { item in materialRow(item) }
                        if matches.isEmpty { Text("没有匹配的资料").foregroundStyle(.secondary).padding() }
                    }
                }
                if polishing { options }
            }.padding(12).frame(width: polishing ? 334 : 260).background(.bar)
            Divider()
            VStack(spacing: 0) {
                if let item = items.first(where: { $0.id == selected }) {
                    previewBar(item)
                    Divider()
                }
                if let pdf {
                    MaterialPDF(document: pdf, page: page)
                } else if !plain.isEmpty {
                    ScrollView { Text(plain).textSelection(.enabled).padding() }
                } else {
                    ContentUnavailableView("原页预览", systemImage: "doc.text.magnifyingglass")
                }
            }.frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private var footer: some View {
        HStack {
            if busy { ProgressView().controlSize(.small); Text("正在处理，请稍候…") }
            if error.isEmpty && !report.isEmpty { Text(report).font(.callout) }
            if !error.isEmpty { Text(error).foregroundStyle(.red).font(.callout).textSelection(.enabled) }
            Spacer()
            if let automatic, existing != nil {
                Button("取消自动润色") { automatic(nil); dismiss() }
            }
            if !embedded { Button("关闭") { dismiss() }.keyboardShortcut(.cancelAction) }
            if polishing && !items.isEmpty {
                Button(automatic == nil ? "开始润色" : "保存设置") { confirm = true }
                    .keyboardShortcut(.defaultAction).disabled((findPages ? searchIDs.isEmpty : ranges.isEmpty) || (useAPI ? api == nil || !AIService.validModel(apiModel) : app.agy.catalog[variant] == nil))
            }
        }.padding(16)
    }

    @ViewBuilder private var options: some View {
        Divider()
        Picker("润色服务", selection: $useAPI) {
            Text("Antigravity").tag(false)
            Text("API 服务").tag(true)
        }.pickerStyle(.segmented).labelsHidden()
        HStack {
            Text(destination).font(.callout).lineLimit(1).truncationMode(.middle).help(destination)
            Spacer()
            if !findPages { Text("已选 \(ranges.count) 份").font(.caption).foregroundStyle(.secondary) }
        }
        if useAPI {
            if let api {
                APIModelField(bridge: bridge, value: $overrideModel, placeholder: api.model) {
                    let saved = try bridge.handoutService()
                    guard saved.handout == api else { throw BridgeError(message: "配置已更改，请重新打开。") }
                    return saved
                }
            }
            if !apiError.isEmpty { Text(apiError).font(.caption).foregroundStyle(.orange) }
            Picker("PDF", selection: $textOnly) {
                Text("提取文字").tag(true)
                Text("原页图片（需视觉模型）").tag(false)
            }
        } else if app.agy.catalog[variant] == nil {
            Text("请在工作台的「识别」中重新选择模型。").foregroundStyle(.orange)
        }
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
                    HStack(spacing: 9) {
                        Image(systemName: item.text ? "doc.plaintext" : "doc.richtext")
                            .font(.title3).foregroundStyle(item.text ? Color.secondary : Color.accentColor)
                        VStack(alignment: .leading, spacing: 3) {
                            Text(item.name).lineLimit(1).truncationMode(.middle).fontWeight(.medium)
                            Text(item.text ? item.kind : "\(item.kind) · \(item.count) 页")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer(minLength: 0)
                        if item.preferred { Image(systemName: "star.fill").font(.caption).foregroundStyle(.secondary).help("默认资料") }
                    }.contentShape(Rectangle()).help(item.name)
                }.buttonStyle(.plain)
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
        }.padding(8).background(selected == item.id ? Color.accentColor.opacity(0.14) : Color.clear,
                                in: RoundedRectangle(cornerRadius: 8))
    }

    private func previewBar(_ item: CourseMaterial) -> some View {
        HStack(spacing: 10) {
            Text(item.name).font(.headline).lineLimit(1).truncationMode(.middle)
            Spacer()
            Text(item.reference == nil ? "独立副本" : "引用原文件").font(.caption).foregroundStyle(.secondary)
            if let citation, citation.digest == item.digest {
                Menu("引用页") {
                    ForEach(citation.pages, id: \.self) { number in
                        Button("第 \(number) 页") { page = number + item.offset - 1 }
                    }
                }.fixedSize()
            }
            if !item.text {
                Button { openPreview(item) } label: { Label("用预览打开", systemImage: "arrow.up.forward.app") }
                    .help("在 macOS「预览」中打开这份 PDF")
            }
            Button { editing = true } label: { Image(systemName: "slider.horizontal.3") }
                .help("编辑资料名、类型和页码偏移")
                .popover(isPresented: $editing) { metadata(item).frame(width: 340) }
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
        }.padding(.horizontal, 16).frame(height: 44)
    }

    private func openPreview(_ item: CourseMaterial) {
        guard let appURL = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.apple.Preview") else {
            error = "找不到 macOS「预览」。"
            return
        }
        do {
            _ = try shelf.verified(item)
            NSWorkspace.shared.open([shelf.url(item)], withApplicationAt: appURL, configuration: .init()) { _, failure in
                if let failure { Task { @MainActor in self.error = failure.localizedDescription } }
            }
        } catch { self.error = error.localizedDescription }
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
        useAPI = existing.map { $0.api != nil } ?? (provider == .deepSeek)
        if let existing, let previous = existing.api {
            textOnly = existing.textOnly
            if previous.model != existing.model { overrideModel = existing.model }
        }
        do {
            items = try shelf.load()
            let preferred = items.first(where: \.preferred) ?? items.first
            searchIDs = Set(items.filter { !$0.text }.map(\.id))
            findPages = items.isEmpty || !searchIDs.isEmpty
            if let existing {
                findPages = existing.search != nil
                if let search = existing.search { searchIDs = Set(search.sources.map(\.id)) }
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
                filter = ""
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
            let target = useAPI ? api : nil
            if useAPI && target == nil { throw BridgeError(message: "请先配置 API。") }
            let library = shelf, selected = ranges, model = useAPI ? apiModel : variant, extra = instructions
            let asText = useAPI && textOnly
            var plan: HandoutRequest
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
                    try library.request(selected, model: model, instructions: extra, textOnly: asText)
                }.value
            }
            plan.api = target
            plan.textOnly = asText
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
                                   as: ActionResponse.self, timeout: request?.search == nil ? 960 : 2040, handoutAPI: request?.api != nil)
        guard result.ok else { throw BridgeError(message: result.message ?? result.errorType ?? "未能更新讲义补充。") }
    }
}

extension MaterialShelf {
    init(bridge: Bridge, course: String) {
        self.init(root: URL.applicationSupportDirectory.appending(path: "iCourseNotes/CourseMaterials"),
                  scope: bridge.courseKey, course: course)
    }
}
