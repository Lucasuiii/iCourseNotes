import SwiftUI

struct CourseGroup: Identifiable {
    let key: String
    let title: String
    let courseID: String
    let count: Int
    let expanded: Bool
    let notes: [NoteRow]
    var id: String { key }
}

struct NotesSidebarView: View {
    @State private var managing: CourseGroup?
    @Environment(AppModel.self) private var model
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    let profile: GitHubProfile?
    let positionKey: String
    @Binding var chosenTerm: String
    @Binding var courseOrderRaw: String
    @Binding var expansionRaw: String
    @Binding var expandedMap: [String: Bool]
    @Binding var expansionLoaded: Bool

    @Binding var query: String
    var searchFocused: FocusState<Bool>.Binding
    @Binding var searchInCourse: Bool
    @Binding var relatedPassages: Bool
    @Binding var historyAnchor: NoteRow?

    let searchKey: NoteSearchKey
    let completedSearch: NoteSearchKey?
    let searchMessage: String?
    let searchResults: [NoteSearchResult]

    let width: Double
    @Binding var sidebarWidth: Double
    @Binding var liveSidebarWidth: Double?
    @Binding var dragStartWidth: Double?
    @Binding var hoveringDivider: Bool

    let onOpenSearchResult: (NoteSearchResult) -> Void

    var body: some View {
        HStack(spacing: 0) {
            VStack(spacing: 0) {
                sidebarHeader
                list.clipped()
                SidebarAccount(profile: profile, personal: model.personal)
            }
            .frame(width: width)
            .background(AppTheme.sidebarBackground)
            sidebarDivider
        }
        .sheet(item: $managing) { group in
            if let bridge = model.bridge {
                MaterialPanel(bridge: bridge, course: group.courseID, title: group.title)
            }
        }
    }

    /// Term labels newest first (pre-sorted in AppModel).
    private var termLabels: [String] { model.termLabels }
    /// The chosen term, defaulting to the newest (current) one.
    private var activeTerm: String { termLabels.contains(chosenTerm) ? chosenTerm : (termLabels.first ?? "") }
    private var courseOrderScope: String { positionKey + "|" + activeTerm }

