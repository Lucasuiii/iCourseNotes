import AppKit
import SwiftUI

extension AppModel {
    func exportCurrent(_ row: NoteRow, payload: Data, transcript: Bool) async {
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.pdf]
        panel.nameFieldStringValue = PDFExporter.fileName(row)
        guard panel.runModal() == .OK, let url = panel.url else { return }
        exporting = (0, 1, "PDF")
        defer { exporting = nil }
        do {
            try await exporter.export(payload, to: url, transcript: transcript,
                                      annotations: annotations(for: row),
                                      includeAnnotations: exportIncludeAnnotations)
            show("已导出 \(url.lastPathComponent)")
            NSWorkspace.shared.activateFileViewerSelecting([url])
        } catch { show(error.localizedDescription, error: true) }
    }

    func exportBatch(_ rows: [NoteRow], title: String, merged: Bool, transcript: Bool,
                     includeAnnotations: Bool? = nil) async {
        let withAnns = includeAnnotations ?? exportIncludeAnnotations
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
            for row in rows { items.append(.init(row: row, payload: try await fetchNote(row))) }
            let files = try await exporter.exportBatch(items, folder: folder, merged: mergedURL,
                                                       transcript: transcript, includeAnnotations: withAnns,
                                                       annotationsByLecture: groupedAnns) { done in
                self.exporting = (done, rows.count, "PDF")
            }
            show(merged ? "已合并导出 \(rows.count) 堂" : "已导出 \(files.count) 个 PDF")
            NSWorkspace.shared.activateFileViewerSelecting(merged ? files : [folder!])
        } catch { show(error.localizedDescription, error: true) }
    }

    func exportCurrentMarkdown(_ row: NoteRow, payload: Data) async {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true; panel.canChooseFiles = false; panel.canCreateDirectories = true
        panel.prompt = "导出到这里"
        panel.message = "将创建以该堂课命名的文件夹，内含 Markdown 文档与配图"
        guard panel.runModal() == .OK, let folder = panel.url else { return }
        exporting = (0, 1, "Markdown")
        defer { exporting = nil }
        do {
            let result = try MarkdownExporter.exportSingle(row, payload: payload,
                                                           annotations: annotations(for: row),
                                                           includeAnnotations: exportIncludeAnnotations,
                                                           into: folder)
            let figSuffix = result.figures > 0 ? "（含 \(result.figures) 张配图）" : ""
            show("已导出 \(result.folder.lastPathComponent)\(figSuffix)")
            NSWorkspace.shared.activateFileViewerSelecting([result.folder])
        } catch { show(error.localizedDescription, error: true) }
    }

    func exportBatchMarkdown(_ rows: [NoteRow], title: String, scope: MarkdownExporter.Scope,
                             includeAnnotations: Bool? = nil) async {
        let withAnns = includeAnnotations ?? exportIncludeAnnotations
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
                items.append(.init(row: row, payload: try await fetchNote(row)))
            }
            let result = try MarkdownExporter.exportBatch(items, title: title, scope: scope,
                                                          includeAnnotations: withAnns,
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

struct BatchExportSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var scope = "term"
    @State private var term = ""
    @State private var course = ""
    @State private var merged = true
    @State private var transcript = false
    @State private var includeAnnotations = true

    private var published: [NoteRow] { model.noteRows.filter { !$0.isLocal } }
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

    /// Chronological within each course, courses grouped by term, so bookmarks read naturally.
    private var selection: [NoteRow] {
        let rows = published.filter { r in
            switch scope {
            case "term": return r.termLabel == term
            case "course": return r.termLabel == term && r.courseTitle == course
            default: return true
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
        case "term": return "\(term) 课程笔记"
        case "course": return "\(course) \(term)"
        default: return "全部课程笔记"
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            Text("批量导出 PDF").font(.title2.weight(.semibold))
            Form {
                Picker("范围", selection: $scope) {
                    Text("一个学期").tag("term")
                    Text("一门课程").tag("course")
                    Text("全部").tag("all")
                }
                .pickerStyle(.segmented)
                if scope != "all" {
                    Picker("学期", selection: $term) { ForEach(termLabels, id: \.self) { Text($0).tag($0) } }
                }
                if scope == "course" {
                    Picker("课程", selection: $course) { ForEach(courseTitles, id: \.self) { Text($0).tag($0) } }
                }
                Toggle("合并为一个 PDF（按学期、课程、课次生成书签）", isOn: $merged)
                Toggle("包含个人高亮与批注", isOn: $includeAnnotations)
                Toggle("每堂附上整理转录", isOn: $transcript)
            }
            .formStyle(.grouped)
            .scrollDisabled(true)
            HStack {
                Text("共 \(selection.count) 堂 · A4 · 浅色排版").font(.callout).foregroundStyle(.secondary)
                Spacer()
                Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("导出…") {
                    let rows = selection, name = title, m = merged, t = transcript, a = includeAnnotations
                    dismiss()
                    Task { await model.exportBatch(rows, title: name, merged: m, transcript: t, includeAnnotations: a) }
                }
                .buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
                .disabled(selection.isEmpty)
            }
        }
        .padding(22)
        .frame(width: 500)
        .onAppear {
            term = model.selectedNote?.termLabel ?? termLabels.first ?? ""
            course = model.selectedNote?.courseTitle ?? courseTitles.first ?? ""
            includeAnnotations = model.exportIncludeAnnotations
        }
        .onChange(of: term) { _, _ in if !courseTitles.contains(course) { course = courseTitles.first ?? "" } }
    }
}

struct BatchMarkdownExportSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var scope: MarkdownExporter.Scope = .term
    @State private var term = ""
    @State private var course = ""
    @State private var includeAnnotations = true

    private var published: [NoteRow] { model.noteRows.filter { !$0.isLocal } }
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

    private var layoutHint: String {
        switch scope {
        case .all: return "按「学期 / 课程」建子目录，附 figures 配图"
        case .term: return "按「课程」建子目录，附 figures 配图"
        case .course: return "按课次分文件，附 figures 配图"
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            Text("批量导出 Markdown").font(.title2.weight(.semibold))
            Form {
                Picker("范围", selection: $scope) {
                    Text("一个学期").tag(MarkdownExporter.Scope.term)
                    Text("一门课程").tag(MarkdownExporter.Scope.course)
                    Text("全部").tag(MarkdownExporter.Scope.all)
                }
                .pickerStyle(.segmented)
                if scope != .all {
                    Picker("学期", selection: $term) { ForEach(termLabels, id: \.self) { Text($0).tag($0) } }
                }
                if scope == .course {
                    Picker("课程", selection: $course) { ForEach(courseTitles, id: \.self) { Text($0).tag($0) } }
                }
                Toggle("附带个人批注与重点标记章节", isOn: $includeAnnotations)
            }
            .formStyle(.grouped)
            .scrollDisabled(true)
            HStack {
                Text("共 \(selection.count) 堂 · \(layoutHint)").font(.callout).foregroundStyle(.secondary)
                Spacer()
                Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("导出…") {
                    let rows = selection, name = title, s = scope, a = includeAnnotations
                    dismiss()
                    Task { await model.exportBatchMarkdown(rows, title: name, scope: s, includeAnnotations: a) }
                }
                .buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
                .disabled(selection.isEmpty)
            }
        }
        .padding(22)
        .frame(width: 520)
        .onAppear {
            term = model.selectedNote?.termLabel ?? termLabels.first ?? ""
            course = model.selectedNote?.courseTitle ?? courseTitles.first ?? ""
            includeAnnotations = model.exportIncludeAnnotations
        }
        .onChange(of: term) { _, _ in if !courseTitles.contains(course) { course = courseTitles.first ?? "" } }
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
