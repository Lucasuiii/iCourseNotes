import SwiftUI

/// One confirmed request, owned by the workspace rather than either sheet.
@MainActor @Observable
final class HandoutActivity {
    struct Outcome: Identifiable {
        let row: NoteRow
        let error: String?
        let detail: String
        var id: String { row.id }
    }

    private struct Event: Decodable {
        enum Stage: String, Decodable { case extracting, matching, reading, generating, validating, saving }
        let stage: Stage
        let total, candidates, characters, selected, batch, batches: Int?
    }

    let rows: [NoteRow]
    let modelName: String
    let started = Date()
    private(set) var running = true
    private(set) var stopping = false
    private(set) var outcomes: [Outcome] = []
    private(set) var stage = "准备讲义"
    private(set) var search = ""
    private(set) var selected = 0
    @ObservationIgnored private var fragment = Data()

    init(rows: [NoteRow], modelName: String) {
        self.rows = rows
        self.modelName = modelName
    }

    var current: NoteRow? { running && outcomes.count < rows.count ? rows[outcomes.count] : nil }
    var detail: String {
        [search, selected > 0 ? "选中 \(selected) 页" : ""].filter { !$0.isEmpty }.joined(separator: " · ")
    }
    var successes: Int { outcomes.filter { $0.error == nil }.count }
    func stopAfterLecture() { stopping = true }

    // Pipe reads can split or combine events. Ignore unrelated stderr, including model logs.
    func receive(_ data: Data, rowID: String) {
        guard current?.id == rowID else { return }
        fragment.append(data)
        let prefix = Data("ICN_HANDOUT ".utf8)
        while let end = fragment.firstIndex(of: 10) {
            let line = fragment[..<end]
            fragment.removeSubrange(...end)
            guard line.count < 512, line.starts(with: prefix),
                  let event = try? JSONDecoder().decode(Event.self, from: line.dropFirst(prefix.count)) else { continue }
            switch event.stage {
            case .extracting: stage = "正在提取讲义文字"
            case .matching:
                stage = "模型正在匹配讲义页"
                if let total = event.total, let count = event.candidates, let chars = event.characters {
                    if let batch = event.batch, let batches = event.batches, batches > 1 {
                        stage += " · 第 \(batch) / \(batches) 批"
                    }
                    search = "有效文字 \(total) 页 · 本批 \(count) 页 · 找页请求 \(chars) 字符"
                }
            case .reading: stage = "正在读取匹配页"
            case .generating: stage = "正在生成补充"
            case .validating: stage = "正在核对引用与排版"
            case .saving: stage = "正在保存本机版本"
            }
            if let count = event.selected { selected = count }
        }
        if fragment.count > 512 { fragment.removeAll() }
    }

    func run(_ process: (NoteRow) async throws -> Void) async {
        defer { running = false }
        for row in rows {
            if stopping { break }
            stage = "准备讲义"
            fragment.removeAll()
            search = ""
            selected = 0
            do {
                try await process(row)
                outcomes.append(Outcome(row: row, error: nil, detail: detail))
            } catch {
                outcomes.append(Outcome(row: row, error: error.localizedDescription, detail: detail))
            }
        }
    }
}

extension AppModel {
    func startHandout(_ rows: [NoteRow], plan: HandoutRequest, profile: HandoutProfile) throws {
        guard let bridge, !rows.isEmpty, recognitionStore.polish?.running != true else {
            throw BridgeError(message: "请等当前润色结束后再开始。")
        }
        let job = HandoutActivity(rows: rows, modelName: profile.description)
        recognitionStore.polish = job
        showWorkbench(.recognize)
        Task {
            await job.run { row in
                guard try bridge.handoutService(matching: profile).profile == profile else {
                    throw BridgeError(message: "模型已变化，请重新确认。")
                }
                try await bridge.handout(row, request: plan, selection: profile) { data in
                    DispatchQueue.main.async { job.receive(data, rowID: row.id) }
                }
                clearNoteCache(row.id)
                handoutRevision += 1
            }
            if job.successes > 0 { await loadNotes(syncIfEmpty: false) }
            if recognitionStore.polish === job {
                show("讲义润色完成 \(job.successes) / \(rows.count) 讲", error: job.successes < rows.count)
            }
        }
    }
}