    private var sidebarHeader: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("iCourseNotes")
                .font(.system(size: 18, weight: .bold))
                .tracking(-0.5)
                .padding(.vertical, 4)
            if searchKey.query.isEmpty { termMenu }
            NotesSearchControls(
                query: $query,
                searchFocused: searchFocused,
                searchInCourse: $searchInCourse,
                relatedPassages: $relatedPassages,
                historyAnchor: $historyAnchor,
                hasQuery: !searchKey.query.isEmpty
            )
        }
        .padding(.horizontal, 12).padding(.vertical, 10)
    }

    private var termMenu: some View {
        Menu {
            Picker("学期", selection: $chosenTerm) {
                ForEach(termLabels, id: \.self) { t in
                    Text(t == termLabels.first ? "\(t)（本学期）" : t).tag(t)
                }
            }
            .pickerStyle(.inline)
        } label: {
            HStack(spacing: 4) {
                Text(activeTerm.isEmpty ? "学期" : activeTerm)
                Image(systemName: "chevron.down").font(.system(size: 8, weight: .semibold))
            }
            .font(.caption.weight(.medium)).foregroundStyle(.secondary)
        }
        .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden)
        .help("切换学期")
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var list: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 2) {
                if !searchKey.query.isEmpty {
                    NotesSearchResultsList(
                        searchKey: searchKey,
                        completedSearch: completedSearch,
                        searchMessage: searchMessage,
                        searchResults: searchResults,
                        onOpen: onOpenSearchResult
                    )
                } else {
                    courseList
                }
            }
            .padding(.horizontal, 10)
            .padding(.top, 2)
            .padding(.bottom, 16)
        }
        .overlay {
            if model.notes == nil || (model.syncing && model.noteRows.isEmpty) { ProgressView() }
        }
    }

    @ViewBuilder private var courseList: some View {
        let local = model.noteRows.filter(\.isLocal)
        if !local.isEmpty {
            Text(model.personal ? "个人笔记" : "本机新结果")
                .font(.caption.weight(.semibold))
                .foregroundStyle(.secondary)
                .padding(.horizontal, 8)
                .padding(.top, 4)
                .padding(.bottom, 2)
            ForEach(local) { row in
                SidebarNoteButton(row: row, showCourse: true, selected: model.selectedNote == row, accent: model.accent) {
                    model.selectedNote = row
                }
            }
            Spacer().frame(height: 10)
        }
        let groups = courseGroups
        ForEach(Array(groups.enumerated()), id: \.element.id) { index, group in
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 2) {
                    SidebarCourseHeading(title: group.title, courseID: group.courseID,
                                         count: group.count, expanded: group.expanded, key: group.key) {
                        var transaction = Transaction()
                        transaction.disablesAnimations = true
                        withTransaction(transaction) { setCourseExpanded(!group.expanded, key: group.key) }
                    } insert: { source, before in
                        guard let order = CourseOrder.moving(source, to: group.key, before: before,
                                                             in: groups.map(\.key)) else { return false }
                        withAnimation(reduceMotion ? nil : .easeOut(duration: 0.18)) { saveCourseOrder(order) }
                        return true
                    }
                    .help("单击展开或收起，按住拖到课程上半部或下半部排序")
                    .contextMenu {
                        Button("课程资料…") { managing = group }
                        Divider()
                        Button("上移") { moveCourse(groups, index, -1) }.disabled(index == 0)
                        Button("下移") { moveCourse(groups, index, 1) }.disabled(index + 1 == groups.count)
                        Divider()
                        Button("恢复本学期默认顺序") { saveCourseOrder([]) }
                    }
                    Button { managing = group } label: {
                        Image(systemName: "folder").font(.system(size: 12))
                            .frame(width: 22, height: 24).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain).foregroundStyle(.secondary)
                    .help("管理「\(group.title)」的课程资料")
                    .accessibilityLabel("\(group.title)课程资料")
                }
                if group.expanded {
                    VStack(alignment: .leading, spacing: 1.5) {
                        ForEach(group.notes) { row in
                            SidebarNoteButton(row: row, showCourse: false, selected: model.selectedNote == row, accent: model.accent) {
                                model.selectedNote = row
                            }
                        }
                    }
                    .padding(.leading, 16)
                    .overlay(alignment: .leading) {
                        Rectangle()
                            .fill(AppTheme.guideLine)
                            .frame(width: 1)
                            .padding(.leading, 12)
                            .padding(.vertical, 4)
                    }
                }
            }
            .padding(.top, index == 0 ? 0 : 10)
        }
    }

    private func saveCourseOrder(_ ids: [String]) {
        var order = CourseOrder(courseOrderRaw)
        courseOrderRaw = order.save(ids, scope: courseOrderScope)
    }

    private func moveCourse(_ groups: [CourseGroup], _ index: Int, _ offset: Int) {
        guard groups.indices.contains(index + offset) else { return }
        var ids = groups.map(\.key)
        ids.swapAt(index, index + offset)
        saveCourseOrder(ids)
    }

    private var expansionState: [String: Bool] {
        expansionLoaded ? expandedMap : ((try? JSONDecoder().decode([String: Bool].self, from: Data(expansionRaw.utf8))) ?? [:])
    }

    private func setCourseExpanded(_ expanded: Bool, key: String) {
        if !expansionLoaded {
            expansionLoaded = true
            expandedMap = (try? JSONDecoder().decode([String: Bool].self, from: Data(expansionRaw.utf8))) ?? [:]
        }
        guard expandedMap[key] != expanded else { return }
        expandedMap[key] = expanded
        expansionRaw = (try? String(data: JSONEncoder().encode(expandedMap), encoding: .utf8)) ?? "{}"
    }

    private var courseGroups: [CourseGroup] {
        let term = activeTerm
        let rows = model.noteRows.filter { !$0.isLocal && $0.termLabel == term }
            .sorted { $0.term == $1.term ? $0.date > $1.date : $0.term > $1.term }
        var courses: [String] = []
        var byCourse: [String: [NoteRow]] = [:]
        for row in rows {
            if byCourse[row.courseTitle] == nil { courses.append(row.courseTitle) }
            byCourse[row.courseTitle, default: []].append(row)
        }
        let state = expansionState
        let selectedCourse = model.selectedNote.map { $0.termLabel + "|" + $0.courseTitle }
        let groups = courses.compactMap { course -> CourseGroup? in
            guard var items = byCourse[course], let first = items.first else { return nil }
            let key = term + "|" + course
            let expanded = state[key] ?? (key == selectedCourse)
            if items.allSatisfy(\.isArchive) { items.sort { ($0.archiveOrder ?? 0) < ($1.archiveOrder ?? 0) } }
            return CourseGroup(key: key, title: course, courseID: first.courseId,
                               count: items.count, expanded: expanded, notes: items)
        }
        return CourseOrder(courseOrderRaw).sorted(groups, scope: courseOrderScope, id: \.key)
    }

    private var sidebarDivider: some View {
        Rectangle()
            .fill(Color(nsColor: .separatorColor))
            .frame(width: 1)
            .overlay {
                Color.clear
                    .frame(width: 7)
                    .contentShape(Rectangle())
                    .onHover { inside in
                        if inside && !hoveringDivider {
                            hoveringDivider = true
                            NSCursor.resizeLeftRight.push()
                        } else if !inside && hoveringDivider {
                            hoveringDivider = false
                            NSCursor.pop()
                        }
                    }
                    .gesture(
                        DragGesture(minimumDistance: 1, coordinateSpace: .global)
                            .onChanged { value in
                                if dragStartWidth == nil { dragStartWidth = liveSidebarWidth ?? sidebarWidth }
                                let base = dragStartWidth ?? sidebarWidth
                                liveSidebarWidth = min(280, max(200, base + value.translation.width))
                            }
                            .onEnded { _ in
                                if let w = liveSidebarWidth {
                                    sidebarWidth = w
                                    liveSidebarWidth = nil
                                }
                                dragStartWidth = nil
                            }
                    )
            }
    }
}

