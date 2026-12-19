import SwiftUI

struct NoteStyle: Codable, Identifiable, Equatable {
    let id: String
    var name: String
    var content: String
}

struct CoursePromptEntry: Codable, Equatable {
    var courseTitle: String
    var termLabel: String?
    var instructions: String
    var updatedAt: Int?
}

struct SummaryPromptsSnapshot: Decodable, Equatable {
    let configPath: String
    let maxChars: Int
    let defaultProfile: String
    let profiles: [NoteStyle]
    let activeProfile: String
    let courseInstructions: [String: CoursePromptEntry]
}

struct SummaryPromptsDraft: Equatable {
    var profiles: [NoteStyle]
    var activeProfile: String
    var courseInstructions: [String: CoursePromptEntry]

    init(from snapshot: SummaryPromptsSnapshot) {
        profiles = snapshot.profiles
        activeProfile = snapshot.activeProfile
        courseInstructions = snapshot.courseInstructions.mapValues { entry in
            CoursePromptEntry(
                courseTitle: entry.courseTitle,
                termLabel: entry.termLabel,
                instructions: entry.instructions.trimmingCharacters(in: .whitespacesAndNewlines),
                updatedAt: entry.updatedAt
            )
        }
    }

    var selected: NoteStyle? { profiles.first { $0.id == activeProfile } }

    mutating func setStyle(_ style: NoteStyle) {
        if let index = profiles.firstIndex(where: { $0.id == style.id }) {
            profiles[index] = style
        } else {
            profiles.append(style)
        }
        activeProfile = style.id
    }

    mutating func deleteSelected() {
        profiles.removeAll { $0.id == activeProfile }
        activeProfile = "default"
    }

    func encodedPayload(maxChars: Int) throws -> Data {
        let styles = try profiles.map { style in
            let text = style.content.replacingOccurrences(of: "\r\n", with: "\n")
                .trimmingCharacters(in: .whitespacesAndNewlines)
            guard text.unicodeScalars.count <= maxChars else {
                throw BridgeError(message: "「\(style.name)」不能超过 \(maxChars) 个字符")
            }
            return ["id": style.id, "name": style.name, "content": text]
        }
        var coursesPayload: [String: [String: String]] = [:]
        for (courseId, entry) in courseInstructions {
            let trimmed = entry.instructions.replacingOccurrences(of: "\r\n", with: "\n")
                .trimmingCharacters(in: .whitespacesAndNewlines)
            if trimmed.isEmpty { continue }
            guard trimmed.unicodeScalars.count <= maxChars else {
                throw BridgeError(message: "课程 \(courseId) 提示词不能超过 \(maxChars) 个字符")
            }
            var entryPayload: [String: String] = [
                "course_title": entry.courseTitle,
                "instructions": trimmed,
            ]
            if let term = entry.termLabel, !term.isEmpty {
                entryPayload["term_label"] = term
            }
            coursesPayload[courseId] = entryPayload
        }
        let root: [String: Any] = ["course_instructions": coursesPayload,
                                   "active_profile": activeProfile, "profiles": styles]
        return try JSONSerialization.data(withJSONObject: root)
    }
}

struct SummaryPromptsSettings: View {
    private static let allTerms = "全部学期"

    struct CourseOption: Identifiable, Hashable {
        let id: String
        let title: String
        let termLabel: String
    }

    let model: AppModel
    let snapshot: SummaryPromptsSnapshot?
    let loadError: String?
    @Binding var draft: SummaryPromptsDraft?
    let accent: Color
    let retryLoad: () -> Void

    @State private var selectedTerm = ""
    @State private var courseQuery = ""
    @State private var selectedCourseId = ""
    @State private var confirmClearCourseId: String?

