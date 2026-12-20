import SwiftUI
import UniformTypeIdentifiers

extension MaterialShelf {
    @MainActor func openDocument(_ item: CourseMaterial, failure: @escaping (String) -> Void) {
        Task {
            do {
                try await Task.detached { _ = try verified(item) }.value
                let file = url(item)
                if item.text {
                    if !NSWorkspace.shared.open(file) { failure("无法打开文本文件。") }
                } else if let app = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.apple.Preview") {
                    NSWorkspace.shared.open([file], withApplicationAt: app, configuration: .init()) { _, error in
                        if let error { Task { @MainActor in failure(error.localizedDescription) } }
                    }
                } else { failure("找不到 macOS「预览」。") }
            } catch { failure(error.localizedDescription) }
        }
    }
}

extension HandoutRequest {
    func validateBatch(_ rows: [NoteRow]) throws {
        guard search != nil, !rows.isEmpty, rows.allSatisfy({ $0.courseId == course }),
              Set(rows.map(\.subId)).count == rows.count else {
            throw BridgeError(message: "请选择同一门课程的不同课次，并使用 AI 找页。")
        }
    }
}

struct MaterialPanel: View {
    @Environment(\.dismiss) private var dismiss
    let bridge: Bridge
    let course: String
    let title: String
    var embedded = false
    var rows: [NoteRow] = []
    @State private var progress = ""
    @State private var stopping = false
    @State private var results: [String] = []
    private var batch: Bool { rows.count > 1 }
    var automatic: ((HandoutRequest?) -> Void)?
    var existing: HandoutRequest?
    var completed: () -> Void = {}
    @State private var items: [CourseMaterial] = []
    @State private var selected: UUID?
    @State private var findPages = true
    @State private var searchIDs: Set<UUID> = []
    @State private var ranges: [UUID: String] = [:]
    @State private var instructions = ""
    @State private var busy = false
    @State private var error = ""
    @State private var report = ""
    @State private var removing: CourseMaterial?
    @State private var confirm = false
    @State private var profile: HandoutProfile?
    @State private var choices: [HandoutProfile] = []
    @State private var pickedModel = false
    @State private var configured: HandoutProfile?
    @State private var vision: HandoutProfile?
    @State private var textOnly = true
    private var sendText: Bool { textOnly && (automatic == nil || profile?.api != nil) }
    @State private var editing: CourseMaterial?
    @State private var sortOrder = [KeyPathComparator(\CourseMaterial.name, comparator: .localizedStandard)]
    @State private var filter = ""
    @State private var hoveringDrop = false
    private var shelf: MaterialShelf { MaterialShelf(bridge: bridge, course: course) }
    private var polishing: Bool { !rows.isEmpty || automatic != nil }