private struct SidebarCourseHeading: View {
    let title: String
    let courseID: String
    let count: Int
    let expanded: Bool
    let key: String
    let toggle: () -> Void
    let insert: (String, Bool) -> Bool
    @State private var lifted = false
    @State private var insertBefore: Bool?
    @State private var hovered = false

    var body: some View {
        Button(action: toggle) {
            HStack(spacing: 6) {
                Image(systemName: expanded ? "chevron.down" : "chevron.right")
                    .font(.system(size: 9, weight: .semibold)).foregroundStyle(.secondary)
                    .frame(width: 12).accessibilityHidden(true)
                Circle().fill(courseTint(courseID)).frame(width: 6, height: 6).accessibilityHidden(true)
                Text(title).font(.system(size: 13, weight: .medium)).lineLimit(1)
                Spacer(minLength: 0)
                Text("\(count)").font(.caption).foregroundStyle(.tertiary).monospacedDigit()
            }
            .padding(.horizontal, 6).padding(.vertical, 5)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(hovered ? AppTheme.hoverFill : Color.clear,
                        in: RoundedRectangle(cornerRadius: 7, style: .continuous))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovered = $0 }
        .background(lifted ? AppTheme.paperBackground : .clear, in: RoundedRectangle(cornerRadius: 7))
        .shadow(color: .black.opacity(lifted ? 0.16 : 0), radius: 4, y: 2)
        .overlay {
            CourseDragHandle(key: key, title: title, click: toggle, lift: { lifted = $0 },
                             indicate: { insertBefore = $0 }, insert: insert)
        }
        .overlay(alignment: insertBefore == true ? .top : .bottom) {
            if insertBefore != nil {
                Capsule().fill(Color.accentColor).frame(height: 2).allowsHitTesting(false)
            }
        }
        .accessibilityLabel("\(title)，\(count) 堂笔记")
        .accessibilityValue(expanded ? "已展开" : "已收起")
    }
}

private struct SidebarNoteButton: View {
    let row: NoteRow
    var showCourse = false
    let selected: Bool
    let accent: AppAccent
    let action: () -> Void
    @State private var hovered = false

