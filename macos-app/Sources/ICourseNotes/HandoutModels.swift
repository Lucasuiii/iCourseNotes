import SwiftUI

struct HandoutModel: Identifiable {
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

struct HandoutModelPicker: View {
    let bridge: Bridge
    @Binding var variant: String
    @Binding var available: Bool
    @AppStorage("handoutCatalog") private var cache = Data()
    @AppStorage("handoutCatalogTime") private var updated = 0.0
    @State private var refreshing = false
    @State private var warning = ""

    private var catalog: [String: String] {
        (try? JSONDecoder().decode([String: String].self, from: cache)) ?? HandoutModel.fallback
    }

    var body: some View {
        let groups = Dictionary(grouping: catalog.map { HandoutModel(id: $0.key, label: $0.value) }, by: \.family)
        let current = HandoutModel(id: variant, label: catalog[variant] ?? variant)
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
            Button { Task { await refresh() } } label: {
                if refreshing { ProgressView().controlSize(.small) }
                else { Image(systemName: "arrow.clockwise") }
            }.disabled(refreshing).help("从 agy 更新模型列表")
        }
        if current.effort != nil && !choices.isEmpty {
            Picker("强度", selection: $variant) {
                ForEach(GeminiEffort.allCases) { level in
                    if let item = choices.first(where: { $0.effort == level }) {
                        Text(level.title).tag(item.id)
                    }
                }
                if catalog[variant] == nil { Text("不可用").tag(variant) }
            }.pickerStyle(.segmented)
        }
        if !available {
            Text("此模型或强度已不可用，请重新选择。").font(.caption).foregroundStyle(.orange)
        } else if !warning.isEmpty {
            Text(warning).font(.caption).foregroundStyle(.secondary)
        }
        Color.clear.frame(height: 0)
            .onChange(of: catalog[variant] != nil, initial: true) { available = catalog[variant] != nil }
            .task {
                if Date.now.timeIntervalSince1970 - updated > 3600 || catalog[variant] == nil { await refresh() }
            }
    }

    private func refresh() async {
        guard !refreshing else { return }
        refreshing = true
        defer { refreshing = false }
        do {
            let response = try await bridge.run(["agy-models"], as: ModelList.self, timeout: 30)
            guard let models = response.models, !models.isEmpty else {
                throw BridgeError(message: response.message ?? "无法更新模型。")
            }
            cache = try JSONEncoder().encode(models)
            updated = Date.now.timeIntervalSince1970
            warning = ""
        } catch { warning = "更新失败，沿用本地列表。\(error.localizedDescription)" }
    }
}