    private var availableCourses: [CourseOption] {
        var map: [String: (title: String, term: String)] = [:]
        for row in model.noteRows where !row.courseId.isEmpty {
            let existing = map[row.courseId]
            let title = row.courseTitle.isEmpty ? (existing?.title ?? "") : row.courseTitle
            let term = (row.termLabel.isEmpty || row.termLabel == "其他") ? (existing?.term ?? "") : row.termLabel
            map[row.courseId] = (title, term)
        }
        let newestTerm = model.termLabels.first ?? ""
        for course in model.inventory?.courses ?? [] where !course.courseId.isEmpty {
            let existing = map[course.courseId]
            if existing == nil {
                map[course.courseId] = (course.courseTitle, newestTerm)
            } else if existing?.term.isEmpty == true && !newestTerm.isEmpty {
                map[course.courseId] = (existing?.title ?? course.courseTitle, newestTerm)
            }
        }
        for (courseId, entry) in draft?.courseInstructions ?? [:] where !courseId.isEmpty {
            let existing = map[courseId]
            let title = entry.courseTitle.isEmpty ? (existing?.title ?? "课程 \(courseId)") : entry.courseTitle
            let term = (entry.termLabel ?? "").isEmpty ? (existing?.term ?? "") : (entry.termLabel ?? "")
            if existing == nil || existing?.term.isEmpty == true {
                map[courseId] = (title, term)
            }
        }
        let options = map.map { CourseOption(id: $0.key, title: $0.value.title, termLabel: $0.value.term) }
            .sorted { ($0.title, $0.termLabel, $0.id) < ($1.title, $1.termLabel, $1.id) }
        return model.courseSequence.sorted(options) { ($0.termLabel, $0.id, $0.title) }
    }

    private var termOptions: [String] {
        var ordered: [String] = []
        for label in model.termLabels where !label.isEmpty && !ordered.contains(label) {
            ordered.append(label)
        }
        for course in availableCourses where !course.termLabel.isEmpty && !ordered.contains(course.termLabel) {
            ordered.append(course.termLabel)
        }
        return [Self.allTerms] + ordered
    }

    private var activeTerm: String {
        if termOptions.contains(selectedTerm) { return selectedTerm }
        return model.termLabels.first ?? Self.allTerms
    }

    private var filteredCourses: [CourseOption] {
        let query = courseQuery.trimmingCharacters(in: .whitespacesAndNewlines)
        return availableCourses.filter { option in
            let termMatch = activeTerm == Self.allTerms || option.termLabel == activeTerm || option.termLabel.isEmpty
            let queryMatch = query.isEmpty
                || option.title.localizedCaseInsensitiveContains(query)
                || option.id.localizedCaseInsensitiveContains(query)
            return termMatch && queryMatch
        }
    }

    private var activeCourse: CourseOption? {
        filteredCourses.first { $0.id == selectedCourseId } ?? filteredCourses.first
    }

