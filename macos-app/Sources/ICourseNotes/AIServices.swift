import SwiftUI

enum AITask: String, CaseIterable, Identifiable {
    case summary, review, revision, vision, transcript, handout
    var id: String { rawValue }
    var title: String {
        switch self {
        case .handout: "讲义润色"
        case .summary: "课程摘要"
        case .review: "理论复核"
        case .revision: "笔记修订"
        case .vision: "读图与配图"
        case .transcript: "转录疑点复核"
        }
    }
}

struct AIService: Codable, Identifiable, Equatable, Sendable {
    var id = UUID().uuidString
    var kind = "openai"
    var name = ""
    var base = "https://api.openai.com/v1"
    var key = ""
    var model = ""
    var maxTokens = 16384
    var jsonMode = true
    var completionTokens = false
    var protocolName: String { kind == "anthropic" ? "Anthropic" : "OpenAI" }
    var validEndpoint: Bool {
        guard let url = URLComponents(string: base), let host = url.host, !host.isEmpty,
              url.user == nil, url.password == nil, url.query == nil, url.fragment == nil,
              !base.contains("\\"), !base.contains(where: { $0.isWhitespace }),
              !["/chat/completions", "/messages", "/responses", "/models"].contains(where: { base.trimmingCharacters(in: CharacterSet(charactersIn: "/")).hasSuffix($0) })
        else { return false }
        return url.scheme == "https" || (url.scheme == "http" && ["localhost", "127.0.0.1", "[::1]"].contains(host))
    }
    var validKey: Bool {
        !key.isEmpty && key.utf8.count <= 4096 && key.utf8.allSatisfy { (33...126).contains($0) }
    }
    static func validModel(_ text: String) -> Bool {
        (1...256).contains(text.count) && !text.contains(where: { $0.isWhitespace || $0.isNewline }) &&
            text.rangeOfCharacter(from: .controlCharacters) == nil
    }
    var valid: Bool {
        validEndpoint && validKey && Self.validModel(model) && !name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && (256...131072).contains(maxTokens) && ["openai", "anthropic", "deepseek"].contains(kind)
    }

    func fetchModels(_ bridge: Bridge) throws -> [String] {
        guard validEndpoint && validKey else { throw BridgeError(message: "请检查地址和密钥。") }
        let result: [String: String] = try bridge.exchange("mac_credentials.py", in: bridge.projectRoot,
            request: ["listModels": ["kind": kind, "key": key, "base": base]], timeout: 35)
        guard let raw = result["models"] else {
            throw BridgeError(message: result["status"] == "rejected" ? "密钥被拒绝，请检查权限。" : "未能读取列表，可手动输入模型 ID。")
        }
        return try JSONDecoder().decode([String].self, from: Data(raw.utf8))
    }
}

struct AISettings: Codable, Equatable, Sendable {
    static let storage = "ICOURSE_AI_SETTINGS"
    static let routes = "ICOURSE_AI_ROUTES"
    static let official = "deepseek"
    var services: [AIService] = []
    var primary = AISettings.official
    var assignments: [String: String] = [:]
    var models: [String: String] = [:]

    static func read(_ values: [String: String]) throws -> Self {
        guard let text = values[storage] else { return Self() }
        return try JSONDecoder().decode(Self.self, from: Data(text.utf8))
    }

    func encoded() throws -> String? {
        if self == Self() { return nil }
        return String(decoding: try JSONEncoder().encode(self), as: UTF8.self)
    }

    func title(_ id: String) -> String {
        id == Self.official ? "DeepSeek" : services.first { $0.id == id }?.name ?? "请选择服务"
    }

    mutating func remove(_ service: AIService) {
        services.removeAll { $0.id == service.id }
        if primary == service.id { primary = services.first?.id ?? Self.official }
        for task in AITask.allCases where assignments[task.id] == service.id {
            assignments[task.id] = nil
            models[task.id] = nil
        }
    }

