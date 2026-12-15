import SwiftUI

struct SummaryPromptPreset: Decodable, Identifiable, Equatable {
    let id: String
    let title: String
    let description: String
    let isDefault: Bool
    let content: String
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
    let personalProfile: String?
    let usingDefaultProfile: Bool
    let effectiveProfile: String
    let presets: [SummaryPromptPreset]
    let courseInstructions: [String: CoursePromptEntry]
}

struct SummaryPromptsDraft: Equatable {
    var personalProfileText: String
    var courseInstructions: [String: CoursePromptEntry]

    init(from snapshot: SummaryPromptsSnapshot) {
        personalProfileText = snapshot.effectiveProfile
        courseInstructions = snapshot.courseInstructions.mapValues { entry in
            CoursePromptEntry(
                courseTitle: entry.courseTitle,
                termLabel: entry.termLabel,
                instructions: entry.instructions.trimmingCharacters(in: .whitespacesAndNewlines),
                updatedAt: entry.updatedAt
            )
        }
    }

    func normalizedProfile(defaultProfile: String) -> String? {
        let trimmed = personalProfileText.replacingOccurrences(of: "\r\n", with: "\n")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let defaultTrimmed = defaultProfile.replacingOccurrences(of: "\r\n", with: "\n")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed == defaultTrimmed ? nil : trimmed
    }

