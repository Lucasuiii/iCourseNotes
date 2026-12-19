import AppKit
import SwiftUI

struct ExportOptions {
    var markdown = false
    var annotations = true
    var handouts = true
    var images = true
    var transcript = false

    func payload(_ source: Data) throws -> Data {
        guard !handouts || !images else { return source }
        guard var note = try JSONSerialization.jsonObject(with: source) as? [String: Any],
              var summary = note["summary"] as? String else { throw BridgeError(message: "笔记数据无效") }
        if !handouts {
            summary = summary.replacingOccurrences(of: #"<div class="handout-supplement">[\s\S]*?</div>"#,
                                                   with: "", options: .regularExpression)
            note["handout_citations"] = nil
            note["handout_edition"] = nil
        }
        if !images {
            summary = MarkdownExporter.figureRefRegex.stringByReplacingMatches(
                in: summary, range: NSRange(summary.startIndex..., in: summary), withTemplate: "")
            note["figures"] = nil
            note["summary_figures"] = nil
        }
        note["summary"] = summary
        return try JSONSerialization.data(withJSONObject: note)
    }
}

extension AppModel {
    func exportCurrent(_ row: NoteRow, payload: Data, options: ExportOptions) async {
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.pdf]
        panel.nameFieldStringValue = PDFExporter.fileName(row)
        guard panel.runModal() == .OK, let url = panel.url else { return }
        exporting = (0, 1, "PDF")
        defer { exporting = nil }
        do {
            try await exporter.export(options.payload(payload), to: url, transcript: options.transcript,
                                      annotations: annotations(for: row),
                                      includeAnnotations: options.annotations)
            show("已导出 \(url.lastPathComponent)")
            NSWorkspace.shared.activateFileViewerSelecting([url])
        } catch { show(error.localizedDescription, error: true) }
    }

    func exportBatch(_ rows: [NoteRow], title: String, merged: Bool, options: ExportOptions) async {
        var folder: URL?, mergedURL: URL?
        if merged {
            let panel = NSSavePanel()
            panel.allowedContentTypes = [.pdf]
            panel.nameFieldStringValue = "\(title).pdf"
            guard panel.runModal() == .OK, let url = panel.url else { return }
            mergedURL = url
        } else {
            let panel = NSOpenPanel()
            panel.canChooseDirectories = true; panel.canChooseFiles = false; panel.canCreateDirectories = true
            panel.prompt = "导出到这里"
            guard panel.runModal() == .OK, let url = panel.url else { return }
            folder = url
        }
        exporting = (0, rows.count, "PDF")
        defer { exporting = nil }
        let groupedAnns = Dictionary(grouping: annotations, by: \.lectureKey)
        do {
            var items: [PDFExporter.Item] = []
            for row in rows { items.append(.init(row: row, payload: try options.payload(await fetchNote(row)))) }
            let files = try await exporter.exportBatch(items, folder: folder, merged: mergedURL,
                                                       transcript: options.transcript, includeAnnotations: options.annotations,
                                                       annotationsByLecture: groupedAnns) { done in
                self.exporting = (done, rows.count, "PDF")
            }
            show(merged ? "已合并导出 \(rows.count) 堂" : "已导出 \(files.count) 个 PDF")
            NSWorkspace.shared.activateFileViewerSelecting(merged ? files : [folder!])
        } catch { show(error.localizedDescription, error: true) }
    }

    func exportCurrentMarkdown(_ row: NoteRow, payload: Data, options: ExportOptions) async {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true; panel.canChooseFiles = false; panel.canCreateDirectories = true
        panel.prompt = "导出到这里"
        panel.message = "将创建以该堂课命名的文件夹，内含 Markdown 文档及所选内容"
        guard panel.runModal() == .OK, let folder = panel.url else { return }
        exporting = (0, 1, "Markdown")
        defer { exporting = nil }
        do {
            let result = try MarkdownExporter.exportSingle(row, payload: options.payload(payload),
                                                           annotations: annotations(for: row),
                                                           includeAnnotations: options.annotations,
                                                           into: folder)
            let figSuffix = result.figures > 0 ? "（含 \(result.figures) 张配图）" : ""
            show("已导出 \(result.folder.lastPathComponent)\(figSuffix)")
            NSWorkspace.shared.activateFileViewerSelecting([result.folder])
        } catch { show(error.localizedDescription, error: true) }
    }

    func exportBatchMarkdown(_ rows: [NoteRow], title: String, scope: MarkdownExporter.Scope, options: ExportOptions) async {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true; panel.canChooseFiles = false; panel.canCreateDirectories = true
        panel.prompt = "导出到这里"
        panel.message = "将在所选位置创建「\(title)」文件夹并按子目录分组导出"
        guard panel.runModal() == .OK, let folder = panel.url else { return }
        exporting = (0, rows.count, "Markdown")
        defer { exporting = nil }
        let groupedAnns = Dictionary(grouping: annotations, by: \.lectureKey)
        do {
            var items: [MarkdownExporter.Item] = []
            for (i, row) in rows.enumerated() {
                self.exporting = (i, rows.count, "Markdown")
                items.append(.init(row: row, payload: try options.payload(await fetchNote(row))))
            }
            let result = try MarkdownExporter.exportBatch(items, title: title, scope: scope,
                                                          includeAnnotations: options.annotations,
                                                          annotationsByLecture: groupedAnns,
                                                          into: folder) { done in
                self.exporting = (done, rows.count, "Markdown")
            }
            let figSuffix = result.figures > 0 ? "、\(result.figures) 张配图" : ""
            show("已导出 \(result.files.count) 份 Markdown\(figSuffix)")
            NSWorkspace.shared.activateFileViewerSelecting([result.folder])
        } catch { show(error.localizedDescription, error: true) }
    }

    func exportAnnotationsChecklist(format: String, title: String = "课程标记与疑点汇总",
                                    subset: [NoteAnnotation]? = nil, rawItemsJSON: String? = nil) async {
        let targetItems = subset ?? annotations
        guard !targetItems.isEmpty || rawItemsJSON != nil else {
            show("暂无可导出的个人标记")
            return
        }
        let panel = NSSavePanel()
        let isPDF = format == "pdf"
        panel.nameFieldStringValue = MarkdownExporter.sanitizePathComponent(title) + (isPDF ? ".pdf" : ".md")
        guard panel.runModal() == .OK, let url = panel.url else { return }
        exporting = (0, 1, isPDF ? "PDF" : "Markdown")
        defer { exporting = nil }
        do {
            if isPDF {
                let json = rawItemsJSON ?? NoteAnnotation.encodeSnakeCase(targetItems)
                try await exporter.exportAnnotationsSummary(itemsJSON: json, title: title, to: url)
            } else {
                let md = MarkdownExporter.renderSummaryMarkdown(targetItems, title: title)
                try Data(md.utf8).write(to: url, options: .atomic)
            }
            show("已导出 \(url.lastPathComponent)")
            NSWorkspace.shared.activateFileViewerSelecting([url])
        } catch {
            show(error.localizedDescription, error: true)
        }
    }
}