    var body: some View {
        if let snapshot, let currentDraft = draft {
            let maxChars = snapshot.maxChars
            let configuredCount = currentDraft.courseInstructions.values.filter {
                !$0.instructions.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            }.count

            VStack(alignment: .leading, spacing: 16) {
                HStack(alignment: .top, spacing: 12) {
                    Image(systemName: "checkmark.shield.fill")
                        .font(.title3)
                        .foregroundStyle(accent)
                        .padding(.top, 1)
                    VStack(alignment: .leading, spacing: 3) {
                        Text("笔记风格在这台 Mac 的各个工作区共用")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(accent)
                            .fixedSize(horizontal: false, vertical: true)
                        Text("单课要求优先。保存后用于新摘要，不改变已有笔记。")
                            .font(.callout)
                            .foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 14).padding(.vertical, 12)
                .background(AppTheme.accentSoft(for: model.accent), in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).stroke(AppTheme.accentBorder(for: model.accent), lineWidth: 1))

                card {
                    NoteStyleEditor(draft: Binding(get: { draft ?? currentDraft }, set: { draft = $0 }),
                                    snapshot: snapshot)
                }

                card {
                    HStack {
                        Text("单门课程要求").font(.headline)
                        Spacer()
                        Text("已配置 \(configuredCount) 门")
                            .font(.caption).foregroundStyle(.secondary).monospacedDigit()
                    }
                    Text("当某门课的专属要求与全局风格冲突时，优先按本栏要求整理。")
                        .font(.callout).foregroundStyle(.secondary)

                    if !availableCourses.isEmpty {
                        HStack(spacing: 10) {
                            if termOptions.count > 1 {
                                Picker("学期", selection: Binding(
                                    get: { activeTerm },
                                    set: { selectedTerm = $0 }
                                )) {
                                    ForEach(termOptions, id: \.self) { label in
                                        Text(label).tag(label)
                                    }
                                }
                                .labelsHidden()
                                .frame(maxWidth: 195)
                            }
                            HStack(spacing: 6) {
                                Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                                TextField("按课程名或 ID 查找", text: $courseQuery)
                                    .textFieldStyle(.plain)
                                if !courseQuery.isEmpty {
                                    Button { courseQuery = "" } label: {
                                        Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary)
                                    }
                                    .buttonStyle(.plain)
                                }
                            }
                            .font(.callout)
                            .padding(.horizontal, 9).padding(.vertical, 6)
                            .background(AppTheme.paperBackground, in: RoundedRectangle(cornerRadius: 8))
                            .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.primary.opacity(0.12)))
                        }
                    }

                    if let course = activeCourse {
                        let courseText = currentDraft.courseInstructions[course.id]?.instructions ?? ""
                        let courseTrimmed = courseText.trimmingCharacters(in: .whitespacesAndNewlines)

                        HStack {
                            Picker("课程", selection: Binding(
                                get: { course.id },
                                set: { selectedCourseId = $0 }
                            )) {
                                ForEach(filteredCourses) { option in
                                    let hasCustom = !(currentDraft.courseInstructions[option.id]?.instructions
                                        .trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ?? true)
                                    let termSuffix = (activeTerm == Self.allTerms && !option.termLabel.isEmpty)
                                        ? " · \(option.termLabel)" : ""
                                    let customSuffix = hasCustom ? " · 已设" : ""
                                    Text("\(option.title)\(termSuffix)\(customSuffix)").tag(option.id)
                                }
                            }
                            .labelsHidden()
                            Spacer()
                            if !courseTrimmed.isEmpty {
                                Button("清空本课要求", role: .destructive) {
                                    confirmClearCourseId = course.id
                                }
                                .font(.callout)
                            }
                        }

                        TextEditor(text: Binding(
                            get: { draft?.courseInstructions[course.id]?.instructions ?? "" },
                            set: { value in
                                let clean = value.trimmingCharacters(in: .whitespacesAndNewlines)
                                if clean.isEmpty {
                                    draft?.courseInstructions.removeValue(forKey: course.id)
                                } else {
                                    draft?.courseInstructions[course.id] = CoursePromptEntry(
                                        courseTitle: course.title,
                                        termLabel: course.termLabel.isEmpty ? nil : course.termLabel,
                                        instructions: value,
                                        updatedAt: nil
                                    )
                                }
                            }
                        ))
                        .font(.callout)
                        .frame(minHeight: 88)
                        .padding(6)
                        .background(AppTheme.paperBackground, in: RoundedRectangle(cornerRadius: 8))
                        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.primary.opacity(0.12)))

                        HStack {
                            Text("保存后，可在笔记页点击「重新处理 → 重新生成摘要…」按新要求重跑。")
                                .font(.caption).foregroundStyle(.secondary)
                            Spacer()
                            Text("\(courseTrimmed.count) / \(maxChars)")
                                .font(.caption.monospacedDigit())
                                .foregroundStyle(courseTrimmed.count > maxChars ? Color.red : Color.secondary)
                        }
                    } else if !availableCourses.isEmpty {
                        Text("当前学期或搜索条件下没有匹配的课程。")
                            .font(.callout).foregroundStyle(.secondary)
                    } else {
                        Text("暂无可选课程。读取笔记目录或检查新回放后，可在这里按学期和课程单独设置。")
                            .font(.callout).foregroundStyle(.secondary)
                    }
                }
            }
            .onAppear {
                if selectedTerm.isEmpty {
                    selectedTerm = model.termLabels.first ?? Self.allTerms
                }
                if selectedCourseId.isEmpty {
                    selectedCourseId = filteredCourses.first?.id ?? availableCourses.first?.id ?? ""
                }
            }
            .confirmationDialog(
                "清空该门课程的专属要求？",
                isPresented: Binding(
                    get: { confirmClearCourseId != nil },
                    set: { if !$0 { confirmClearCourseId = nil } }
                ),
                titleVisibility: .visible
            ) {
                Button("清空本课要求", role: .destructive) {
                    if let cid = confirmClearCourseId {
                        draft?.courseInstructions.removeValue(forKey: cid)
                    }
                    confirmClearCourseId = nil
                }
                Button("取消", role: .cancel) { confirmClearCourseId = nil }
            } message: {
                Text("清空后将沿用上方的全局笔记风格，点击底部「保存」后生效。")
            }
        } else {
            card {
                if let loadError {
                    Label("无法读取摘要风格设置：\(loadError)", systemImage: "exclamationmark.triangle")
                        .foregroundStyle(.orange)
                    Button("重新读取", action: retryLoad)
                } else {
                    HStack(spacing: 8) {
                        ProgressView().controlSize(.small)
                        Text("正在读取摘要风格设置…").foregroundStyle(.secondary)
                    }
                }
            }
        }
    }

    private func card<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 12, content: content)
            .frame(maxWidth: .infinity, alignment: .leading).padding(16)
            .background(Color(nsColor: .controlBackgroundColor).opacity(0.82), in: RoundedRectangle(cornerRadius: 15))
            .overlay(RoundedRectangle(cornerRadius: 13).stroke(.primary.opacity(0.08)))
    }
}