struct HandoutActivityCard: View {
    @Environment(AppModel.self) private var model
    let job: HandoutActivity
    @State private var manual: NoteRow?
    @State private var expanded = false

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Image(systemName: "text.badge.star").foregroundStyle(Color.accentColor).font(.title2)
                VStack(alignment: .leading, spacing: 4) {
                    Text("讲义润色 · " + job.rows[0].courseTitle).font(.headline).lineLimit(1)
                    Text(job.modelName).font(.callout).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer()
                if job.running {
                    Text(job.started, style: .timer).monospacedDigit().foregroundStyle(.secondary).fixedSize()
                    if job.outcomes.count + 1 < job.rows.count {
                        Button(job.stopping ? "本讲结束后停止" : "停止后续课次") { job.stopAfterLecture() }.disabled(job.stopping)
                    }
                } else {
                    Text("成功 \(job.successes) / \(job.rows.count) 讲").monospacedDigit()
                    Button { model.recognitionStore.polish = nil } label: { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.plain).foregroundStyle(.secondary).help("收起润色结果")
                }
            }
            if let row = job.current {
                Divider()
                HStack {
                    ProgressView().controlSize(.small)
                    Text(job.stage).fontWeight(.medium)
                    Spacer()
                    Text("第 \(job.outcomes.count + 1) / \(job.rows.count) 讲").monospacedDigit()
                }
                Text(row.date + "  " + row.title).lineLimit(2)
                if !job.detail.isEmpty { Text(job.detail).font(.callout).foregroundStyle(.secondary) }
                Text("可切换页面，请保持应用运行。").font(.caption).foregroundStyle(.secondary)
            }
            if !job.running && job.outcomes.count < job.rows.count {
                Text("已停止，剩余 \(job.rows.count - job.outcomes.count) 讲未发送。")
            }
            if job.outcomes.count > 3 {
                Button(expanded ? "折叠结果" : "查看全部 \(job.outcomes.count) 讲结果") { expanded.toggle() }.buttonStyle(.link)
            }
            ForEach(job.outcomes.suffix(expanded ? job.outcomes.count : 3)) { outcome in
                Divider()
                result(outcome)
            }
        }
        .padding(18).background(AppTheme.cardBackground, in: RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(AppTheme.cardBorder))
        .sheet(item: $manual) { row in
            if let bridge = model.bridge {
                MaterialPanel(bridge: bridge, course: row.courseId, title: row.courseTitle + " · " + row.date,
                              rows: [row], manualStart: true, hasUnsavedAISettings: model.hasUnsavedAISettings, submitPlan: { plan, profile in
                    try model.startHandout([row], plan: plan, profile: profile)
                    manual = nil
                })
            }
        }
    }

    private func result(_ outcome: HandoutActivity.Outcome) -> some View {
        HStack(alignment: .top) {
            Image(systemName: outcome.error == nil ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                .foregroundStyle(outcome.error == nil ? Color.green : .orange)
            VStack(alignment: .leading, spacing: 5) {
                Text(outcome.row.date + "  " + outcome.row.title).lineLimit(2)
                if !outcome.detail.isEmpty { Text(outcome.detail).font(.caption).foregroundStyle(.secondary) }
                if let error = outcome.error { Text(error).font(.callout).textSelection(.enabled) }
            }
            Spacer()
            if outcome.error == nil {
                Button("查看笔记") {
                    model.selectedNote = model.noteRows.first { $0.id == outcome.id } ?? outcome.row
                    model.showReader()
                }
            } else if !job.running {
                Button("手动选页…") { manual = outcome.row }
            }
        }
    }
}