    private var destination: String { profile?.description ?? "未配置讲义润色模型" }

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                if embedded {
                    Label("\(items.count) 份资料 · 拖入文件或文件夹以引用原路径", systemImage: "folder")
                        .font(.callout).foregroundStyle(.secondary)
                } else {
                    if polishing {
                        Image(systemName: "text.badge.star").font(.title2).foregroundStyle(Color.accentColor)
                            .frame(width: 36, height: 36).background(Color.accentColor.opacity(0.1), in: RoundedRectangle(cornerRadius: 10))
                    }
                    VStack(alignment: .leading, spacing: 4) {
                        Text(polishing ? (rows.isEmpty ? "识别后润色" : batch ? "批量润色" : "讲义润色") : title).font(.title3.weight(.semibold)).lineLimit(1)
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
                }
                importMenu
            }.padding(.horizontal, 18).padding(.vertical, 12)
            HStack(spacing: 14) {
                materials
                if polishing { options }
            }
            .padding(.horizontal, embedded ? 14 : 20)
            .padding(.bottom, embedded ? 0 : 14)
            if !embedded || busy || !error.isEmpty || !report.isEmpty {
                Divider()
                footer
            }
        }.background(AppTheme.paperBackground)
        .frame(minWidth: embedded ? 0 : (polishing ? 880 : 820), idealWidth: embedded ? nil : 960, maxWidth: embedded ? .infinity : 1240, minHeight: embedded ? 0 : (polishing ? 600 : 560), idealHeight: embedded ? nil : 640, maxHeight: embedded ? .infinity : 900)
        .disabled(busy).interactiveDismissDisabled(busy)
        .overlay {
            if busy && batch {
                VStack(spacing: 14) {
                    ProgressView()
                    Text(progress)
                    Button(stopping ? "本讲完成后停止" : "处理完本讲后停止") { stopping = true }.disabled(stopping)
                }.padding(24).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14))
            }
        }
        .sheet(isPresented: Binding(get: { !results.isEmpty }, set: { if !$0 { results = [] } }), onDismiss: { dismiss() }) {
            VStack(alignment: .leading, spacing: 16) {
                Text("批量润色结果").font(.title2.bold())
                List(results.indices, id: \.self) { index in Text(results[index]).textSelection(.enabled) }
                HStack {
                    Spacer()
                    Button("完成") { results = [] }.keyboardShortcut(.defaultAction)
                }
            }.padding(20).frame(width: 540, height: 380).interactiveDismissDisabled()
        }
        .onAppear { initialize() }
        .confirmationDialog("移除这份课程资料？", isPresented: Binding(get: { removing != nil }, set: { if !$0 { removing = nil } }),
                            presenting: removing) { item in
            Button("移除", role: .destructive) {
                do {
                    try shelf.remove(item)
                    items = try shelf.load()
                    searchIDs.remove(item.id)
                    ranges[item.id] = nil
                    selected = nil
                } catch { self.error = error.localizedDescription }
            }
        } message: { item in
            Text(item.reference == nil ? "删除资料库内的副本。已有补充保留，但引用无法打开。" : "仅解除引用，原文件不受影响。")
        }
        .confirmationDialog(automatic == nil ? "发送给 \(destination)？" : "识别后自动发送给 \(destination)？",
                            isPresented: $confirm, titleVisibility: .visible) {
            Button(automatic == nil ? "发送并生成" : "确认配置") { Task { await submit() } }
        } message: {
            if batch {
                Text("将按顺序处理 \(rows.count) 讲，每讲分别找页和润色，最多调用 \(rows.count * 2) 次。已有补充将被替换，每讲可撤销上一次更新。")
            }
            if findPages {
                Text("先在本机提取勾选 PDF 的文字，将各页节选和本讲摘要交给所选模型找页。再提交匹配的\(sendText ? "页面文字" : "原页图片")（最多 12 页）、摘要和附加要求生成补充。每讲最多两次调用。未匹配时停止，补充仅存本机，可撤销。")
            } else {
                Text("仅提交所选 PDF 页\(sendText ? "文字" : "图片")、勾选的完整文本和附加要求，以及本讲原摘要。补充只存本机，不改作业、原文或发布内容。重新生成将替换当前补充，可撤销上一次。")
            }
        }
    }

    private var materials: some View {
        Group {
            if items.isEmpty {
                VStack(spacing: 12) {
                    Image(systemName: "folder.badge.plus").font(.system(size: 38)).foregroundStyle(Color.accentColor)
                    Text("将资料拖到这里").font(.title3.weight(.semibold))
                    Text("支持 PDF、Markdown、TXT 和文件夹。拖入只记录原路径。")
                        .font(.callout).foregroundStyle(.secondary)
                    Button("选择文件或文件夹…") { add(copy: false) }.buttonStyle(.borderedProminent)
                }.frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                workspace
            }
        }
        .background(AppTheme.cardBackground, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(
            hoveringDrop ? Color.accentColor : AppTheme.cardBorder, lineWidth: hoveringDrop ? 2 : 0.8))
        .contentShape(Rectangle())
        .dropDestination(for: URL.self) { urls, _ in
            guard !busy, !urls.isEmpty, urls.allSatisfy(\.isFileURL) else { return false }
            importFiles(urls, copy: false)
            return true
        } isTargeted: { hoveringDrop = $0 }
    }

    private var importMenu: some View {
        Menu {
            Button("文件或文件夹 · 保存副本…") { add(copy: true) }
            Button("文件或文件夹 · 引用路径…") { add(copy: false) }
        } label: { Label("导入资料", systemImage: "plus") }.fixedSize()
    }

    private var workspace: some View {
        VStack(alignment: .leading, spacing: 12) {
            if polishing {
                HStack {
                    Label("课程资料", systemImage: "folder").font(.headline)
                    Spacer()
                    if batch {
                        Text("逐讲自动找页").foregroundStyle(.secondary)
                    } else {
                        Picker("选页", selection: $findPages) {
                            Text("自动找页").tag(true)
                            Text("手动选页").tag(false)
                        }.pickerStyle(.segmented).labelsHidden().frame(width: 184)
                    }
                }
                HStack {
                    Text(findPages ? "已选 \(searchIDs.count) 份 PDF" : "已选 \(ranges.count) 份资料")
                        .monospacedDigit().foregroundStyle(.secondary)
                    Spacer()
                    if findPages {
                        Button("全选 PDF") { searchIDs = Set(items.filter { !$0.text }.map(\.id)) }
                        Button("清空") { searchIDs.removeAll() }.disabled(searchIDs.isEmpty)
                    }
                }.buttonStyle(.link).font(.callout)
            }
            fileTable
            if polishing {
                Text(findPages ? "根据摘要匹配讲义页。使用文本资料时请手动选页。" : "填写印刷页码，每讲最多 24 页。勾选的文本将全文发送。")
                    .font(.callout).foregroundStyle(.secondary)
            }
        }.padding(polishing ? 16 : 12)
    }

    private var fileTable: some View {
        let matches = items.filter { filter.isEmpty || $0.name.localizedCaseInsensitiveContains(filter) }
        let sorted = matches.sorted(using: sortOrder)
        return Group {
            if polishing {
                Table(sorted, selection: $selected, sortOrder: $sortOrder) {
                    TableColumn("资料名称", value: \.name) { item in fileLabel(item) }
                    TableColumn(findPages ? "找页" : "选用 / 印刷页") { item in
                        HStack {
                            selectionCell(item)
                            Spacer()
                            actionsMenu(item)
                        }
                    }.width(findPages ? 82 : 186)
                }
            } else {
                Table(sorted, selection: $selected, sortOrder: $sortOrder) {
                    TableColumn("名称", value: \.name) { item in fileLabel(item) }
                    TableColumn("类别", value: \.kind).width(70)
                    TableColumn("页数", value: \.count) { item in
                        Text(item.text ? "—" : String(item.count)).monospacedDigit()
                    }.width(55)
                    TableColumn("存储") { item in
                        Text(item.reference == nil ? "独立副本" : "引用路径")
                    }.width(76)
                    TableColumn("") { item in actionsMenu(item) }.width(34)
                }
            }
        }
        .environment(\.defaultMinListRowHeight, polishing ? 46 : 28)
        .scrollContentBackground(.hidden)
        .alternatingRowBackgrounds(.disabled)
        .contextMenu(forSelectionType: UUID.self) { ids in
            if let item = matches.first(where: { ids.contains($0.id) }) { fileActions(item) }
        } primaryAction: { ids in
            if let item = matches.first(where: { ids.contains($0.id) }) { open(item) }
        }
        .overlay { if matches.isEmpty { Text("没有匹配的资料").foregroundStyle(.secondary) } }
        .sheet(item: $editing) { original in
            VStack {
                if let current = items.first(where: { $0.id == original.id }) { metadata(current) }
                Button("完成") { editing = nil }.keyboardShortcut(.defaultAction)
            }.padding().frame(width: 395)
        }
    }

    private func actionsMenu(_ item: CourseMaterial) -> some View {
        Menu { fileActions(item) } label: { Image(systemName: "ellipsis.circle") }
            .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
    }

    private func fileLabel(_ item: CourseMaterial) -> some View {
        HStack(spacing: 9) {
            Image(nsImage: NSWorkspace.shared.icon(forFile: shelf.url(item).path))
                .resizable().frame(width: polishing ? 28 : 20, height: polishing ? 28 : 20)
            VStack(alignment: .leading, spacing: 3) {
                Text(item.name).lineLimit(1).truncationMode(.middle)
                if polishing {
                    Text([item.kind, item.text ? "全文" : "\(item.count) 页", item.reference == nil ? "独立副本" : "引用路径"].joined(separator: "  ·  "))
                        .font(.caption).foregroundStyle(.secondary)
                }
            }.padding(.vertical, polishing ? 6 : 0)
            if item.preferred { Image(systemName: "star.fill").foregroundStyle(.orange) }
        }.help(shelf.url(item).path)
    }

    @ViewBuilder private func selectionCell(_ item: CourseMaterial) -> some View {
        if findPages {
            if !item.text {
                Toggle("搜索", isOn: Binding(get: { searchIDs.contains(item.id) }, set: { on in
                    if on { searchIDs.insert(item.id) } else { searchIDs.remove(item.id) }
                })).labelsHidden()
            }
        } else {
            HStack {
                Toggle("使用", isOn: Binding(get: { ranges[item.id] != nil }, set: { on in
                    ranges[item.id] = on ? "" : nil
                })).labelsHidden()
                if ranges[item.id] != nil {
                    if item.text { Text("全文") }
                    else {
                        TextField("例 12–18, 23", text: Binding(get: { ranges[item.id] ?? "" },
                                                           set: { ranges[item.id] = $0 })).textFieldStyle(.roundedBorder)
                    }
                }
            }
        }
    }

    private var footer: some View {
        HStack {
            if busy { ProgressView().controlSize(.small); Text("正在处理，请稍候…") }
            else if polishing && error.isEmpty && report.isEmpty {
                Label("补充仅保存在本机，可撤销", systemImage: "lock").font(.callout).foregroundStyle(.secondary)
            }
            if error.isEmpty && !report.isEmpty { Text(report).font(.callout) }
            if !error.isEmpty { Text(error).foregroundStyle(.red).font(.callout).textSelection(.enabled) }
            Spacer()
            if let automatic, existing != nil {
                Button("取消自动润色") { automatic(nil); dismiss() }
            }
            if !embedded { Button("关闭") { dismiss() }.keyboardShortcut(.cancelAction) }
            if polishing && !items.isEmpty {
                Button(automatic == nil ? (batch ? "润色 \(rows.count) 讲" : "开始润色") : "保存设置") { confirm = true }
                    .buttonStyle(.borderedProminent).controlSize(.large)
                    .keyboardShortcut(.defaultAction).disabled((findPages ? searchIDs.isEmpty : ranges.isEmpty) || profile == nil)
            }
        }.padding(16)
    }

    private var options: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Label("润色设置", systemImage: "slider.horizontal.3").font(.headline)
                if automatic == nil || profile?.api != nil {
                    VStack(alignment: .leading, spacing: 7) {
                        Text("PDF 内容").font(.callout.weight(.medium))
                        Picker("PDF 内容", selection: $textOnly) {
                            Text("提取文字").tag(true)
                            Text("原页图片").tag(false)
                        }.pickerStyle(.segmented).labelsHidden()
                        .onChange(of: textOnly) { _, text in
                            guard automatic == nil, !pickedModel, let vision, let configured else { return }
                            profile = text ? configured : vision
                        }
                    }
                }
                VStack(alignment: .leading, spacing: 7) {
                    Text(sendText ? "润色模型" : "读图与润色模型").font(.callout.weight(.medium))
                    if automatic == nil && !choices.isEmpty {
                        Picker("本次模型", selection: Binding(get: { profile }, set: { profile = $0; pickedModel = true; error = "" })) {
                            if profile == nil { Text("请选择模型").tag(nil as HandoutProfile?) }
                            ForEach(choices, id: \.self) { choice in
                                Text(choice.name + (choice == vision ? " · 读图" : "") + (choice == configured ? " · 默认润色" : ""))
                                    .tag(Optional(choice))
                            }
                        }.labelsHidden().controlSize(.large).frame(maxWidth: .infinity, alignment: .leading)
                    } else if let profile {
                        Text(profile.name).font(.headline)
                    }
                    Text(destination).font(.callout).foregroundStyle(.secondary)
                        .lineLimit(3).truncationMode(.middle).help(destination)
                    if !sendText {
                        Label("请使用支持图片的模型", systemImage: "photo").font(.caption).foregroundStyle(.secondary)
                    }
                }
                Divider()
                HStack {
                    Text("附加要求").font(.callout.weight(.medium))
                    Spacer()
                    Button("填入课程提示词", action: fillInstructions).buttonStyle(.link).font(.caption)
                }
                TextField("例如，补全证明中省略的步骤", text: $instructions, axis: .vertical)
                    .lineLimit(4...8).textFieldStyle(.plain).padding(10)
                    .background(AppTheme.paperBackground, in: RoundedRectangle(cornerRadius: 8))
                    .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(AppTheme.cardBorder))
                if automatic == nil {
                    Text("仅本次生效。可在「AI 服务 → 我的模型」添加更多模型。")
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
            }.padding(18).frame(maxWidth: .infinity, alignment: .leading)
        }.frame(width: 286)
        .background(AppTheme.sidebarBackground, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(AppTheme.cardBorder))
    }

    private func fillInstructions() {
        Task {
            do {
                let snapshot = try await bridge.run(["summary-prompts-get"], as: SummaryPromptsSnapshot.self)
                guard let text = snapshot.courseInstructions[course]?.instructions, !text.isEmpty else {
                    throw BridgeError(message: "本课程尚未设置提示词。")
                }
                instructions = text
            } catch { self.error = error.localizedDescription }
        }
    }

    private func open(_ item: CourseMaterial) {
        shelf.openDocument(item) { error = $0 }
    }

    @ViewBuilder private func fileActions(_ item: CourseMaterial) -> some View {
        Button(item.text ? "打开" : "用「预览」打开") { open(item) }
        Button("编辑资料信息…") { editing = item }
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
                        selected = item.id
                    } catch { self.error = error.localizedDescription }
                }
            }
        }
        Button("在 Finder 中显示") { NSWorkspace.shared.activateFileViewerSelecting([shelf.url(item)]) }
        Button("移除…", role: .destructive) { removing = item }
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
        if polishing {
            do {
                let (settings, key) = try bridge.handoutSettings()
                if automatic == nil {
                    choices = settings.handoutChoices(key: key)
                    if settings.library?.tasks[AITask.vision.id] != nil, let choice = settings.library?.choice(.vision) {
                        vision = choices.first { $0.name == choice.name && $0.model == choice.model }
                    }
                }
                configured = try settings.handoutService(key: key).profile
                profile = configured
                if configured?.api == nil {
                    textOnly = false
                    if let vision { profile = vision }
                }
            } catch {
                self.error = error.localizedDescription
            }
        }
        if let existing, existing.api != nil { textOnly = existing.textOnly }
        do {
            items = try shelf.load()
            let preferred = items.first(where: \.preferred) ?? items.first
            searchIDs = Set(items.filter { !$0.text }.map(\.id))
            findPages = batch || items.isEmpty || !searchIDs.isEmpty
            if let existing {
                findPages = existing.search != nil
                if let search = existing.search { searchIDs = Set(search.sources.map(\.id)) }
                instructions = existing.instructions
                for (id, pages) in Dictionary(grouping: existing.pages, by: \.id) {
                    ranges[id] = pages.map { String($0.number) }.joined(separator: ", ")
                }
            } else if polishing, let preferred { ranges[preferred.id] = "" }
        } catch { self.error = error.localizedDescription }
    }

    private func add(copy: Bool) {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = true
        panel.message = "可多选文件或文件夹，递归导入 PDF、MD、TXT，跳过重复内容。"
        panel.allowedContentTypes = [.folder, .pdf, .plainText, UTType(filenameExtension: "md") ?? .text]
        guard panel.runModal() == .OK else { return }
        importFiles(panel.urls, copy: copy)
    }

    private func importFiles(_ urls: [URL], copy: Bool) {
        guard !busy else { return }
        let library = shelf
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
                selected = first.id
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
            guard let profile, try bridge.handoutService(matching: automatic == nil ? profile : nil).profile == profile else {
                throw BridgeError(message: "讲义润色配置已更改，请重新打开。")
            }
            let library = shelf, selected = ranges, model = profile.model, extra = instructions
            let asText = sendText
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
            plan.api = profile.api
            plan.textOnly = asText
            if let automatic { automatic(plan) }
            if batch {
                try plan.validateBatch(rows)
                var lines: [String] = []
                var succeeded = 0
                for (index, row) in rows.enumerated() {
                    if stopping { break }
                    let label = "\(row.date) \(row.title)"
                    progress = "\(index + 1) / \(rows.count) · \(label)"
                    do {
                        guard try bridge.handoutService(matching: automatic == nil ? profile : nil).profile == profile else {
                            lines.append("模型配置已变更，剩余课次未发送。")
                            break
                        }
                        try await bridge.handout(row, request: plan, selection: profile)
                        succeeded += 1
                        lines.append("已完成 · " + label)
                    } catch {
                        lines.append("未完成 · " + label + " · " + error.localizedDescription)
                    }
                }
                if stopping && lines.count < rows.count { lines.append("已停止，剩余 \(rows.count - lines.count) 讲未发送。") }
                if succeeded > 0 { completed() }
                results = ["已完成 \(succeeded) / \(rows.count) 讲"] + lines
                return
            }
            if let row = rows.first {
                try await bridge.handout(row, request: plan, selection: profile)
                completed()
            }
            dismiss()
        } catch { self.error = error.localizedDescription }
    }
}

extension Bridge {
    func handout(_ row: NoteRow, request: HandoutRequest?, selection: HandoutProfile? = nil) async throws {
        var args = ["handout", request == nil ? "undo" : "generate", "--sub-id", row.subId]
        if let control = row.control { args += ["--control", control] }
        if row.isExternal { args.append("--external") }
        let result = try await run(args, input: try request.map { try JSONEncoder().encode($0) },
                                   as: ActionResponse.self, timeout: request?.search == nil ? 960 : 2040, handoutAPI: request?.api != nil, selection: selection)
        guard result.ok else { throw BridgeError(message: result.message ?? result.errorType ?? "未能更新讲义补充。") }
    }
}

extension MaterialShelf {
    init(bridge: Bridge, course: String) {
        self.init(root: URL.applicationSupportDirectory.appending(path: "iCourseNotes/CourseMaterials"),
                  scope: bridge.courseKey, course: course)
    }
}
