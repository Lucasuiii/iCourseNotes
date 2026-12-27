import SwiftUI

struct SQHistory: View {
    let threads: [SQThread]
    let drafts: [SQThread]
    let active: UUID
    let titles: [String: String]
    let select: (UUID) -> Void
    let rename: (UUID, String) -> Void
    let archive: (UUID, Bool) -> Void
    let delete: (UUID) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var tab: Tab = .active
    @State private var query = ""
    @State private var renameTarget: SQThread?
    @State private var draftTitle = ""
    @State private var deleteTarget: SQThread?
    private enum Tab: String, CaseIterable, Identifiable {
        case active = "进行中", archived = "已归档", favorites = "收藏"
        var id: Self { self }
    }
    private var q: String { query.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var filtered: [SQThread] {
        threads.filter { t in
            if !q.isEmpty && !matches(t, q) { return false }
            switch tab {
            case .active: return !t.archived
            case .archived: return t.archived
            case .favorites: return t.turns.contains(where: \.favorite)
            }
        }.sorted { $0.updated > $1.updated }
    }
    var body: some View {
        let items = filtered
        let unsent = drafts.filter {
            tab != .favorites && $0.archived == (tab == .archived) && (q.isEmpty || matches($0, q))
        }.sorted { $0.updated > $1.updated }
        let pinned = items.first(where: { $0.id == active })
        let rest = items.filter { $0.id != active }
        VStack(spacing: 0) {
            HStack {
                Button { dismiss() } label: { Label("返回对话", systemImage: "chevron.left") }
                    .keyboardShortcut(.cancelAction)
                Spacer()
            }
            .overlay { Text("对话历史").font(.headline) }
            .padding(16)
            HStack {
                Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                TextField("搜索笔记标题或对话内容", text: $query).textFieldStyle(.plain)
                if !query.isEmpty {
                    Button { query = "" } label: { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.plain).help("清空搜索")
                }
            }
            .padding(8).background(.quaternary, in: RoundedRectangle(cornerRadius: 8))
            .padding(.horizontal, 16)
            Picker("筛选", selection: $tab) { ForEach(Tab.allCases) { Text($0.rawValue).tag($0) } }
                .pickerStyle(.segmented).labelsHidden().padding(.horizontal, 16).padding(.vertical, 10)
            Divider()
            if items.isEmpty && unsent.isEmpty {
                emptyView.frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                List {
                    if let pinned { Section("当前对话") { row(pinned, isCurrent: true) } }
                    if !rest.isEmpty {
                        Section(q.isEmpty ? (pinned == nil ? tab.rawValue : "其他对话") : "搜索结果（\(rest.count)）") {
                            ForEach(rest) { row($0, isCurrent: false) }
                        }
                    }
                    if !unsent.isEmpty {
                        Section("草稿") { ForEach(unsent) { row($0, isCurrent: false) } }
                    }
                }.listStyle(.inset)
            }
        }
        .frame(minWidth: 520, idealWidth: 580, minHeight: 420, idealHeight: 540)
        .alert("重命名对话", isPresented: isPresent($renameTarget), presenting: renameTarget) { t in
            TextField("对话标题", text: $draftTitle)
            Button("取消", role: .cancel) {}
            Button("保存") {
                let name = draftTitle.trimmingCharacters(in: .whitespacesAndNewlines)
                if !name.isEmpty { rename(t.id, name) }
            }.disabled(draftTitle.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        } message: { _ in Text("请输入新的对话标题。") }
        .confirmationDialog("删除此对话？", isPresented: isPresent($deleteTarget), titleVisibility: .visible, presenting: deleteTarget) { t in
            Button("删除", role: .destructive) { delete(t.id) }
            Button("取消", role: .cancel) {}
        } message: { t in Text("将永久删除「\(t.title)」，此操作无法撤销。") }
    }
    private func row(_ t: SQThread, isCurrent: Bool) -> some View {
        let fav = t.turns.filter(\.favorite).count
        let note = titles[t.noteID] ?? (t.noteID.isEmpty ? "全部笔记" : "未关联笔记")
        return HStack(spacing: 10) {
            Button { select(t.id); dismiss() } label: {
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 6) {
                        Text(t.turns.isEmpty && t.title == "新对话" ? "未发送" : t.title).font(.headline).lineLimit(1)
                        if isCurrent { badge("当前", .accentColor) }
                        if t.archived { badge("已归档", .secondary) }
                        Spacer(minLength: 4)
                        if fav > 0 { Label("\(fav)", systemImage: "star.fill").font(.caption2).foregroundStyle(.orange) }
                        Text(t.updated.formatted(.relative(presentation: .named))).font(.caption2).foregroundStyle(.tertiary)
                    }
                    Text(preview(t)).font(.subheadline).foregroundStyle(.secondary).lineLimit(1)
                    HStack(spacing: 8) { Label(note, systemImage: "doc.text").lineLimit(1); if !t.turns.isEmpty { Text("\(t.turns.count) 轮") } }.font(.caption).foregroundStyle(.tertiary)
                }.contentShape(Rectangle())
            }.buttonStyle(.plain).disabled(t.archived)
            HStack(spacing: 2) { actions(t, iconOnly: true) }.buttonStyle(.borderless)
        }
        .padding(.vertical, 4)
        .contextMenu { actions(t, iconOnly: false) }
    }
    @ViewBuilder private func actions(_ t: SQThread, iconOnly: Bool) -> some View {
        let label = t.archived ? "恢复" : "归档"
        let icon = t.archived ? "arrow.uturn.backward" : "archivebox"
        actBtn("重命名", "pencil", iconOnly) { draftTitle = t.title; renameTarget = t }
        actBtn(label, icon, iconOnly) { archive(t.id, !t.archived) }
        if !iconOnly { Divider() }
        actBtn("删除", "trash", iconOnly, role: .destructive) { deleteTarget = t }
    }
    @ViewBuilder private func actBtn(_ title: String, _ icon: String, _ iconOnly: Bool, role: ButtonRole? = nil, action: @escaping () -> Void) -> some View {
        if iconOnly { Button(role: role, action: action) { Image(systemName: icon).frame(width: 24, height: 24) }.help(title).accessibilityLabel(title) }
        else { Button(title, systemImage: icon, role: role, action: action) }
    }
    @ViewBuilder private var emptyView: some View {
        if !q.isEmpty {
            ContentUnavailableView.search(text: q)
        } else {
            switch tab {
            case .active: ContentUnavailableView("暂无对话", systemImage: "bubble.left.and.bubble.right")
            case .archived: ContentUnavailableView("暂无归档对话", systemImage: "archivebox")
            case .favorites: ContentUnavailableView("暂无收藏", systemImage: "star")
            }
        }
    }
    private func badge(_ text: String, _ color: Color) -> some View {
        Text(text).font(.caption2.weight(.medium)).foregroundStyle(color).padding(.horizontal, 6).padding(.vertical, 1).background(color.opacity(0.14), in: Capsule())
    }
    private func isPresent<T>(_ b: Binding<T?>) -> Binding<Bool> { Binding(get: { b.wrappedValue != nil }, set: { if !$0 { b.wrappedValue = nil } }) }
    private func matches(_ t: SQThread, _ q: String) -> Bool {
        [t.title, titles[t.noteID] ?? "", t.draft].contains { $0.localizedCaseInsensitiveContains(q) } || t.extras.contains { titles[$0]?.localizedCaseInsensitiveContains(q) == true } || t.sources.contains { $0.title.localizedCaseInsensitiveContains(q) || $0.quote.localizedCaseInsensitiveContains(q) } || t.turns.contains { $0.question.localizedCaseInsensitiveContains(q) || $0.answer.localizedCaseInsensitiveContains(q) }
    }
    private func preview(_ t: SQThread) -> String {
        let hit = q.isEmpty ? nil : t.turns.last(where: { $0.answer.localizedCaseInsensitiveContains(q) || $0.question.localizedCaseInsensitiveContains(q) })
        let raw = hit.map { $0.answer.localizedCaseInsensitiveContains(q) ? $0.answer : $0.question } ?? t.turns.last.map { $0.answer.isEmpty ? $0.question : $0.answer } ?? (t.draft.isEmpty ? t.sources.first?.quote ?? "" : t.draft)
        let s = raw.replacingOccurrences(of: "\n", with: " ").trimmingCharacters(in: .whitespacesAndNewlines)
        return s.isEmpty ? (t.turns.isEmpty ? "已设置上下文" : "暂无消息") : s
    }
}