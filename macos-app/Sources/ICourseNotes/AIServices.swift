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
    var effort: String?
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

    var usesCLI: Bool { NamedModel.cliNames[kind] != nil }

    func fetchModels(_ bridge: Bridge) throws -> (models: [String: String], efforts: [String: [String]]) {
        if !usesCLI && (!validEndpoint || !validKey) {
            throw BridgeError(message: "请先填写服务地址和密钥。")
        }
        struct Response: Decodable { let models: [String: String]?; let efforts: [String: [String]]?; let message: String? }
        let request = usesCLI ? ["kind": kind] : ["kind": kind, "key": key, "base": base]
        let result: Response = try bridge.exchange("model_catalog.py", in: bridge.projectRoot, request: request, timeout: 35)
        guard let models = result.models, !models.isEmpty else {
            throw BridgeError(message: result.message ?? "未能读取模型列表。")
        }
        return (models, result.efforts ?? [:])
    }
}

struct AISettings: Codable, Equatable, Sendable {
    static let storage = "ICOURSE_AI_SETTINGS"
    static let routes = "ICOURSE_AI_ROUTES"
    static let official = "deepseek"
    var library: ModelLibrary?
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
        if let name = NamedModel.cliNames[id] { return name }
        return id == NamedModel.agent ? "Antigravity" : id == Self.official ? "DeepSeek" : services.first { $0.id == id }?.name ?? "请选择服务"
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
        let preset = library?.choice(task)
        if library != nil && preset == nil { throw BridgeError(message: "请为「\(task.title)」重新选择模型。") }
        let id = preset?.service ?? assignments[task.id] ?? primary
        if let preset, preset.isAgy {
            guard preset.model.range(of: #"^[a-z0-9][a-z0-9._-]{0,95}$"#, options: .regularExpression) != nil else {
                throw BridgeError(message: "请重新选择 Antigravity 模型。")
            }
            return AIService(id: id, kind: id, name: "Antigravity", base: "", model: preset.model)
        }
        var service = try connection(id, key: legacyKey)
        service.model = preset?.model ?? models[task.id] ?? defaultModel(id, task)
        if service.usesCLI || service.kind == "deepseek" { service.effort = preset?.effort }
        if service.usesCLI {
            guard NamedModel.validCLIModel(service.model) else { throw BridgeError(message: "请重新选择本地模型。") }
            return service
        }
        guard service.validKey else { throw BridgeError(message: "「\(task.title)」缺少 \(service.name) 密钥，请填写密钥或更换模型。") }
        guard service.valid else { throw BridgeError(message: "请检查「\(task.title)」的接口地址、模型 ID 和密钥。") }
        return service
    }

    func resolved(_ legacyKey: String?) throws -> String? {
        if library != nil || assignments["handout"] != nil || models["handout"] != nil {
            _ = try service(for: .handout, key: legacyKey)
        }
        // Recognition engines expect exactly their original five routes.
        let tasks = AITask.allCases.filter { $0 != .handout }
        guard library != nil || primary != Self.official || tasks.contains(where: { assignments[$0.id] != nil || models[$0.id] != nil }) else { return nil }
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
        ["antigravity", "deepseek", "claude", "claude code", "codex"].contains(service.name.lowercased()) || existing.contains { $0.id != service.id && $0.name.lowercased() == service.name.lowercased() }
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
                                    models = try await Task.detached { try current.fetchModels(bridge).models.keys.sorted() }.value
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
    let catalog: AgyCatalog
    let officialKey: String?
    @Binding var settings: AISettings
    @State private var editing: AIService?
    @State private var deleting: AIService?
    @State private var testing: Set<String> = []
    @State private var statuses: [String: (ok: Bool, text: String, detail: String?)] = [:]

    var body: some View {
        HStack {
            Label("服务", systemImage: "point.3.connected.trianglepath.dotted").font(.headline)
            Spacer()
            Button { editing = AIService() } label: { Label("添加 API 服务", systemImage: "plus") }
        }
        .onChange(of: officialKey) { _, _ in
            statuses[AISettings.official] = nil
        }
        .sheet(item: $editing) { item in
            ServiceEditor(bridge: bridge, service: item, existing: settings.services) { service in
                statuses[service.id] = nil
                if let index = settings.services.firstIndex(where: { $0.id == service.id }) {
                    settings.services[index] = service
                } else {
                    settings.services.append(service)
                }
            }
        }
        .alert("移除此服务？", isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } })) {
            Button("取消", role: .cancel) {}
            Button("移除", role: .destructive) {
                if let deleting {
                    statuses[deleting.id] = nil
                    settings.remove(deleting)
                }
            }
        } message: { Text("使用该服务的任务将跟随默认服务。请检查分配后保存。") }
        serviceRow(NamedModel.agent, "本机 CLI")
        Divider()
        serviceRow("claude", "本机 CLI")
        Divider()
        serviceRow("codex", "本机 CLI")
        Divider()
        serviceRow(AISettings.official, "官方接口")
        ForEach(settings.services) { service in
            Divider()
            serviceRow(service.id, service.protocolName + " · " + service.model)
        }
    }

    private func serviceRow(_ id: String, _ detail: String) -> some View {
        let isTesting = testing.contains(id)
        let status = statuses[id]
        return HStack(spacing: 11) {
            Image(systemName: (id == NamedModel.agent || NamedModel.cliNames[id] != nil) ? "terminal" : "network").foregroundStyle(.tint)
            Text(settings.title(id)).fontWeight(.medium)
            Text(detail).font(.callout).foregroundStyle(.secondary).lineLimit(1)
            Spacer()
            if isTesting {
                ProgressView().controlSize(.small)
                Text("测试中…").font(.caption).foregroundStyle(.secondary)
            } else if let status {
                Text(status.text)
                    .font(.caption)
                    .foregroundStyle(status.ok ? Color.green : Color.orange)
                    .lineLimit(1)
                    .truncationMode(.tail)
                    .help(status.detail ?? status.text)
            }
            Button("测试连接") { testConnection(id) }
                .buttonStyle(.link)
                .disabled(isTesting)
            if let service = settings.services.first(where: { $0.id == id }) {
                Menu {
                    Button("编辑…") { editing = service }
                    Button("移除…", role: .destructive) { deleting = service }
                        .disabled(settings.library?.entries.contains { $0.service == id } == true)
                } label: { Image(systemName: "ellipsis.circle") }
                .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize().accessibilityLabel("管理" + service.name)
            }
        }
    }

    private func testConnection(_ id: String) {
        guard !testing.contains(id) else { return }
        testing.insert(id)
        statuses[id] = nil
        let isCLI = id == NamedModel.agent || NamedModel.cliNames[id] != nil
        if id == NamedModel.agent {
            let currentBridge = bridge
            let currentCatalog = catalog
            Task { @MainActor in
                defer { testing.remove(id) }
                await currentCatalog.refresh(currentBridge, force: true)
                if currentCatalog.warning.isEmpty {
                    statuses[id] = (true, "已就绪 · \(currentCatalog.catalog.count) 个模型", nil)
                } else {
                    statuses[id] = (false, "未就绪", currentCatalog.warning)
                }
            }
            return
        }
        let target: AIService
        do {
            target = try settings.connection(id, key: officialKey)
            if !isCLI && (!target.validEndpoint || !target.validKey) {
                testing.remove(id)
                statuses[id] = (false, id == AISettings.official ? "请先填写 API Key" : "请检查地址与密钥", nil)
                return
            }
        } catch {
            testing.remove(id)
            let message = (error as? BridgeError)?.message ?? "无法测试"
            statuses[id] = (false, message, message)
            return
        }
        let currentBridge = bridge
        Task { @MainActor in
            defer { testing.remove(id) }
            do {
                let result = try await Task.detached { try target.fetchModels(currentBridge) }.value
                let prefix = isCLI ? "已就绪" : "已连接"
                statuses[id] = (true, "\(prefix) · \(result.models.count) 个模型", nil)
            } catch {
                let message = (error as? BridgeError)?.message ?? "连接失败"
                let short = isCLI ? "未就绪" : "连接失败"
                statuses[id] = (false, short, message)
            }
        }
    }
}

