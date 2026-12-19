import SwiftUI

struct AgyModel: Identifiable {
    static let key = "agyVariant"

    static func selection(_ defaults: UserDefaults = LocalAccount.current.defaults) -> String {
        if let saved = defaults.string(forKey: key) { return saved }
        if let name = defaults.string(forKey: "recognitionGeminiModel"), let model = GeminiModel(rawValue: name) {
            let effort = defaults.string(forKey: "recognitionGeminiEffort").flatMap(GeminiEffort.init) ?? .medium
            return model.variant(effort)
        }
        return defaults.string(forKey: "handoutModel") ?? GeminiModel.hydrogen.variant(.medium)
    }

    let id: String
    let family: String
    let title: String
    let effort: GeminiEffort?

    init(id: String, label: String) {
        self.id = id
        let level = id.split(separator: "-").last.flatMap { GeminiEffort(rawValue: String($0)) }
        effort = level
        family = level.map { String(id.dropLast($0.rawValue.count + 1)) } ?? id
        title = level == nil ? label : label.components(separatedBy: " (").first ?? label
    }

    static let fallback = Dictionary(uniqueKeysWithValues: GeminiModel.allCases.flatMap { model in
        model.efforts.map { (model.variant($0), "Gemini " + model.title) }
    })
}

private struct ModelList: Decodable {
    let models: [String: String]?
    let message: String?
}

@MainActor @Observable
final class AgyCatalog {
    private let defaults = LocalAccount.current.defaults
    private(set) var refreshing = false
    private(set) var warning = ""
    private var updated = LocalAccount.current.defaults.double(forKey: "handoutCatalogTime")
    private(set) var catalog = LocalAccount.current.defaults.data(forKey: "handoutCatalog")
        .flatMap { try? JSONDecoder().decode([String: String].self, from: $0) } ?? AgyModel.fallback

    func label(_ variant: String) -> String { catalog[variant] ?? variant }

    func refresh(_ bridge: Bridge, force: Bool = false) async {
        guard !refreshing, force || Date.now.timeIntervalSince1970 - updated > 3600 else { return }
        refreshing = true
        defer { refreshing = false }
        do {
            let response = try await bridge.run(["agy-models"], as: ModelList.self, timeout: 30)
            guard let models = response.models, !models.isEmpty else {
                throw BridgeError(message: response.message ?? "无法更新模型。")
            }
            defaults.set(try JSONEncoder().encode(models), forKey: "handoutCatalog")
            catalog = models
            updated = Date.now.timeIntervalSince1970
            defaults.set(updated, forKey: "handoutCatalogTime")
            warning = ""
        } catch { warning = "更新失败，沿用本地列表。\(error.localizedDescription)" }
    }
}

struct ModelRefreshButton: View {
    let refreshing: Bool
    let refresh: () -> Void

    var body: some View {
        Button(action: refresh) {
            if refreshing { ProgressView().controlSize(.small) }
            else { Image(systemName: "arrow.clockwise") }
        }.disabled(refreshing).help("刷新模型目录").accessibilityLabel("刷新模型目录")
    }
}

struct ModelEffortPicker: View {
    let levels: [String]
    @Binding var selection: String?
    var showsDefault = true

    static func title(_ level: String) -> String {
        if level == "off" { return "关闭" }
        return level == "xhigh" ? "XHigh" : level.capitalized
    }

    var body: some View {
        Picker("推理强度", selection: $selection) {
            if showsDefault { Text("默认").tag(String?.none) }
            ForEach(levels, id: \.self) { level in
                Text(Self.title(level)).tag(Optional(level))
            }
            if let selection, !levels.contains(selection) {
                Text(Self.title(selection) + " (?)").tag(Optional(selection))
            }
        }.pickerStyle(.segmented).disabled(levels.isEmpty && selection == nil)
    }
}

struct AgyModelPicker: View {
    let store: AgyCatalog
    let bridge: Bridge
    @Binding var variant: String

    private var catalog: [String: String] { store.catalog }

    var body: some View {
        let groups = Dictionary(grouping: catalog.map { AgyModel(id: $0.key, label: $0.value) }, by: \.family)
        let current = AgyModel(id: variant, label: catalog[variant] ?? variant)
        let choices = groups[current.family] ?? []
        HStack {
            Picker("模型", selection: Binding(get: { current.family }, set: { family in
                guard let options = groups[family] else { return }
                variant = (options.first { $0.effort == current.effort }
                    ?? options.first { $0.effort == .medium } ?? options[0]).id
            })) {
                if choices.isEmpty { Text(variant).tag(current.family) }
                ForEach(groups.keys.sorted(), id: \.self) { family in
                    Text(groups[family]?.first?.title ?? family).tag(family)
                }
            }
            ModelRefreshButton(refreshing: store.refreshing) {
                Task { await store.refresh(bridge, force: true) }
            }
        }
        .task { await store.refresh(bridge, force: true) }
        if current.effort != nil && !choices.isEmpty {
            let levels = GeminiEffort.allCases.filter { level in choices.contains { $0.effort == level } }
            ModelEffortPicker(levels: levels.map(\.rawValue), selection: Binding(
                get: { current.effort?.rawValue },
                set: { level in
                    if let item = choices.first(where: { $0.effort?.rawValue == level }) { variant = item.id }
                }), showsDefault: false)
        }
        if catalog[variant] == nil {
            Text("此模型或强度已不可用，请重新选择。").font(.caption).foregroundStyle(.orange)
        } else if !store.warning.isEmpty {
            Text(store.warning).font(.caption).foregroundStyle(.secondary)
        }
    }
}