    func service(for task: AITask, key legacyKey: String?) throws -> AIService {
        let id = assignments[task.id] ?? primary
        var service: AIService
        if id == Self.official {
            guard let legacyKey, !legacyKey.isEmpty else {
                throw BridgeError(message: "请为「\(task.title)」选择已配置的服务，或填写 DeepSeek 官方密钥。")
            }
            let model = [.summary, .transcript, .handout].contains(task) ? "deepseek-v4-flash" : "deepseek-flash"
            service = AIService(id: id, kind: "deepseek", name: "DeepSeek", base: "https://api.deepseek.com/v1", key: legacyKey, model: model, maxTokens: 32768)
        } else if let found = services.first(where: { $0.id == id }) {
            service = found
        } else { throw BridgeError(message: "请重新选择「\(task.title)」的服务。") }
        if let override = models[task.id] { service.model = override }
        guard service.valid else { throw BridgeError(message: "请检查「\(task.title)」的接口地址、模型 ID 和密钥。") }
        return service
    }

    func resolved(_ legacyKey: String?) throws -> String? {
        if assignments["handout"] != nil || models["handout"] != nil {
            _ = try service(for: .handout, key: legacyKey)
        }
        // Recognition engines expect exactly their original five routes.
        let tasks = AITask.allCases.filter { $0 != .handout }
        guard primary != Self.official || tasks.contains(where: { assignments[$0.id] != nil || models[$0.id] != nil }) else { return nil }
        var result: [String: AIService] = [:]
        for task in tasks {
            var service = try service(for: task, key: legacyKey)
            service.name = ""
            result[task.id] = service
        }
        return String(decoding: try JSONEncoder().encode(result), as: UTF8.self)
    }
}

private struct ServiceEditor: View {
    let bridge: Bridge
    @State var service: AIService
    let existing: [AIService]
    let save: (AIService) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var models: [String] = []
    @State private var fetching = false
    @State private var feedback = ""
    @State private var cleared = false

    private var duplicate: Bool {
        service.name.lowercased() == "deepseek" || existing.contains { $0.id != service.id && $0.name.lowercased() == service.name.lowercased() }
    }
    private func invalidate() {
        if !service.key.isEmpty { service.key = ""; cleared = true }
        models = []
        feedback = ""
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 15) {
            Text(existing.contains(where: { $0.id == service.id }) ? "编辑服务" : "添加服务").font(.title2.weight(.semibold))
            Picker("协议", selection: $service.kind) {
                Text("OpenAI 兼容").tag("openai")
                Text("Anthropic 兼容").tag("anthropic")
            }.pickerStyle(.segmented).labelsHidden()
            .onChange(of: service.kind) {
                invalidate()
                service.base = service.kind == "openai" ? "https://api.openai.com/v1" : "https://api.anthropic.com"
                service.model = ""
                service.completionTokens = false
            }
            Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 12) {
                GridRow { Text("服务名称"); TextField("例如  课程笔记", text: $service.name) }
                GridRow {
                    Text("接口地址")
                    TextField("Base URL", text: $service.base).onChange(of: service.base) { invalidate() }
                }
                GridRow {
                    Text("API Key")
                    PrivateEntry(title: "仅发送给上方服务", text: $service.key)
                        .onChange(of: service.key) { models = []; feedback = ""; if !service.key.isEmpty { cleared = false } }
                }
                GridRow {
                    Text("默认模型")
                    HStack {
                        TextField("输入模型 ID", text: $service.model)
                        if !models.isEmpty {
                            Menu("选择") {
                                ForEach(models, id: \.self) { value in Button(value) { service.model = value } }
                            }.fixedSize()
                        }
                        Button(fetching ? "读取中…" : "获取模型") {
                            fetching = true
                            let current = service
                            Task {
                                defer { fetching = false }
                                do {
                                    models = try await Task.detached { try current.fetchModels(bridge) }.value
                                    feedback = "已读取 \(models.count) 个模型，请选择或手填。"
                                } catch { feedback = (error as? BridgeError)?.message ?? "无法获取列表，可手填模型 ID。" }
                            }
                        }.disabled(!service.validKey || !service.validEndpoint)
                    }
                }
            }.textFieldStyle(.roundedBorder).controlSize(.large)
            if !service.validEndpoint {
                Text("请使用 HTTPS 基础地址，不含密钥或请求路径。本机服务可用 HTTP。").foregroundStyle(.orange)
            } else if duplicate {
                Text("此名称已使用，请换一个。").foregroundStyle(.orange)
            } else if cleared {
                Text("地址或协议已变化，请重新填写密钥。").foregroundStyle(.orange)
            } else {
                Text(feedback.isEmpty ? "获取列表只向所填地址发送密钥。保存后，选中的服务会收到相应的课程材料。" : feedback)
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            DisclosureGroup("高级设置") {
                VStack(alignment: .leading, spacing: 8) {
                    Picker("输出上限", selection: $service.maxTokens) {
                        ForEach([2048,4096,8192,16384,32768,65536], id: \.self) { Text("\($0) tokens").tag($0) }
                    }
                    if service.kind == "openai" {
                        Toggle("使用 JSON 模式（response_format）", isOn: $service.jsonMode)
                        Toggle("使用 max_completion_tokens", isOn: $service.completionTokens)
                    }
                }.padding(.top, 8)
            }
            HStack {
                Spacer()
                Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("完成") { save(service); dismiss() }.keyboardShortcut(.defaultAction)
                    .disabled(!service.valid || duplicate)
            }
        }.padding(24).frame(width: 506).background(AppTheme.paperBackground).disabled(fetching)
    }
}