struct ModelChoiceField: View {
    let bridge: Bridge
    @Binding var value: String
    let placeholder: String
    var effort: Binding<String?>?
    @State private var efforts: [String: [String]] = [:]
    let service: () throws -> AIService
    @State private var fetching = false
    @State private var fetched: [String: String] = [:]
    private func label(_ id: String) -> String {
        guard let name = fetched[id], name != id else { return id }
        return name + "  ·  " + id
    }
    @State private var notice = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("模型")
                if fetched.isEmpty {
                    TextField(placeholder, text: $value).textFieldStyle(.roundedBorder)
                } else {
                    Menu {
                        ForEach(fetched.keys.sorted(), id: \.self) { id in
                            Button { value = id } label: {
                                if value == id { Label(label(id), systemImage: "checkmark") }
                                else { Text(label(id)) }
                            }
                        }
                    } label: {
                        Text(value.isEmpty ? "选择模型" : (fetched[value] ?? value))
                            .lineLimit(1).frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                ModelRefreshButton(refreshing: fetching, refresh: fetchModels)
            }
            if let effort {
                let levels = efforts[value] ?? []
                let saved = effort.wrappedValue
                ModelEffortPicker(levels: levels, selection: effort)
                    .onChange(of: value) { _, _ in effort.wrappedValue = nil }
                if !fetching, let saved, let supported = efforts[value], !supported.contains(saved) {
                    Text("目录中没有这个强度，请重新选择或使用默认。").font(.caption).foregroundStyle(.orange)
                }
            }
            if !fetched.isEmpty {
                HStack {
                    Text("调用 ID").font(.caption).foregroundStyle(.secondary)
                    TextField(placeholder, text: $value).textFieldStyle(.plain).font(.caption.monospaced())
                }
                if !value.isEmpty && fetched[value] == nil {
                    Text("当前 ID 未列在目录中，已保留原选择。").font(.caption).foregroundStyle(.orange)
                }
            }
            if !notice.isEmpty { Text(notice).font(.caption).foregroundStyle(.secondary) }
        }.onAppear { fetchModels() }
    }

    private func fetchModels() {
        guard !fetching else { return }
        fetching = true
        notice = ""
        Task {
            defer { fetching = false }
            do {
                let selected = try service()
                let bridge = bridge
                let cacheKey = "ICN.modelCatalog." + selected.id
                if (selected.usesCLI || selected.kind == "deepseek"), fetched.isEmpty {
                    efforts = LocalAccount.current.defaults.dictionary(forKey: cacheKey + ".efforts") as? [String: [String]] ?? [:]
                    fetched = LocalAccount.current.defaults.dictionary(forKey: cacheKey) as? [String: String] ?? [:]
                }
                let names = try await Task.detached { try selected.fetchModels(bridge) }.value
                guard selected == (try service()) else { return }
                efforts = names.efforts
                fetched = names.models.filter { AIService.validModel($0.key) }
                if selected.usesCLI || selected.kind == "deepseek" {
                    LocalAccount.current.defaults.set(efforts, forKey: cacheKey + ".efforts")
                    LocalAccount.current.defaults.set(fetched, forKey: cacheKey)
                }
                notice = ""
            } catch {
                notice = (fetched.isEmpty ? "" : "沿用缓存。") + ((error as? BridgeError)?.message ?? "无法读取模型列表。")
            }
        }
    }
}