    func encodedPayload(defaultProfile: String, maxChars: Int) throws -> Data {
        let profile = normalizedProfile(defaultProfile: defaultProfile)
        guard (profile?.unicodeScalars.count ?? 0) <= maxChars else {
            throw BridgeError(message: "全局风格提示词不能超过 \(maxChars) 个字符")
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
        var root: [String: Any] = ["course_instructions": coursesPayload]
        if let profile {
            root["personal_profile"] = profile
        } else {
            root["personal_profile"] = NSNull()
        }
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

    private enum PendingProfileAction: Identifiable, Equatable {
        case preset(SummaryPromptPreset)
        case resetDefault

        var id: String {
            switch self {
            case .preset(let preset): return "preset:" + preset.id
            case .resetDefault: return "resetDefault"
            }
        }

        var title: String {
            switch self {
            case .preset(let preset): return "切换为「\(preset.title)」？"
            case .resetDefault: return "恢复为内置默认风格？"
            }
        }

        var targetContent: String {
            switch self {
            case .preset(let preset): return preset.content
            case .resetDefault: return ""
            }
        }
    }

    @State private var selectedTerm = ""
    @State private var courseQuery = ""
    @State private var selectedCourseId = ""
    @State private var customModeSelected = false
    @State private var pendingProfileAction: PendingProfileAction?
    @State private var confirmClearCourseId: String?
    @FocusState private var profileFocused: Bool

    private func normalized(_ text: String) -> String {
        text.replacingOccurrences(of: "\r\n", with: "\n")
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private func matchedPreset(in snapshot: SummaryPromptsSnapshot, text: String) -> SummaryPromptPreset? {
        let target = normalized(text)
        return snapshot.presets.first { normalized($0.content) == target }
    }

    private func matchedPresetId(in snapshot: SummaryPromptsSnapshot, text: String) -> String? {
        matchedPreset(in: snapshot, text: text)?.id
    }

    private func hasCustomContent(in snapshot: SummaryPromptsSnapshot, text: String) -> Bool {
        let trimmed = normalized(text)
        return !trimmed.isEmpty && matchedPresetId(in: snapshot, text: text) == nil
    }

    private func applyPreset(_ preset: SummaryPromptPreset, snapshot: SummaryPromptsSnapshot) {
        if hasCustomContent(in: snapshot, text: draft?.personalProfileText ?? "") {
            pendingProfileAction = .preset(preset)
            return
        }
        customModeSelected = false
        draft?.personalProfileText = preset.content
    }

    private func requestResetDefault(snapshot: SummaryPromptsSnapshot) {
        if hasCustomContent(in: snapshot, text: draft?.personalProfileText ?? "") {
            pendingProfileAction = .resetDefault
            return
        }
        customModeSelected = false
        draft?.personalProfileText = snapshot.defaultProfile
    }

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
        return map.map { CourseOption(id: $0.key, title: $0.value.title, termLabel: $0.value.term) }
            .sorted { ($0.title, $0.termLabel, $0.id) < ($1.title, $1.termLabel, $1.id) }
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
            let profileTrimmed = currentDraft.personalProfileText.trimmingCharacters(in: .whitespacesAndNewlines)
            let isDefault = currentDraft.normalizedProfile(defaultProfile: snapshot.defaultProfile) == nil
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
                        Text("系统提示词已约束内容准确性与输出格式，你只需要填写个人偏好即可")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(accent)
                            .fixedSize(horizontal: false, vertical: true)
                        Text("个人工作区与项目工作区共用以下偏好设置，不影响防编造、公式排版与目录结构。")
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
                    HStack(alignment: .firstTextBaseline) {
                        Text("全局笔记风格").font(.headline)
                        Text(isDefault ? "内置默认" : "已自定义")
                            .font(.caption)
                            .padding(.horizontal, 7).padding(.vertical, 2)
                            .background(isDefault ? Color.secondary.opacity(0.14) : accent.opacity(0.16),
                                        in: Capsule())
                            .foregroundStyle(isDefault ? Color.secondary : accent)
                        Spacer()
                        Button("恢复默认") {
                            requestResetDefault(snapshot: snapshot)
                        }
                        .disabled(isDefault)
                    }
                    Text("作用于所有课程的组织结构、叙述详略、语言习惯与重点标记方式。")
                        .font(.callout).foregroundStyle(.secondary)

                    let matchedPreset = customModeSelected ? nil : matchedPreset(in: snapshot, text: currentDraft.personalProfileText)
                    let matchedId = matchedPreset?.id
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 8) {
                            ForEach(snapshot.presets) { preset in
                                let active = matchedId == preset.id
                                Button {
                                    applyPreset(preset, snapshot: snapshot)
                                } label: {
                                    Text(active ? "✓ \(preset.title)" : preset.title)
                                        .font(.caption.weight(.medium))
                                }
                                .buttonStyle(.bordered)
                                .tint(active ? accent : nil)
                                .overlay(
                                    RoundedRectangle(cornerRadius: 6)
                                        .stroke(active ? accent : .clear, lineWidth: 1.4)
                                )
                                .help(preset.description)
                            }
                            let customActive = matchedId == nil
                            Button {
                                if matchedId != nil {
                                    draft?.personalProfileText = ""
                                }
                                customModeSelected = true
                                profileFocused = true
                            } label: {
                                Text(customActive ? "✓ 自定义" : "自定义")
                                    .font(.caption.weight(.medium))
                            }
                            .buttonStyle(.bordered)
                            .tint(customActive ? accent : nil)
                            .overlay(
                                RoundedRectangle(cornerRadius: 6)
                                    .stroke(customActive ? accent : .clear, lineWidth: 1.4)
                            )
                            .help("清空预设，自由编写你自己的个人偏好")
                        }
                    }

                    Text(matchedPreset.map { "当前选择：预设「\($0.title)」（点击底部「保存」后生效）" }
                         ?? (profileTrimmed.isEmpty
                             ? "当前选择：自定义（空白，可在下方填写个人偏好后点击「保存」）"
                             : "当前选择：自定义偏好（点击底部「保存」后生效）"))
                        .font(.caption.weight(.medium))
                        .foregroundStyle(accent)

                    ZStack(alignment: .topLeading) {
                        TextEditor(text: Binding(
                            get: { draft?.personalProfileText ?? "" },
                            set: { value in
                                customModeSelected = matchedPresetId(in: snapshot, text: value) == nil
                                draft?.personalProfileText = value
                            }
                        ))
                        .focused($profileFocused)
                        .font(.callout)
                        .frame(minHeight: 135)
                        .padding(6)
                        .background(AppTheme.paperBackground, in: RoundedRectangle(cornerRadius: 8))
                        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.primary.opacity(0.12)))

                        if currentDraft.personalProfileText.isEmpty {
                            Text("写下你的个人偏好，例如：每节先给 3 条核心结论、用通俗语言拆解推导、保留英文专业术语…")
                                .font(.callout)
                                .foregroundStyle(.tertiary)
                                .padding(.horizontal, 11)
                                .padding(.vertical, 10)
                                .allowsHitTesting(false)
                        }
                    }

                    HStack {
                        Text("不必重复写“不编造”或“用 KaTeX”，系统会自动保障。")
                            .font(.caption).foregroundStyle(.secondary)
                        Spacer()
                        Text("\(profileTrimmed.count) / \(maxChars)")
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(profileTrimmed.count > maxChars ? Color.red : Color.secondary)
                    }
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
            .alert(item: $pendingProfileAction) { action in
                Alert(
                    title: Text(action.title),
                    message: Text("将替换当前填写的自定义偏好内容，点击底部「保存」后生效。"),
                    primaryButton: .destructive(Text("替换")) {
                        customModeSelected = false
                        draft?.personalProfileText = action == .resetDefault ? snapshot.defaultProfile : action.targetContent
                    },
                    secondaryButton: .cancel(Text("取消"))
                )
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
