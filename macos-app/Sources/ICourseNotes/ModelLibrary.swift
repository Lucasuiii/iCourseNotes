import SwiftUI

struct NamedModel: Identifiable, Codable, Equatable, Sendable {
    static let agent = "antigravity"
    static let cliNames = ["claude": "Claude Code", "codex": "Codex"]
    static func validCLIModel(_ model: String) -> Bool {
        model.range(of: #"^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,159}(?:\[1m\])?$"#, options: .regularExpression) != nil
            && AIService.validModel(model)
    }
    var id = UUID().uuidString
    var name: String
    var service: String
    var model: String
    var effort: String?
    var isAgy: Bool { service == Self.agent }

    @MainActor func detail(_ settings: AISettings, catalog: AgyCatalog) -> String {
        let variant = AgyModel(id: model, label: catalog.label(model))
        let level = isAgy ? variant.effort?.rawValue : effort
        let title = isAgy ? variant.title : model
        return settings.title(service) + " · " + title + (level.map { " · " + ModelEffortPicker.title($0) } ?? "")
    }

    static func draft(service: String, settings: AISettings) -> Self {
        let used = Set(settings.library?.entries.map(\.name) ?? [])
        var index = 1
        while used.contains("模型 \(index)") { index += 1 }
        return Self(name: "模型 \(index)", service: service, model: service == agent
                    ? AgyModel.selection() : settings.defaultModel(service, .summary))
    }
}

struct ModelLibrary: Codable, Equatable, Sendable {
    var entries: [NamedModel]
    var primary: String
    var tasks: [String: String] = [:]

    func choice(_ task: AITask) -> NamedModel? {
        entries.first { $0.id == (tasks[task.id] ?? primary) }
    }

    mutating func remove(_ id: String) {
        guard id != primary else { return }
        entries.removeAll { $0.id == id }
        tasks = tasks.filter { $0.value != id }
    }

    static func initial(_ settings: AISettings, provider: SummaryProvider, options: RecognitionOptions) -> Self {
        if let library = settings.library { return library }
        let agent = provider == .gemini
        let first = NamedModel(name: agent ? "Antigravity" : settings.title(settings.primary),
                               service: agent ? NamedModel.agent : settings.primary,
                               model: agent ? options.variant : settings.defaultModel(settings.primary, .summary))
        var library = Self(entries: [first], primary: first.id)
        for task in AITask.allCases {
            if !agent && settings == AISettings() { continue }
            let service = agent ? NamedModel.agent : settings.assignments[task.id] ?? settings.primary
            let model = agent ? (task == .handout && !options.legacyHandoutVariant.isEmpty ? options.legacyHandoutVariant : options.variant)
                : settings.models[task.id] ?? settings.defaultModel(service, task)
            if service == first.service && model == first.model { continue }
            let entry = library.entries.first { $0.service == service && $0.model == model }
                ?? NamedModel(name: settings.title(service) + " · " + task.title, service: service, model: model)
            if !library.entries.contains(entry) { library.entries.append(entry) }
            library.tasks[task.id] = entry.id
        }
        return library
    }
}

extension AISettings {
    func defaultModel(_ id: String, _ task: AITask) -> String {
        if id == Self.official {
            return "deepseek-flash"
        }
        return services.first { $0.id == id }?.model ?? ""
    }

    func connection(_ id: String, key: String?) throws -> AIService {
        if let name = NamedModel.cliNames[id] {
            return AIService(id: id, kind: id, name: name, base: "")
        }
        if id == Self.official {
            return AIService(id: id, kind: "deepseek", name: "DeepSeek", base: "https://api.deepseek.com/v1",
                             key: key ?? "", model: defaultModel(id, .summary), maxTokens: 32768)
        }
        guard let found = services.first(where: { $0.id == id }) else {
            throw BridgeError(message: "请重新选择模型使用的服务。")
        }
        return found
    }
}

struct ModelLibraryEditor: View {
    let bridge: Bridge
    let catalog: AgyCatalog
    let officialKey: String?
    @Binding var settings: AISettings
    let accent: Color
    @Binding var editing: NamedModel?
    @State private var removing: NamedModel?