extension Bridge {
    func handoutSettings() throws -> (settings: AISettings, key: String?) {
        let saved = try DesktopCredentials(root: projectRoot).read()
        var settings = try AISettings.read(saved)
        let defaults = account.defaults
        let provider = defaults.string(forKey: "recognitionProvider").flatMap(SummaryProvider.init(rawValue:)) ?? .deepSeek
        if settings.library == nil {
            settings.library = ModelLibrary.initial(settings, provider: provider, options: RecognitionOptions(defaults: defaults))
            settings.includeHandoutAlternatives(agy: AgyModel.selection(defaults))
            // Migrated entries have fresh UUIDs on each read. Stabilize only this unsaved copy.
            if var library = settings.library {
                let ids = Dictionary(uniqueKeysWithValues: library.entries.enumerated().map { ($1.id, "legacy-\($0)") })
                library.primary = ids[library.primary] ?? library.primary
                library.tasks = library.tasks.mapValues { ids[$0] ?? $0 }
                for index in library.entries.indices { library.entries[index].id = "legacy-\(index)" }
                settings.library = library
            }
        }
        return (settings, saved[DesktopCredentials.api])
    }

    func handoutService(matching selection: HandoutProfile? = nil) throws -> (service: AIService, profile: HandoutProfile) {
        let (settings, key) = try handoutSettings()
        guard let selection else { return try settings.handoutService(key: key) }
        return try settings.resolveHandout(selection, key: key)
    }
}