struct ServiceList: View {
    let bridge: Bridge
    let accent: Color
    let hasLegacyKey: Bool
    @Binding var settings: AISettings
    @State private var editing: AIService?
    @State private var deleting: AIService?

    var body: some View {
        HStack {
            Label("API 服务", systemImage: "point.3.connected.trianglepath.dotted").font(.headline)
            Spacer()
            Button { editing = AIService() } label: { Label("添加服务", systemImage: "plus") }
        }
        .sheet(item: $editing) { item in
            ServiceEditor(bridge: bridge, service: item, existing: settings.services) { service in
                if let index = settings.services.firstIndex(where: { $0.id == service.id }) {
                    settings.services[index] = service
                } else {
                    if settings.services.isEmpty && !hasLegacyKey && bridge.personal { settings.primary = service.id }
                    settings.services.append(service)
                }
            }
        }
        .alert("移除此服务？", isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } })) {
            Button("取消", role: .cancel) {}
            Button("移除", role: .destructive) { if let deleting { settings.remove(deleting) } }
        } message: { Text("使用该服务的任务将跟随默认服务。请检查分配后保存。") }
        serviceRow(AISettings.official, "官方接口")
        ForEach(settings.services) { service in
            Divider()
            serviceRow(service.id, service.protocolName + " · " + service.model)
        }
    }

    private func serviceRow(_ id: String, _ detail: String) -> some View {
        HStack(spacing: 11) {
            Button { settings.primary = id } label: {
                HStack(spacing: 11) {
                    Image(systemName: settings.primary == id ? "checkmark.circle.fill" : "circle")
                        .font(.title3).foregroundStyle(settings.primary == id ? accent : Color.secondary)
                    VStack(alignment: .leading, spacing: 3) {
                        Text(settings.title(id)).fontWeight(.medium)
                        Text(detail).font(.callout).foregroundStyle(.secondary).lineLimit(1)
                    }
                    Spacer()
                }.contentShape(Rectangle())
            }.buttonStyle(.plain).help("设为默认服务")
            if settings.primary == id { Text("默认").font(.caption).foregroundStyle(.secondary) }
            if let service = settings.services.first(where: { $0.id == id }) {
                Menu {
                    Button("编辑…") { editing = service }
                    Button("移除…", role: .destructive) { deleting = service }
                } label: { Image(systemName: "ellipsis.circle") }
                .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize().accessibilityLabel("管理" + service.name)
            }
        }
    }
}

struct TaskAssignments: View {
    let provider: SummaryProvider
    let catalog: AgyCatalog
    @Binding var options: RecognitionOptions
    private var customized: Bool {
        provider == .gemini ? !options.handoutVariant.isEmpty : !settings.assignments.isEmpty || !settings.models.isEmpty
    }