struct ExportSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    var current: MarkdownExporter.Item?
    @State private var merged = true
    @State private var options = ExportOptions()
    @State private var scope: MarkdownExporter.Scope = .term
    @State private var term = ""
    @State private var course = ""

    private var published: [NoteRow] { model.noteRows.filter { model.personal || !$0.isLocal } }
    private var termLabels: [String] {
        var seen: [String] = []
        for r in published.sorted(by: { $0.term > $1.term }) where !seen.contains(r.termLabel) { seen.append(r.termLabel) }
        return seen
    }
    private var courseTitles: [String] {
        var seen: [String] = []
        for r in published where (term.isEmpty || r.termLabel == term) && !seen.contains(r.courseTitle) { seen.append(r.courseTitle) }
        return seen
    }

    private var selection: [NoteRow] {
        if let current { return [current.row] }
        let rows = published.filter { r in
            switch scope {
            case .term: return r.termLabel == term
            case .course: return r.termLabel == term && r.courseTitle == course
            case .all: return true
            }
        }
        return rows.sorted {
            if $0.term != $1.term { return $0.term > $1.term }
            if $0.courseId == $1.courseId, let a = $0.archiveOrder, let b = $1.archiveOrder { return a < b }
            return ($0.courseTitle, $0.date) < ($1.courseTitle, $1.date)
        }
    }

    private var title: String {
        switch scope {
        case .term: return "\(term) 课程笔记"
        case .course: return "\(course) \(term)"
        case .all: return "全部课程笔记"
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(current == nil ? "批量导出" : "当前笔记导出").font(.title2.bold())
            if let current {
                Text(current.row.courseTitle + " · " + current.row.date).foregroundStyle(.secondary)
            }
            Form {
                if current == nil {
                    Picker("范围", selection: $scope) {
                        Text("一门课程").tag(MarkdownExporter.Scope.course)
                        Text("一个学期").tag(MarkdownExporter.Scope.term)
                        Text("全部").tag(MarkdownExporter.Scope.all)
                    }.pickerStyle(.segmented)
                    if scope != .all {
                        Picker("学期", selection: $term) { ForEach(termLabels, id: \.self) { Text($0).tag($0) } }
                    }
                    if scope == .course {
                        Picker("课程", selection: $course) { ForEach(courseTitles, id: \.self) { Text($0).tag($0) } }
                    }
                }
                Picker("格式", selection: $options.markdown) {
                    Text("PDF").tag(false)
                    Text("Markdown").tag(true)
                }.pickerStyle(.segmented)
                Toggle("包含个人高亮与批注", isOn: $options.annotations)
                Toggle("包含讲义补充", isOn: $options.handouts)
                Toggle("包含课堂配图", isOn: $options.images)
                if !options.markdown {
                    Toggle("附上整理转录", isOn: $options.transcript)
                    if current == nil { Toggle("合并为一个 PDF 并生成书签", isOn: $merged) }
                }
            }.formStyle(.grouped).frame(height: current == nil ? 414 : 248)
            HStack {
                Text("共 \(selection.count) 堂").foregroundStyle(.secondary)
                Spacer()
                Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("导出…") { start() }.keyboardShortcut(.defaultAction).disabled(selection.isEmpty)
            }
        }.padding(22).frame(width: 480)
        .onAppear {
            let selected = model.selectedNote
            term = selected.map(\.termLabel).flatMap { termLabels.contains($0) ? $0 : nil } ?? termLabels.first ?? ""
            course = selected.map(\.courseTitle).flatMap { courseTitles.contains($0) ? $0 : nil } ?? courseTitles.first ?? ""
            options.annotations = model.exportIncludeAnnotations
        }
        .onChange(of: term) { _, _ in if !courseTitles.contains(course) { course = courseTitles.first ?? "" } }
    }

    private func start() {
        let rows = selection, name = title, mode = scope, merge = merged, config = options
        model.exportIncludeAnnotations = config.annotations
        dismiss()
        Task {
            if let current {
                if config.markdown {
                    await model.exportCurrentMarkdown(current.row, payload: current.payload, options: config)
                } else {
                    await model.exportCurrent(current.row, payload: current.payload, options: config)
                }
            } else if config.markdown {
                await model.exportBatchMarkdown(rows, title: name, scope: mode, options: config)
            } else {
                await model.exportBatch(rows, title: name, merged: merge, options: config)
            }
        }
    }
}

struct ExportProgress: View {
    let done: Int
    let total: Int
    let label: String
    var body: some View {
        HStack(spacing: 10) {
            ProgressView(value: Double(done), total: Double(max(total, 1))).frame(width: 120)
            Text(total > 1 ? "正在导出 \(label) \(min(done + 1, total)) / \(total)" : "正在导出 \(label)").font(.callout)
        }
        .padding(.horizontal, 16).padding(.vertical, 10)
        .background(.regularMaterial, in: Capsule())
        .shadow(color: .black.opacity(0.15), radius: 12, y: 4)
        .padding(.bottom, 20)
    }
}