private struct NoteStyleEditor: View {
    @Binding var draft: SummaryPromptsDraft
    let snapshot: SummaryPromptsSnapshot
    @State private var pending: NoteStyle?
    @State private var deleting = false

    var body: some View {
        let selected = draft.selected
        HStack {
            Picker("全局风格", selection: $draft.activeProfile) {
                Text("默认笔记").tag("default")
                ForEach(draft.profiles) { style in Text(style.name).tag(style.id) }
            }
            Button("新建…") {
                pending = NoteStyle(id: UUID().uuidString, name: "", content: "")
            }
            Menu {
                Button("复制当前风格…") {
                    pending = NoteStyle(id: UUID().uuidString, name: "",
                                        content: selected?.content ?? snapshot.defaultProfile)
                }
                if let selected {
                    Button("重命名…") { pending = selected }
                    Divider()
                    Button("删除风格…", role: .destructive) { deleting = true }
                }
            } label: { Image(systemName: "ellipsis.circle") }
            .menuStyle(.borderlessButton).fixedSize().accessibilityLabel("管理笔记风格")
        }
        .sheet(item: $pending) { style in
            StyleNameSheet(style: style, profiles: draft.profiles) { draft.setStyle($0) }
        }
        .confirmationDialog("删除「\(selected?.name ?? "")」并切回默认笔记？",
                            isPresented: $deleting, titleVisibility: .visible) {
            Button("删除风格", role: .destructive) { draft.deleteSelected() }
            Button("取消", role: .cancel) {}
        }
        if let selected {
            TextEditor(text: Binding(
                get: { draft.profiles.first { $0.id == selected.id }?.content ?? "" },
                set: { text in
                    if let i = draft.profiles.firstIndex(where: { $0.id == selected.id }) {
                        draft.profiles[i].content = text
                    }
                }
            )).id(selected.id).font(.callout).frame(height: 150)
                .padding(6).background(AppTheme.paperBackground, in: RoundedRectangle(cornerRadius: 8))
            let count = selected.content.trimmingCharacters(in: .whitespacesAndNewlines).unicodeScalars.count
            HStack {
                Text("可以指定语言、详略或排版。切换风格会保留草稿。")
                Spacer()
                Text("\(count) / \(snapshot.maxChars)").monospacedDigit()
                    .foregroundStyle(count > snapshot.maxChars ? Color.red : Color.secondary)
            }.font(.caption).foregroundStyle(.secondary)
        } else {
            Text("按课堂顺序整理，长证明分步，补齐必要推导。")
                .font(.callout).foregroundStyle(.secondary)
            DisclosureGroup("查看默认提示词") {
                Text(snapshot.defaultProfile).font(.callout).textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true).padding(.top, 6)
            }
        }
    }
}

private struct StyleNameSheet: View {
    @Environment(\.dismiss) private var dismiss
    @State var style: NoteStyle
    let profiles: [NoteStyle]
    let save: (NoteStyle) -> Void

    var body: some View {
        let name = style.name.trimmingCharacters(in: .whitespacesAndNewlines)
        let duplicate = name == "默认笔记" || profiles.contains {
            $0.id != style.id && $0.name.caseInsensitiveCompare(name) == .orderedSame
        }
        let tooLong = name.unicodeScalars.count > 32
        VStack(alignment: .leading, spacing: 14) {
            Text(profiles.contains { $0.id == style.id } ? "重命名风格" : "新建风格").font(.headline)
            TextField("例如：概率论精读", text: $style.name)
            if duplicate || tooLong {
                Text(duplicate ? "这个名称已被使用" : "名称最多 32 个字符").foregroundStyle(.red)
            }
            HStack {
                Spacer()
                Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("确定") {
                    style.name = name
                    save(style)
                    dismiss()
                }.keyboardShortcut(.defaultAction).disabled(name.isEmpty || duplicate || tooLong)
            }
        }.padding(20).frame(width: 340)
    }
}