    @ViewBuilder private var agyRows: some View {
        Text(AITask.summary.title).font(.headline)
        AgyModelPicker(store: catalog, bridge: bridge, variant: $options.variant)
        Divider()
        HStack {
            Text(AITask.handout.title).font(.headline)
            Spacer()
            Toggle("跟随课程摘要", isOn: Binding(get: { options.handoutVariant.isEmpty }, set: {
                options.handoutVariant = $0 ? "" : options.variant
            }))
        }
        if !options.handoutVariant.isEmpty {
            AgyModelPicker(store: catalog, bridge: bridge, variant: $options.handoutVariant)
        }
        Text("本机 agy 负责生成摘要。讲义润色可单独选择模型，也可在润色时临时更改。")
            .font(.callout).foregroundStyle(.secondary)
    }

    let bridge: Bridge
    let officialKey: String?
    @Binding var settings: AISettings
    @State private var expanded = true
    var body: some View {
        DisclosureGroup(isExpanded: $expanded) {
            VStack(alignment: .leading, spacing: 12) {
                if provider == .gemini { agyRows } else { apiRows }
            }.padding(.top, 12)
        } label: {
            HStack {
                Text("按任务分配模型").font(.headline)
                Spacer()
                Text(customized ? "已自定义" : "全部跟随默认").foregroundStyle(.secondary).font(.callout)
            }
        }
    }

    @ViewBuilder private var apiRows: some View {
        ForEach(AITask.allCases) { task in
            HStack {
                Text(task.title).frame(width: 96, alignment: .leading)
                Picker(task.title, selection: Binding(get: { settings.assignments[task.id] ?? "" }, set: { id in
                    settings.assignments[task.id] = id.isEmpty ? nil : id
                    settings.models[task.id] = nil
                })) {
                    Text("跟随默认").tag("")
                    Text("DeepSeek").tag(AISettings.official)
                    ForEach(settings.services) { Text($0.name).tag($0.id) }
                }.labelsHidden().frame(width: 144)
                let value = Binding(get: { settings.models[task.id] ?? "" }, set: {
                    settings.models[task.id] = $0.isEmpty ? nil : $0
                })
                APIModelField(bridge: bridge, value: value, placeholder: "默认模型") {
                    var config = settings
                    config.models[task.id] = nil
                    return try config.service(for: task, key: officialKey)
                }.id(settings.assignments[task.id] ?? settings.primary)
            }
        }
        Text("读图需支持图片输入。语音识别在本机完成，转录疑点复核仅在启用语音复核的任务中使用。")
            .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        Button("全部跟随默认") { settings.assignments = [:]; settings.models = [:] }.buttonStyle(.link)
    }
}

struct APIModelField: View {
    let bridge: Bridge
    @Binding var value: String
    let placeholder: String
    let service: () throws -> AIService
    @State private var fetching = false
    @State private var fetched: [String] = []
    @State private var notice = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack {
                TextField(placeholder, text: $value).textFieldStyle(.roundedBorder)
                if !fetched.isEmpty {
                    Menu("选择") {
                        ForEach(fetched, id: \.self) { id in Button(id) { value = id } }
                    }.fixedSize()
                }
                Button { fetchModels() } label: {
                    if fetching { ProgressView().controlSize(.small) }
                    else { Image(systemName: "arrow.clockwise") }
                }.disabled(fetching).help("从 API 服务获取模型列表，也可以手动输入 ID")
            }
            if !notice.isEmpty { Text(notice).font(.caption).foregroundStyle(.secondary) }
        }
    }

    private func fetchModels() {
        fetching = true
        notice = ""
        fetched = []
        Task {
            defer { fetching = false }
            do {
                let selected = try service()
                let bridge = bridge
                let names = try await Task.detached { try selected.fetchModels(bridge) }.value
                guard selected == (try service()) else { return }
                fetched = names.filter(AIService.validModel)
                if fetched.isEmpty { notice = "没有可用模型，请手动输入 ID。" }
            } catch { notice = error.localizedDescription }
        }
    }
}

extension Bridge {
    func handoutService() throws -> AIService {
        let saved = try DesktopCredentials(root: projectRoot).read()
        return try AISettings.read(saved).service(for: .handout, key: saved[DesktopCredentials.api])
    }
}

extension AIService {
    var handout: HandoutAPI { .init(id: id, kind: kind, base: base, model: model, name: name) }
}
