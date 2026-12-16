import SwiftUI

/// Reference-equatable command target so `.focusedSceneValue` never churns SwiftUI focus state on re-render.
@MainActor
final class NoteSearchFocusTarget: Equatable {
    var action: (() -> Void)?
    nonisolated static func == (lhs: NoteSearchFocusTarget, rhs: NoteSearchFocusTarget) -> Bool { lhs === rhs }
    func invoke() { action?() }
}

private struct FocusNoteSearchKey: FocusedValueKey {
    typealias Value = NoteSearchFocusTarget
}

extension FocusedValues {
    var focusNoteSearch: NoteSearchFocusTarget? {
        get { self[FocusNoteSearchKey.self] }
        set { self[FocusNoteSearchKey.self] = newValue }
    }
}

struct NoteSearchKey: Equatable {
    let query: String
    let courseID: String?
    let term: String?
    let revision: Int
    let semanticRevision: Int
    let related: Bool
    let before: String?
}

enum NotesSearchRunner {
    static func filteredRows(in noteRows: [NoteRow], for key: NoteSearchKey) -> [NoteRow] {
        noteRows.filter { row in
            guard key.courseID == nil || (row.courseId == key.courseID && row.term == key.term) else { return false }
            guard let before = key.before else { return true }
            return !row.date.isEmpty && row.date < before
        }
    }

    @MainActor
    static func semanticScores(for query: String, index: NoteSearchIndex, model: AppModel) async -> [Float] {
        guard let bridge = model.bridge, model.activeLecture == nil,
              model.currentQueue?.coordinatorAlive != true else { return [] }
        return await SemanticReader.shared.scores(for: query, index: index, rows: model.noteRows, bridge: bridge)
    }
}

struct NotesSearchControls: View {
    @Environment(AppModel.self) private var model
    @Binding var query: String
    var searchFocused: FocusState<Bool>.Binding
    @Binding var searchInCourse: Bool
    @Binding var relatedPassages: Bool
    @Binding var historyAnchor: NoteRow?
    let hasQuery: Bool

    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: "magnifyingglass").foregroundStyle(.secondary).accessibilityHidden(true)
            TextField("搜索笔记、课程或日期", text: $query)
                .textFieldStyle(.plain)
                .focused(searchFocused)
                .onExitCommand {
                    if query.isEmpty { searchFocused.wrappedValue = false } else { query = "" }
                }
            if !query.isEmpty {
                Button {
                    query = ""
                    searchFocused.wrappedValue = true
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .foregroundStyle(.secondary)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("清除搜索")
            }
        }
        .font(.callout)
        .padding(.horizontal, 9).padding(.vertical, 6)
        .background(AppTheme.paperBackground, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
        .overlay {
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .strokeBorder(searchFocused.wrappedValue ? AppTheme.accent(for: model.accent) : AppTheme.cardBorder,
                              lineWidth: searchFocused.wrappedValue ? 1.5 : 0.8)
                .allowsHitTesting(false)
        }
        .overlay {
            if searchFocused.wrappedValue {
                RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .stroke(AppTheme.accentSoft(for: model.accent), lineWidth: 2.5)
                    .padding(-1.5)
                    .allowsHitTesting(false)
            }
        }
        if hasQuery {
            Picker("匹配方式", selection: $relatedPassages) {
                Text("综合搜索").tag(false)
                Text("相关段落").tag(true)
            }
            .pickerStyle(.segmented).labelsHidden()
            Picker("搜索范围", selection: $searchInCourse) {
                Text("全部笔记").tag(false)
                if model.selectedNote != nil { Text("当前课程").tag(true) }
            }
            .pickerStyle(.segmented).labelsHidden()
            .onChange(of: searchInCourse) { _, _ in historyAnchor = nil }
            if searchInCourse, let row = historyAnchor ?? model.selectedNote, !row.date.isEmpty {
                Toggle("仅看 " + row.date + " 之前", isOn: Binding(
                    get: { historyAnchor != nil },
                    set: { historyAnchor = $0 ? row : nil }))
                .toggleStyle(.checkbox).font(.caption)
            }
        }
    }
}

struct NotesSearchResultsList: View {
    @Environment(AppModel.self) private var model
    let searchKey: NoteSearchKey
    let completedSearch: NoteSearchKey?
    let searchMessage: String?
    let searchResults: [NoteSearchResult]
    let onOpen: (NoteSearchResult) -> Void

    var body: some View {
        if completedSearch != searchKey {
            HStack { ProgressView().controlSize(.small); Text("正在搜索笔记…") }
                .foregroundStyle(.secondary)
                .padding(.horizontal, 8).padding(.vertical, 6)
        } else {
            if let searchMessage {
                Text(searchMessage).font(.caption).foregroundStyle(.secondary)
                    .padding(.horizontal, 8).padding(.vertical, 4)
            }
            if searchResults.isEmpty {
                Text("没有匹配的笔记").foregroundStyle(.secondary)
                    .padding(.horizontal, 8).padding(.vertical, 6)
            }
            ForEach(searchResults) { result in
                SidebarSearchRow(result: result, query: searchKey.query, selected: model.selectedNote == result.row, accent: model.accent) {
                    onOpen(result)
                }
            }
        }
    }
}

struct SidebarSearchRow: View {
    let result: NoteSearchResult
    let query: String
    let selected: Bool
    let accent: AppAccent
    let action: () -> Void
    @State private var hovered = false

    var body: some View {
        Button(action: action) {
            VStack(alignment: .leading, spacing: 3) {
                Text(result.row.courseTitle)
                    .font(.callout.weight(selected ? .semibold : .medium))
                    .foregroundStyle(selected ? AppTheme.accent(for: accent) : Color.primary)
                    .lineLimit(1)
                Text([shortDate(result.row.date), result.heading ?? sessionLabel(result.row.title, date: result.row.date)]
                    .filter { !$0.isEmpty }.joined(separator: " · "))
                    .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                if let excerpt = result.excerpt { SearchExcerpt(text: excerpt, query: query) }
            }
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 10).padding(.vertical, 6)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(selected ? AppTheme.accentSoft(for: accent) : (hovered ? AppTheme.hoverFill : Color.clear),
                        in: RoundedRectangle(cornerRadius: 7, style: .continuous))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovered = $0 }
    }
}
