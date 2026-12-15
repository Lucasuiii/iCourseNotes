import SwiftUI

struct BatchReviewSheet: View {
    struct Item: Decodable, Identifiable {
        let control, courseTitle, summarySha256, reviewVersion: String
        let date, title: String?
        var id: String { control }
    }
    struct Snapshot: Decodable { let items: [Item] }
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var items: [Item] = []
    @State private var selected = Set<String>()
    @State private var working = true
    @State private var confirming = false
    @State private var message = "正在核对本机笔记…"
    @State private var finished = false
    @State private var source: Bridge?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("批量审核").font(.title2.weight(.semibold))
            Text("只勾选已读完的笔记。通过后进入待推送列表，不会自动上传或发送邮件。")
                .foregroundStyle(.secondary)
            if !finished && !items.isEmpty {
                Button(selected.count == items.count ? "取消全选" : "全选待审核") {
                    selected = selected.count == items.count ? [] : Set(items.map(\.id))
                }.disabled(working)
            }
            List(items) { item in
                Toggle(isOn: Binding(get: { selected.contains(item.id) }, set: { checked in
                    if checked { selected.insert(item.id) } else { selected.remove(item.id) }
                })) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(item.courseTitle).fontWeight(.medium)
                        Text([item.date, item.title].compactMap { $0 }.joined(separator: " · "))
                            .font(.callout).foregroundStyle(.secondary)
                    }
                }.toggleStyle(.checkbox).disabled(working || finished).padding(.vertical, 3)
            }
            HStack {
                if working { ProgressView().controlSize(.small) }
                Text(message).foregroundStyle(.secondary)
                Spacer()
                Button(finished ? "完成" : "取消") { dismiss() }.disabled(working)
                if !finished {
                    Button("通过所选（\(selected.count)）…") { confirming = true }
                        .buttonStyle(.borderedProminent).disabled(working || selected.isEmpty)
                }
            }
        }
        .padding(22).frame(width: 560, height: 460)
        .interactiveDismissDisabled(working)
        .task {
            defer { working = false }
            guard let bridge = model.bridge else { message = "工作区不可用"; return }
            source = bridge
            do {
                items = try await bridge.run(["review-list"], as: Snapshot.self).items
                message = items.isEmpty ? "暂无可审核的本机笔记" : "共 \(items.count) 堂"
            } catch { message = error.localizedDescription }
        }
        .alert("确认已阅读并通过这 \(selected.count) 堂笔记？", isPresented: $confirming) {
            Button("取消", role: .cancel) {}
            Button("审核通过") { working = true; Task { await approve() } }
        } message: { Text("逐份核对版本，内容或状态变化的笔记将跳过。") }
    }

    private func approve() async {
        defer { working = false }
        guard let source, source.projectRoot == model.bridge?.projectRoot else {
            message = "工作区已切换，请重新打开"; return
        }
        let targets = items.filter { selected.contains($0.id) }
        var skipped = [Item]()
        for (index, item) in targets.enumerated() {
            message = "正在审核 \(index + 1) / \(targets.count)"
            let result = try? await source.run(["approve", "--control", item.control, "--confirm",
                "--version", item.reviewVersion, "--summary-sha256", item.summarySha256], as: ActionResponse.self)
            if result?.ok != true { skipped.append(item) }
        }
        model.clearNoteCache()
        model.reviewRevision += 1
        await model.refreshPublication()
        await model.loadNotes(syncIfEmpty: false)
        finished = true
        selected = []
        items = skipped
        message = "已通过 \(targets.count - skipped.count) 堂" + (skipped.isEmpty ? "" : " · 列出的 \(skipped.count) 堂未通过，请重新核对")
    }
}

struct ReprocessMenu: View {
    @Environment(AppModel.self) private var model
    @AppStorage("recognitionProvider") private var provider = SummaryProvider.deepSeek
    @AppStorage("recognitionGeminiModel") private var gemini = GeminiModel.hydrogen
    @AppStorage("recognitionGeminiEffort") private var effort = GeminiEffort.medium
    let control: String
    let version: String
    @State private var stage: Stage?
    enum Stage: String, CaseIterable, Identifiable {
        case summary, figures, review
        var id: String { rawValue }
        var label: String {
            switch self {
            case .summary: "重新生成摘要"
            case .figures: "重新配图"
            case .review: "重新理论核验"
            }
        }
        var detail: String {
            switch self {
            case .summary: "沿用转录，重新生成摘要、配图和审核。"
            case .figures: "沿用摘要草稿，重新选图和审核。"
            case .review: "沿用摘要和配图，只重新审核，必要时修订正文。"
            }
        }
    }
    var body: some View {
        Menu("重新处理") {
            ForEach(Stage.allCases) { choice in
                Button(choice.label + "…") { stage = choice }
            }
        }.fixedSize().disabled(model.reprocessing != nil)
        .alert(item: $stage) { choice in
            let name = provider == .gemini ? "Gemini " + gemini.title : "设置中的 API 服务"
            return Alert(title: Text(choice.label + "？"),
                message: Text(choice.detail + "\n使用" + name + "，可能产生费用。成功后替换本机版本，仍需人工审核。"),
                primaryButton: .default(Text("开始处理")) {
                    let variant = provider == .gemini ? gemini.variant(effort) : nil
                    Task { await model.reprocess(control, version: version, variant: variant, stage: choice.rawValue) }
                }, secondaryButton: .cancel(Text("取消")))
        }
    }
}

extension AppModel {
    func reprocess(_ control: String, version: String, variant: String?, stage: String) async {
        guard let bridge, reprocessing == nil else { return }
        reprocessing = control
        defer { reprocessing = nil }
        let args = ["reprocess", "--control", control, "--version", version, "--stage", stage]
            + (variant.map { ["--agy-model", $0] } ?? ["--deepseek"])
        do {
            let result = try await bridge.run(args, as: ActionResponse.self, timeout: 5400)
            guard self.bridge?.projectRoot == bridge.projectRoot else { return }
            if !result.ok { show(result.message ?? "处理未完成，请核对模型调用记录。", error: true); return }
            clearNoteCache()
            reviewRevision += 1
            await loadNotes(syncIfEmpty: false)
            await refreshPublication()
            show("本机笔记已更新，请重新审核")
        } catch { show(error.localizedDescription, error: true) }
    }
}