extension AISettings {
    // Extend only the temporary copy read for the sheet, never the saved assignments.
    mutating func includeHandoutAlternatives(agy: String) {
        guard var choices = library else { return }
        for id in [NamedModel.agent, Self.official] + services.map(\.id) {
            guard !choices.entries.contains(where: { $0.service == id }) else { continue }
            let model = id == NamedModel.agent ? agy : defaultModel(id, .handout)
            choices.entries.append(NamedModel(name: title(id), service: id, model: model))
        }
        library = choices
    }

    // Keep the saved order and identity, even when a service needs attention.
    // The UI retains neither the service keys nor the editable settings.
    func handoutChoices(key: String?) -> [HandoutChoice] {
        (library?.entries ?? []).map { entry in
            var copy = self
            copy.library?.tasks[AITask.handout.id] = entry.id
            do {
                let profile = try copy.handoutService(key: key).profile
                return HandoutChoice(id: entry.id, name: entry.name, result: .success(profile))
            } catch {
                return HandoutChoice(id: entry.id, name: entry.name, result: .failure(
                    (error as? BridgeError) ?? BridgeError(message: "请检查 AI 服务中的模型设置。")))
            }
        }
    }

    func resolveHandout(_ selection: HandoutProfile, key: String?) throws -> (service: AIService, profile: HandoutProfile) {
        var copy = self
        guard let entry = library?.entries.first(where: { $0.id == selection.id }) else {
            throw BridgeError(message: "已选模型已移除或改名，请重新选择。")
        }
        copy.library?.tasks[AITask.handout.id] = entry.id
        let resolved = try copy.handoutService(key: key)
        guard resolved.profile == selection else {
            throw BridgeError(message: "已选模型或服务发生变化，请重新选择。")
        }
        return resolved
    }

    func handoutService(key: String?) throws -> (service: AIService, profile: HandoutProfile) {
        guard let choice = library?.choice(.handout) else {
            throw BridgeError(message: "请在「我的模型」中选择讲义润色模型。")
        }
        let service = try service(for: .handout, key: key)
        let profile = HandoutProfile(id: choice.id, name: choice.name, model: service.model, api: choice.isAgy ? nil : service.handout)
        return (service, profile)
    }
}

struct HandoutChoice: Identifiable {
    let id: String
    let name: String
    let result: Result<HandoutProfile, BridgeError>
}

struct HandoutProfile: Hashable, Sendable {
    let id: String
    let name: String
    let model: String
    let api: HandoutAPI?

    @MainActor var description: String {
        let service = api?.name ?? "Antigravity"
        return service + " · " + model + (api?.effort.map { " · " + ModelEffortPicker.title($0) } ?? "")
    }

    func matches(_ request: HandoutRequest) -> Bool {
        model == request.model && api == request.api
    }
}

extension AIService {
    var handout: HandoutAPI { .init(id: id, kind: kind, base: base, model: model, name: name, effort: effort) }
}