    var body: some View {
        if let library = settings.library {
            HStack {
                Label("我的模型", systemImage: "square.stack.3d.up").font(.headline)
                Spacer()
                Button {
                    let id = officialKey == nil ? settings.services.first?.id ?? NamedModel.agent : AISettings.official
                    editing = .draft(service: id, settings: settings)
                } label: { Label("添加模型", systemImage: "plus") }
            }
            ForEach(library.entries) { entry in
                if entry.id != library.entries.first?.id { Divider() }
                HStack {
                    Button { settings.library?.primary = entry.id } label: {
                        Image(systemName: library.primary == entry.id ? "checkmark.circle.fill" : "circle")
                            .font(.title3).foregroundStyle(library.primary == entry.id ? accent : .secondary)
                    }.buttonStyle(.plain).help("设为默认模型")
                    VStack(alignment: .leading, spacing: 3) {
                        Text(entry.name).fontWeight(.medium)
                        Text(entry.detail(settings, catalog: catalog)).font(.callout)
                            .foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                    }
                    Spacer()
                    if library.primary == entry.id { Text("默认").font(.caption).foregroundStyle(.secondary) }
                    Button("编辑…") { editing = entry }.buttonStyle(.link)
                    Button { removing = entry } label: { Image(systemName: "minus.circle") }
                        .buttonStyle(.plain).disabled(library.primary == entry.id).help("移除模型")
                }
            }
            Divider()
            HStack {
                Label("按任务分配模型", systemImage: "list.bullet").font(.headline)
                Spacer()
                Button("全部跟随默认") { settings.library?.tasks = [:] }.buttonStyle(.link)
            }
            ForEach(AITask.allCases) { task in
                HStack {
                    Text(task.title).frame(width: 110, alignment: .leading)
                    Picker(task.title, selection: Binding(get: { settings.library?.tasks[task.id] ?? "" }, set: { id in
                        settings.library?.tasks[task.id] = id.isEmpty ? nil : id
                    })) {
                        Text("跟随默认").tag("")
                        ForEach(library.entries) { Text($0.name).tag($0.id) }
                    }.labelsHidden().frame(width: 182)
                    if let choice = library.choice(task) {
                        Text(choice.detail(settings, catalog: catalog))
                            .font(.callout).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                    }
                }
            }
            Text("「讲义润色」同时用于找页和生成补充。发送原页图片时，请为该任务选择支持读图的模型。「读图与配图」单独设置。保存后用于新任务。").font(.callout).foregroundStyle(.secondary)
                .sheet(item: $editing) { entry in
                    NamedModelEditor(bridge: bridge, catalog: catalog, settings: settings,
                                     officialKey: officialKey, entry: entry) { value in
                        if let index = library.entries.firstIndex(where: { $0.id == value.id }) {
                            settings.library?.entries[index] = value
                        } else { settings.library?.entries.append(value) }
                    }
                }
                .alert("移除这个模型？", isPresented: Binding(get: { removing != nil }, set: { if !$0 { removing = nil } })) {
                    Button("取消", role: .cancel) {}
                    Button("移除", role: .destructive) { if let removing { settings.library?.remove(removing.id) } }
                } message: { Text("使用它的任务将改为跟随默认模型。") }
        }
    }
}

private struct NamedModelEditor: View {
    let bridge: Bridge
    let catalog: AgyCatalog
    let settings: AISettings
    let officialKey: String?
    @State var entry: NamedModel
    let save: (NamedModel) -> Void
    @Environment(\.dismiss) private var dismiss
    private var name: String { entry.name.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var validModel: Bool {
        if entry.isAgy { return catalog.catalog[entry.model] != nil }
        if NamedModel.cliNames[entry.service] != nil { return NamedModel.validCLIModel(entry.model) }
        return AIService.validModel(entry.model)
    }
    private var duplicate: Bool {
        settings.library?.entries.contains { $0.id != entry.id && $0.name.localizedCaseInsensitiveCompare(name) == .orderedSame } == true
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 15) {
            Text("模型配置").font(.title2.bold())
            LabeledContent("名称") { TextField("例如「日常摘要」", text: $entry.name).labelsHidden() }
            Picker("服务", selection: $entry.service) {
                Text("Antigravity · agy").tag(NamedModel.agent)
                Text("Claude Code").tag("claude")
                Text("Codex").tag("codex")
                Text("DeepSeek").tag(AISettings.official)
                ForEach(settings.services) { Text($0.name).tag($0.id) }
            }.onChange(of: entry.service) { _, id in
                entry.effort = nil
                entry.model = entry.isAgy ? AgyModel.selection() : settings.defaultModel(id, .summary)
            }
            if entry.isAgy {
                AgyModelPicker(store: catalog, bridge: bridge, variant: $entry.model)
                Text("调用 ID  " + entry.model).font(.caption.monospaced()).foregroundStyle(.secondary).textSelection(.enabled)
            } else {
                ModelChoiceField(bridge: bridge, value: $entry.model, placeholder: "模型 ID",
                                 effort: NamedModel.cliNames[entry.service] == nil ? nil : $entry.effort) {
                    try settings.connection(entry.service, key: officialKey)
                }.id(entry.service)
            }
            if entry.service == AISettings.official {
                ModelEffortPicker(levels: ["off", "low", "high", "max"], selection: $entry.effort)
                Text(entry.effort == nil
                     ? "默认按任务决定是否思考。手动选择会覆盖所有使用此配置的任务。"
                     : entry.effort == "off" ? "使用此配置的任务将关闭思考，包括摘要和复核。"
                     : "使用此配置的任务都将开启思考。强度越高，耗时和费用可能越高，留给正文的输出额度也可能减少。")
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            if NamedModel.cliNames[entry.service] != nil {
                Text("使用本机 CLI 的登录状态。模型目录可能含账号尚未开通的选项。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if duplicate { Text("这个名称已使用。").foregroundStyle(.orange) }
            HStack {
                Text("完成后请在 AI 服务页保存").font(.caption).foregroundStyle(.secondary)
                Spacer()
                Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("完成") { entry.name = name; save(entry); dismiss() }
                    .keyboardShortcut(.defaultAction)
                    .disabled(duplicate || name.isEmpty || !validModel)
            }
        }.padding(24).frame(width: 550).background(AppTheme.paperBackground)
    }
}