    var body: some View {
        Button(action: action) {
            NoteListRow(row: row, showCourse: showCourse, selected: selected, accent: accent)
                .padding(.leading, 10)
                .padding(.trailing, 8)
                .padding(.vertical, 5)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(selected ? AppTheme.accentSoft(for: accent) : (hovered ? AppTheme.hoverFill : Color.clear),
                            in: RoundedRectangle(cornerRadius: 7, style: .continuous))
                .overlay(alignment: .leading) {
                    if selected {
                        RoundedRectangle(cornerRadius: 1.5, style: .continuous)
                            .fill(AppTheme.accent(for: accent))
                            .frame(width: 2.5)
                            .padding(.vertical, 5)
                            .padding(.leading, 2)
                    }
                }
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovered = $0 }
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}

struct NoteListRow: View {
    @Environment(AppModel.self) private var model
    let row: NoteRow
    var showCourse = true
    var selected = false
    var accent: AppAccent = .clay
    var body: some View {
        let accentColor = AppTheme.accent(for: accent)
        if row.isArchive && row.date.isEmpty {
            VStack(alignment: .leading, spacing: 2) {
                if showCourse { Text(row.courseTitle).font(.caption).foregroundStyle(.secondary) }
                Text(row.title)
                    .font(.system(size: 12.5, weight: selected ? .semibold : .regular))
                    .foregroundStyle(selected ? accentColor : Color.primary)
                    .lineLimit(2)
            }
            .padding(.vertical, 1)
        } else if showCourse {
            VStack(alignment: .leading, spacing: 1) {
                HStack(spacing: 6) {
                    Circle().fill(courseTint(row.courseId)).frame(width: 5, height: 5)
                    Text(row.courseTitle)
                        .font(.system(size: 13, weight: selected ? .semibold : .regular))
                        .foregroundStyle(selected ? accentColor : Color.primary)
                        .lineLimit(1)
                    Spacer(minLength: 0)
                    badge
                }
                Text("\(shortDate(row.date)) \(weekday(row.date)) · \(sessionLabel(row.title, date: row.date))")
                    .font(.caption)
                    .foregroundStyle(selected ? accentColor.opacity(0.78) : Color.secondary)
                    .lineLimit(1)
                    .padding(.leading, 11)
            }
            .padding(.vertical, 1)
        } else {
            HStack(spacing: 6) {
                Text(shortDate(row.date))
                    .font(.system(size: 12.5, weight: selected ? .semibold : .regular))
                    .foregroundStyle(selected ? accentColor : Color.primary)
                    .monospacedDigit()
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
                    .frame(minWidth: 62, alignment: .leading)
                let session = sessionLabel(row.title, date: row.date)
                let scheduled = session.isEmpty || (session.hasPrefix("第") && session.hasSuffix("节"))
                if scheduled {
                    Text(weekday(row.date))
                        .font(.system(size: 11))
                        .foregroundStyle(selected ? accentColor.opacity(0.78) : Color.secondary)
                        .fixedSize()
                }
                Text(session)
                    .font(.system(size: scheduled ? 11 : 12))
                    .foregroundStyle(selected ? accentColor : Color.primary)
                    .lineLimit(1)
                    .help(session)
                Spacer(minLength: 0)
                badge
            }
        }
    }

    @ViewBuilder private var badge: some View {
        if row.isLocal && !model.personal {
            // Not yet in data: the one state in this list that needs the user.
            HStack(spacing: 4) {
                Circle().fill(Color.orange).frame(width: 6, height: 6)
                Text(row.approved ? "待推送" : "待审核").font(.caption2.weight(.medium))
            }
            .foregroundStyle(.orange)
        } else if row.isExternal {
            Image(systemName: "sparkles")
                .font(.system(size: 10, weight: .medium))
                .foregroundStyle(AppTheme.accent(for: accent).opacity(selected ? 0.95 : 0.72))
                .help("Gemini 外部成稿")
                .accessibilityLabel("外部成稿")
        }
    }
}

func courseTint(_ id: String) -> Color {
    let palette: [Color] = [
        Color(red: 0.36, green: 0.55, blue: 0.85), Color(red: 0.36, green: 0.68, blue: 0.62),
        Color(red: 0.84, green: 0.55, blue: 0.36), Color(red: 0.62, green: 0.50, blue: 0.82),
        Color(red: 0.80, green: 0.45, blue: 0.52), Color(red: 0.55, green: 0.66, blue: 0.40),
    ]
    return palette[(Int(id) ?? 0) % palette.count]
}
