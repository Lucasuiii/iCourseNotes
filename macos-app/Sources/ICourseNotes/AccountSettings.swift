import SwiftUI

struct AccountSettings: View {
    @Environment(AppUpdates.self) private var updates
    @AppStorage(AgyModel.key) private var currentVariant = AgyModel.selection()
    @State private var options = RecognitionOptions()
    @State private var savedOptions = RecognitionOptions()
    let model: AppModel
    var onboarding = false
    @Binding var retainDraft: Bool
    let switchWorkspace: (Bool) -> Void
    var readerSession: ReaderScrollSession? = nil
    private enum Page: String, CaseIterable {
        case welcome = "欢迎", ready = "就绪检查", workspace = "账号", campus = "校园账号", courses = "课程订阅", api = "AI 服务", prompts = "摘要风格", resources = "本地识别", health = "存储与诊断", updates = "版本与功能"
        var icon: String {
            switch self {
            case .welcome: "sun.horizon"
            case .ready: "checkmark.seal"
            case .workspace: "folder"
            case .campus: "graduationcap"
            case .courses: "books.vertical"
            case .resources: "waveform"
            case .updates: "arrow.triangle.2.circlepath"
            case .health: "internaldrive"
            case .api: "sparkles"
            case .prompts: "text.alignleft"
            }
        }
        var hint: String {
            switch self {
            case .welcome: ""
            case .ready: "查看各项准备情况，点击任意一项返回调整。"
            case .health: "只检查本机文件和运行环境，不登录校园或调用 AI。"
            case .workspace: "管理本机账号、个人资料和工作区。头像与用户名更改自动保存。"
            case .campus: "个人与项目工作区共用校园账号。修改后点击「保存」在两个工作区生效。"
            case .courses: "勾选需要生成笔记的课程，本地勾选自动保存；云端订阅需点击「保存并同步」。"
            case .resources: "首次使用需准备语音模型，已有模型可直接校验。"
            case .api: "添加并命名模型，选择默认模型，再为需要的任务单独指定。"
            case .prompts: "在保留事实核对与输出规范的前提下，调整笔记风格与单门课程要求。"
            case .updates: "查看当前版本、检查软件更新，或调整阅读与识别功能。"
            }
        }
    }

    @State private var page = Page.workspace
    @State private var term = 0
    @State private var catalog: [Int: [CampusCourse]] = [:]
    @State private var finishAfterSave = false
    @State private var ai = AISettings()
    @State private var savedAI = AISettings()
    @State private var editingModel: NamedModel?
    @State private var legacyModels = false
    private var settingsToSave: AISettings {
        var settings = ai
        if legacyModels && ai.library == savedAI.library && !onboarding { settings.library = nil }
        return settings
    }
    private var hasAPI: Bool {
        (ai.library?.choice(.summary)?.service ?? ai.primary) != AISettings.official || draft[DesktopCredentials.api] != nil
    }
    @State private var provider: SummaryProvider = .deepSeek
    @State private var savedProvider: SummaryProvider = .deepSeek
    private var pages: [Page] {
        if onboarding { return [.welcome, .campus, .courses, .api, .resources, .ready] }
        return personal ? [.workspace, .campus, .resources, .ready, .health, .updates] : [.workspace, .campus, .health, .updates]
    }
    private var step: Int { pages.firstIndex(of: page) ?? 0 }
    private var loginFilled: Bool { draft["STUID"] != nil && draft["UISPSW"] != nil }
    @State private var draft: DesktopCredentials.Values = [:]
    @State private var saved: DesktopCredentials.Values = [:]
    @State private var followCloud = false
    @State private var savedFollowCloud = false
    @State private var profile = DisplayProfile(defaults: LocalAccount.current.defaults)
    @State private var savedProfile = DisplayProfile(defaults: LocalAccount.current.defaults)
    @State private var cloud = CloudSubscription()
    @State private var confirmCloud = false
    @State private var repository = ""
    private var cloudChanged: Bool { !personal && cloud.changed }
    @State private var courses = ""
    @State private var savedCourses = ""
    @State private var checks: [Page: String] = [:]
    @State private var message = ""
    @State private var failed = false
    @State private var busy = false
    @State private var loaded = false
    @State private var showOTP = false
    @State private var enrolling = false
    @State private var otpAvailableFor: String?
    private var otpCandidate: String? {
        guard personal, loaded, draft["UIS_OTP_SECRET"] == nil,
              let id = draft["STUID"]?.trimmingCharacters(in: .whitespacesAndNewlines),
              !id.isEmpty else { return nil }
        return id
    }
    @State private var confirmReset = false
    @State private var confirmCampusReload = false
    @State private var confirmSwitch = false
    @State private var promptSnapshot: SummaryPromptsSnapshot?
    @State private var promptDraft: SummaryPromptsDraft?
    @State private var savedPromptDraft: SummaryPromptsDraft?
    @State private var promptLoadError: String?
    // Scoped save state (per side-effect boundary)
    @State private var savingAI = false
    @State private var aiSaveError: String?
    @State private var savingAPIKey = false
    @State private var apiKeyMessage = ""
    @State private var apiKeyFailed = false
    @State private var savingCampus = false
    @State private var campusMessage = ""
    @State private var campusFailed = false
    @State private var savingCourses = false
    @State private var coursesSaveError: String?
    @State private var savingCloud = false
    @State private var cloudMessage = ""
    @State private var cloudFailed = false
    @State private var savingPrompts = false
    @State private var promptsMessage = ""
    @State private var promptsFailed = false
    @State private var savingProfile = false
    @State private var profileMessage = ""
    private var profileChanged: Bool { profile != savedProfile }
    private var campusChanged: Bool { DesktopCredentials.campus.contains { draft[$0] != saved[$0] } }
    private var apiKeyChanged: Bool { draft[DesktopCredentials.api] != saved[DesktopCredentials.api] }
    private var aiConfigChanged: Bool { ai != savedAI }
    private var aiUnsaved: Bool { loaded && (aiConfigChanged || apiKeyChanged || aiSaveError != nil) }
    private var promptsChanged: Bool { promptDraft != savedPromptDraft }
    private var credentialsChanged: Bool { ai != savedAI || draft != saved }
    private var localChanged: Bool { followCloud != savedFollowCloud || courses != savedCourses }
    private var anyUnsaved: Bool {
        profileChanged || cloudChanged || localChanged || campusChanged || apiKeyChanged ||
        aiConfigChanged || aiSaveError != nil || coursesSaveError != nil ||
        provider != savedProvider || options.variant != savedOptions.variant || promptsChanged
    }
    private var anyBusy: Bool {
        busy || savingAI || savingAPIKey || savingCampus || savingCourses ||
        savingCloud || savingPrompts || savingProfile
    }
    private var changed: Bool { onboarding ? (anyUnsaved) : anyUnsaved }
    @Environment(\.colorScheme) private var scheme
    private var accent: Color {
        guard model.accent == .clay else { return AppTheme.accent(for: model.accent) }
        return scheme == .dark ? Color(red: 0.79, green: 0.71, blue: 0.60) :
            Color(red: 0.60, green: 0.34, blue: 0.22)
    }
    private var personal: Bool { model.personal }

    private func field(_ key: String) -> Binding<String> {
        Binding(get: { draft[key] ?? "" }, set: { value in
            if key != DesktopCredentials.api && value != draft[key] { catalog = [:] }
            if key == "STUID", value != draft[key] {
                if onboarding && personal && draft[key] != nil { courses = "" }
                draft["UISPSW"] = nil
                draft["UIS_OTP_SECRET"] = nil
            }
            draft[key] = value.isEmpty ? nil : value
            checks[key == DesktopCredentials.api ? .api : .campus] = nil
            if key == DesktopCredentials.api { apiKeyMessage = ""; apiKeyFailed = false }
            else { campusMessage = ""; campusFailed = false }
            message = ""
        })
    }

    private func selectConfiguration(_ tab: WorkbenchTab) {
        guard !onboarding else { return }
        switch tab {
        case .api: page = .api
        case .courses: page = .courses
        case .prompts: page = .prompts
        case .settings: page = .workspace
        case .campus: page = .campus
        case .health: page = .health
        case .updates: page = .updates
        case .resources: page = .resources
        case .ready: page = .ready
        default: return
        }
        message = ""
    }

    private var setupSidebar: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 9) {
                Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 37, height: 37)
                Text("iCourseNotes").font(.system(size: 15, weight: .semibold, design: .serif))
            }.padding(.leading, 8).padding(.bottom, 22)
            if onboarding {
                HStack { Text("首次设置"); Spacer(); Text("\(step + 1) / \(pages.count)").monospacedDigit() }.font(.callout.weight(.medium)).foregroundStyle(.secondary)
                HStack(spacing: 4) {
                    ForEach(pages.indices, id: \.self) { index in
                        Capsule().fill(index <= step ? accent.opacity(0.82) : AppTheme.guideLine).frame(height: 3)
                    }
                }.padding(.top, 4).padding(.bottom, 15)
            }
            ForEach(pages, id: \.self) { item in
                Button { page = item; message = "" } label: {
                    HStack(spacing: 10) {
                        Image(systemName: item.icon).font(.system(size: 15, weight: .regular))
                            .frame(width: 24, height: 26)
                            .foregroundStyle(page == item ? accent : Color.secondary.opacity(0.95))
                        Text(item.rawValue).fontWeight(page == item ? .semibold : .regular)
                        Spacer()
                        if isVerified(item) { Image(systemName: "checkmark").font(.caption).foregroundStyle(.secondary) }
                    }
                    .padding(.horizontal, 10).frame(height: 44)
                    .background(page == item ? accent.opacity(0.11) : .clear, in: RoundedRectangle(cornerRadius: 9))
                    .foregroundStyle(page == item ? accent : Color.primary.opacity(0.78))
                    .contentShape(Rectangle())
                }.buttonStyle(.plain)
            }
            Spacer()
            if model.installer.running, page != .resources {
                Button { page = .resources } label: {
                    VStack(alignment: .leading, spacing: 6) {
                        if model.installer.downloading {
                            ProgressView(value: model.installer.progress)
                            Text(model.installer.status).monospacedDigit()
                        } else { Text(model.installer.status) }
                    }.font(.caption).padding(.bottom, 10)
                }.buttonStyle(.plain)
            }
            Label(personal ? "个人工作区" : "项目工作区", systemImage: personal ? "internaldrive" : "arrow.triangle.2.circlepath")
                .font(.callout).foregroundStyle(.secondary).padding(.leading, 10)
        }.padding(.horizontal, 14).padding(.vertical, 24).frame(width: 204).background(AppTheme.sidebarBackground)
    }

    var body: some View {
        HStack(spacing: 0) {
            if onboarding {
                setupSidebar
                Divider()
            }
            VStack(spacing: 0) {
                ScrollView {
                    VStack(alignment: .leading, spacing: 18) {
                        VStack(alignment: .leading, spacing: 6) {
                            if page != .welcome {
                                Text(page.rawValue).font(.system(size: 24, weight: .semibold))
                                Text(page.hint).foregroundStyle(.secondary)
                            }
                        }
                        if !onboarding, !loaded, model.bridge != nil, page != .health, page != .updates {
                            card {
                                HStack {
                                    Text(message.isEmpty ? "未能读取当前设置。" : message)
                                        .font(.callout).foregroundStyle(failed ? Color.red : Color.secondary)
                                    Spacer()
                                    Button("重新读取") { perform(.load) }.disabled(busy)
                                }
                            }
                        }
                        if page == .updates {
                            card {
                                Label("软件更新", systemImage: "arrow.triangle.2.circlepath").font(.headline)
                                UpdatePanel(updates: updates, model: model, hasChanges: anyUnsaved)
                            }
                            if readerSession != nil || model.bridge != nil {
                                card { FeaturesCard(session: readerSession, bridge: model.bridge) }
                            }
                        } else if let bridge = model.bridge {
                            switch page {
                            case .welcome: welcome
                            case .ready: readiness
                            case .workspace: workspace(bridge)
                            case .updates: EmptyView()
                            case .health: WorkspaceHealth(model: model, bridge: bridge)
                            case .campus: campus
                            case .api: api
                            case .prompts:
                                SummaryPromptsSettings(
                                    model: model,
                                    snapshot: promptSnapshot,
                                    loadError: promptLoadError,
                                    draft: $promptDraft,
                                    accent: accent,
                                    retryLoad: { perform(.loadPrompts) }
                                )
                                if !onboarding, promptSnapshot != nil {
                                    scopedActionBar(
                                        busy: savingPrompts,
                                        status: promptsMessage,
                                        failed: promptsFailed,
                                        dirty: promptsChanged,
                                        revertTitle: "放弃修改",
                                        saveTitle: "保存",
                                        revert: {
                                            promptDraft = savedPromptDraft
                                            promptsMessage = ""
                                            promptsFailed = false
                                        },
                                        save: { savePrompts(bridge) }
                                    )
                                }
                            case .courses:
                                card {
                                    if !personal {
                                        Toggle("本地沿用云端笔记库订阅", isOn: $followCloud)
                                        Text("勾选课程后自动改用独立清单。关闭沿用并清空本地勾选，可暂停本地默认检查。")
                                            .font(.callout).foregroundStyle(.secondary)
                                    }
                                    CourseChooser(sequence: model.courseSequence, ids: $courses, term: $term, courses: catalog[term],
                                                  fetch: { perform(.check(.courses)) }, canFetch: loginFilled || (!personal && draft["STUID"] == nil),
                                                  project: personal ? nil : bridge, cloud: $cloud.ids)
                                        .id(bridge.courseKey)
                                        .onChange(of: courses) { _, value in
                                            if value != savedCourses { followCloud = false }
                                        }
                                    if !onboarding {
                                        HStack(spacing: 10) {
                                            if savingCourses {
                                                ProgressView().controlSize(.small)
                                                Text("正在保存本地订阅…").font(.callout).foregroundStyle(.secondary)
                                            } else if let error = coursesSaveError {
                                                Text(error).font(.callout).foregroundStyle(.orange)
                                                    .fixedSize(horizontal: false, vertical: true)
                                                Spacer()
                                                Button("重试") { saveLocalCourses(bridge) }
                                            }
                                        }
                                    }
                                    if !personal {
                                        Divider()
                                        HStack {
                                            Button("清空本地和云端订阅") {
                                                followCloud = false
                                                courses = ""
                                                cloud.pause()
                                            }
                                            Spacer()
                                        }
                                        Text("确认保存云端订阅后暂停所有学期的自动识别，保留已有笔记。仍可临时选课。")
                                            .font(.callout).foregroundStyle(.secondary)
                                        if !onboarding {
                                            scopedActionBar(
                                                busy: savingCloud,
                                                status: cloudMessage,
                                                failed: cloudFailed,
                                                dirty: cloudChanged,
                                                revertTitle: "取消",
                                                saveTitle: "保存并同步",
                                                revert: {
                                                    cloud.restore()
                                                    cloudMessage = ""
                                                    cloudFailed = false
                                                },
                                                save: { requestCloudSave() }
                                            )
                                        }
                                    }
                                }
                            case .resources:
                                card { ModelSetup(installer: model.installer, bridge: bridge) }
                                Label("已包含 Python、FFmpeg、OCR 和语音活动检测组件", systemImage: "shippingbox")
                                    .font(.callout).foregroundStyle(.secondary)
                            }
                        } else {
                            Text("请先在主窗口关联已安装的 iCourseNotes 运行环境。")
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading).padding(26)
                }.id(page).disabled(busy || (!loaded && page != .health && page != .updates) || (updates.progress != nil && page != .updates))
                if onboarding {
                    Divider()
                    HStack {
                        if busy { ProgressView().controlSize(.small) }
                        Text(message.isEmpty && changed ? "有未保存的更改" : message)
                            .font(.callout).foregroundStyle(failed ? Color.red : Color.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer()
                        Button("稍后设置") { finishSetup(openRecognition: false) }
                            .help("关闭引导，未保存的输入将被清除")
                        if step > 0 { Button("上一步") { page = pages[step-1]; message = "" } }
                        Button(nextTitle) { advance() }.buttonStyle(.borderedProminent)
                            .keyboardShortcut(.defaultAction).disabled(!loaded)
                    }.disabled(busy).padding(.horizontal, 22).frame(minHeight: 62)
                }
            }.background(AppTheme.paperBackground)
        }
        .frame(maxWidth: onboarding ? 814 : 880, maxHeight: onboarding ? 580 : .infinity)
        .frame(width: onboarding ? 814 : nil, height: onboarding ? 580 : nil)
        .onChange(of: model.workbenchTab, initial: true) { _, tab in selectConfiguration(tab) }
        .onChange(of: page) { _, page in
            guard !onboarding, model.section == .workbench, model.workbenchTab.isConfiguration else { return }
            let target: WorkbenchTab
            switch page {
            case .api: target = .api
            case .courses: target = .courses
            case .prompts: target = .prompts
            case .campus: target = .campus
            case .health: target = .health
            case .updates: target = .updates
            case .resources: target = .resources
            case .ready: target = .ready
            default: target = .settings
            }
            if target != model.workbenchTab { model.showWorkbench(target) }
        }
        .onChange(of: aiUnsaved) { _, pending in
            model.hasUnsavedAISettings = pending
        }
        .onChange(of: anyUnsaved) { _, pending in
            if pending && !busy { message = ""; failed = false }
        }
        .onChange(of: anyBusy || anyUnsaved) { _, needed in retainDraft = needed }
        .task(id: profile) {
            guard !onboarding, loaded, profile != savedProfile else { return }
            try? await Task.sleep(for: .milliseconds(350))
            guard !Task.isCancelled else { return }
            saveProfileNow()
        }
        .task(id: ai) {
            guard !onboarding, loaded, let bridge = model.bridge, ai != savedAI else { return }
            try? await Task.sleep(for: .milliseconds(150))
            guard !Task.isCancelled else { return }
            saveAISettings(bridge)
        }
        .task(id: "\(followCloud)|\(courses)") {
            guard !onboarding, loaded, let bridge = model.bridge, localChanged else { return }
            try? await Task.sleep(for: .milliseconds(350))
            guard !Task.isCancelled else { return }
            saveLocalCourses(bridge)
        }
        .tint(accent)
        .onAppear {
            if onboarding { page = model.account.defaults.bool(forKey: "personalSetupComplete") ? .resources : .welcome }
            perform(.load)
        }
        .onChange(of: currentVariant) { _, id in
            if options.variant == savedOptions.variant { options.variant = id }
            savedOptions.variant = id
        }
        .onDisappear {
            model.hasUnsavedAISettings = false
            ai = AISettings(); savedAI = AISettings(); draft = [:]; saved = [:]
            promptSnapshot = nil; promptDraft = nil; savedPromptDraft = nil; promptLoadError = nil
            aiSaveError = nil; coursesSaveError = nil
            apiKeyMessage = ""; apiKeyFailed = false
            campusMessage = ""; campusFailed = false
            cloudMessage = ""; cloudFailed = false
            promptsMessage = ""; promptsFailed = false
            profileMessage = ""
            catalog = [:]; checks = [:]; loaded = false
        }
        .alert(cloud.ids.isEmpty ? "暂停云端自动识别？" : "替换云端全部课程？", isPresented: $confirmCloud) {
            Button("取消", role: .cancel) {}
            Button("确认保存", role: .destructive) {
                if onboarding { perform(.save) }
                else if let bridge = model.bridge { saveCloud(bridge) }
            }
        } message: {
            Text(cloud.ids.isEmpty
                 ? "将清空 \(repository) 所有学期的云端订阅。已有笔记不会删除。"
                 : "将把 \(repository) 的云端订阅替换为 \(cloud.ids)。未列出的课程将停止自动识别，包括其他学期。")
        }
        .confirmationDialog("清除共用校园账号和当前工作区的 API Key？", isPresented: $confirmReset, titleVisibility: .visible) {
            Button("删除凭据", role: .destructive) { perform(.reset) }
        } message: { Text("笔记库密钥和原项目文件均保留。若项目文件配置了校园账号，两个工作区将继续沿用。") }
        .confirmationDialog("从项目重新填入校园账号？", isPresented: $confirmCampusReload, titleVisibility: .visible) {
            Button("重新填入") { perform(.reloadCampus) }
        } message: { Text("替换表单中的学号、密码和双重验证密钥。AI 密钥保持不变，点击保存后才会写入钥匙串。") }
        .confirmationDialog("切换工作区？", isPresented: $confirmSwitch, titleVisibility: .visible) {
            Button("切换工作区") { perform(.changeWorkspace) }
        } message: { Text("两个工作区共用校园账号，API 密钥、模型配置和笔记各自保存。") }
    }

    private func scopedActionBar(
        busy: Bool,
        status: String,
        failed: Bool,
        dirty: Bool,
        revertTitle: String,
        saveTitle: String,
        revert: @escaping () -> Void,
        save: @escaping () -> Void
    ) -> some View {
        HStack(spacing: 10) {
            if busy { ProgressView().controlSize(.small) }
            if !status.isEmpty {
                Text(status)
                    .font(.callout)
                    .foregroundStyle(failed ? Color.red : Color.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            } else if dirty {
                Text("有未保存的更改")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }
            Spacer()
            if dirty || !status.isEmpty {
                Button(revertTitle, action: revert).disabled(busy || !dirty)
                Button(saveTitle, action: save).buttonStyle(.borderedProminent).disabled(busy || !dirty)
            }
        }
        .padding(.top, 4)
    }

    private func card<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 14, content: content)
            .frame(maxWidth: .infinity, alignment: .leading).padding(16)
            .background(Color(nsColor: .controlBackgroundColor).opacity(0.82), in: RoundedRectangle(cornerRadius: 15))
            .overlay(RoundedRectangle(cornerRadius: 13).stroke(.primary.opacity(0.08)))
    }

    private func workspace(_ bridge: Bridge) -> some View {
        Group {
            card {
                AccountChooser(model: model, switchWorkspace: switchWorkspace).disabled(anyUnsaved)
                ProfileEditor(profile: $profile)
                if !onboarding, savingProfile || !profileMessage.isEmpty {
                    HStack(spacing: 8) {
                        if savingProfile { ProgressView().controlSize(.small) }
                        Text(savingProfile ? "正在保存…" : profileMessage)
                            .font(.callout).foregroundStyle(.secondary)
                    }
                }
            }
            card {
                Label("工作区", systemImage: "folder").font(.headline)
                ForEach([true, false], id: \.self) { local in
                    if !local { Divider() }
                    Button { if local != personal { confirmSwitch = true } } label: {
                        HStack(spacing: 13) {
                            Image(systemName: local ? "internaldrive" : "arrow.triangle.2.circlepath")
                                .font(.title2).foregroundStyle(accent).frame(width: 35, height: 35)
                                .background(accent.opacity(0.1), in: RoundedRectangle(cornerRadius: 9))
                            VStack(alignment: .leading, spacing: 4) {
                                Text(local ? "个人工作区" : "项目工作区").font(.headline)
                                Text(local ? "只在本机保存笔记，不访问 GitHub。" : bridge.hasProjectSettings ? "使用已有项目的订阅与 GitHub 同步。" : "当前运行环境未关联同步项目。")
                                    .font(.callout).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Image(systemName: local == personal ? "checkmark.circle.fill" : "circle")
                                .font(.title3).foregroundStyle(local == personal ? accent : Color.secondary)
                        }.contentShape(Rectangle())
                    }.buttonStyle(.plain).disabled(changed || (!local && !bridge.hasProjectSettings))
                }
                if bridge.account != .original && !bridge.hasProjectSettings {
                    Button("关联独立项目…") {
                        let panel = NSOpenPanel()
                        panel.canChooseFiles = false
                        panel.canChooseDirectories = true
                        guard panel.runModal() == .OK, let url = panel.url else { return }
                        guard model.canSwitchWorkspace else { message = "请等当前任务完成。"; return }
                        guard Bridge(projectRoot: url).hasProjectSettings else { message = "请选择已配置的项目目录。"; return }
                        guard Bridge.availableProject(url, for: bridge.account) else {
                            message = "此项目已关联其他本机账号，请选择独立的项目目录。"; return
                        }
                        bridge.account.defaults.set(url.path, forKey: "projectRoot")
                        switchWorkspace(false)
                    }.disabled(changed)
                }
            }
            if !personal {
                card {
                    RepositoryPicker(model: model, bridge: bridge, hasChanges: changed) {
                        switchWorkspace(false)
                    }
                }
            }
            card {
                Label("本机数据", systemImage: "lock.shield").font(.headline)
                Text(personal ? "个人笔记库自动加密。清除登录凭据不会删除笔记或笔记库密钥。" :
                        "导入只补全空缺的账号和 API Key。清除钥匙串凭据后，将继续使用项目文件。")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                HStack {
                    Image(systemName: "folder").foregroundStyle(accent)
                    Text(bridge.projectRoot.path).lineLimit(1).truncationMode(.middle).help(bridge.projectRoot.path)
                    Spacer()
                    Button("在访达中显示") { NSWorkspace.shared.selectFile(nil, inFileViewerRootedAtPath: bridge.projectRoot.path) }
                }.font(.callout).foregroundStyle(.secondary)
                HStack {
                    if !personal { Button("导入项目凭据") { perform(.importLegacy) } }
                    Spacer()
                    Button("清除凭据…", role: .destructive) { confirmReset = true }.disabled((saved.isEmpty && savedAI == AISettings()) || changed)
                }
            }
        }
    }

    private var welcome: some View {
        VStack(alignment: .leading, spacing: 19) {
            CampusBanner()
            Text("欢迎使用 iCourseNotes").font(.system(size: 27, weight: .semibold, design: .serif))
            Text("从个人课表选择课程，把课堂回放整理成可搜索的笔记。")
                .font(.title3).foregroundStyle(.secondary)
            Divider()
            ForEach([Page.campus, .courses, .api, .resources], id: \.self) { item in
                HStack(spacing: 12) {
                    Image(systemName: item.icon).frame(width: 24).foregroundStyle(accent.opacity(0.8))
                    Text(item.rawValue).fontWeight(.medium).frame(width: 70, alignment: .leading)
                    Text(item == .campus ? "使用复旦统一身份认证" : item == .courses ? "按学期勾选，随时调整" :
                         item == .api ? "选择本机模型或 API 服务" : "下载 4.08 GB 模型，或复用已有文件")
                        .foregroundStyle(.secondary)
                }
            }
        }
    }

    private func readinessRow(_ item: Page, _ detail: String, ok: Bool) -> some View {
        Button {
            page = item
            message = ""
        } label: {
            HStack(spacing: 12) {
                Image(systemName: item.icon).frame(width: 24).foregroundStyle(accent.opacity(0.8))
                Text(item.rawValue).fontWeight(page == item ? .semibold : .regular)
                Spacer()
                Text(detail).font(.callout).foregroundStyle(.secondary)
                Image(systemName: ok ? "checkmark.circle.fill" : "circle.dashed")
                    .foregroundStyle(ok ? Color(red: 0.38, green: 0.53, blue: 0.45) : .secondary)
                Image(systemName: "chevron.right").foregroundStyle(.tertiary)
            }.padding(.vertical, 6).contentShape(Rectangle())
        }.buttonStyle(.plain)
    }

    private var readiness: some View {
        let count = (try? PersonalWorkspace.normalize(courses).split(separator: ",").count) ?? 0
        let agy = ai.library?.choice(.summary)?.isAgy ?? (provider == .gemini)
        return VStack(alignment: .leading, spacing: 16) {
            card {
                readinessRow(.campus, checks[.campus].map { feedback($0, .campus) } ?? (loginFilled ? "已填写 · 未验证" : "待填写"), ok: isVerified(.campus))
                Divider()
                readinessRow(.courses, count == 0 ? "未订阅 · 可稍后选课" : "已选 " + String(count) + " 门", ok: count > 0)
                Divider()
                readinessRow(.api, agy ? "Antigravity · 需本机登录" :
                    (ai.library?.choice(.summary)?.service ?? ai.primary) != AISettings.official ? (ai.library?.choice(.summary)?.name ?? ai.title(ai.primary)) + " · 已配置" : checks[.api].map { feedback($0, .api) } ?? (!hasAPI ? "待填写" : "已填写 · 未验证"),
                    ok: !agy && ai.primary == AISettings.official && isVerified(.api))
                Divider()
                readinessRow(.resources, model.installer.status, ok: model.installer.ready)
            }
            Label(model.installer.ready ? "本地模型已就绪。识别前请先检查新回放。" : "可以先保存设置。模型校验通过后即可开始识别。",
                  systemImage: "info.circle").foregroundStyle(.secondary)
            privacy
        }
    }

    private var campus: some View {
        VStack(alignment: .leading, spacing: 18) {
            card {
                LabeledContent("复旦学号") { TextField("输入学号", text: field("STUID")).textFieldStyle(.roundedBorder).controlSize(.large).frame(width: 315) }
                Divider()
                LabeledContent("UIS 密码") { PrivateEntry(title: "统一身份认证密码", text: field("UISPSW")).frame(width: 315) }
                Divider()
                if let student = otpCandidate, otpAvailableFor == student {
                    HStack {
                        Label("本机项目有该学号的双重验证密钥", systemImage: "key.fill")
                            .font(.callout)
                        Spacer()
                        Button("导入密钥") { perform(.importOTP(student)) }
                    }
                    Text("仅填入验证器密钥，保存后两个工作区共用。")
                        .font(.callout).foregroundStyle(.secondary)
                }
                HStack {
                    Label(draft["UIS_OTP_SECRET"] == nil ? "校园动态口令" : "已配置校园动态口令", systemImage: "lock.shield")
                    Spacer()
                    Button("短信验证绑定…") { enrolling = true }.disabled(!loginFilled)
                }
                Text("也可以在登录时手动输入验证器的六位动态码。")
                    .font(.callout).foregroundStyle(.secondary)
                DisclosureGroup(draft["UIS_OTP_SECRET"] == nil ? "自动验证（可选）" : "已填写自动验证密钥", isExpanded: $showOTP) {
                    SecureField("验证器绑定密钥（Base32）", text: field("UIS_OTP_SECRET")).padding(.top, 6)
                    Text("后台识别可用绑定密钥自动验证。清空并保存后恢复手动输入。")
                        .font(.callout).foregroundStyle(.secondary)
                }
                if onboarding {
                    Text("下一步会登录并读取本学期个人课表。不会下载回放或生成笔记。").font(.callout).foregroundStyle(.secondary)
                } else {
                    probe(.campus, "验证登录")
                    if !personal {
                        Button("从项目重新填入校园账号…") { confirmCampusReload = true }
                    }
                    Divider()
                    scopedActionBar(
                        busy: savingCampus,
                        status: campusMessage,
                        failed: campusFailed,
                        dirty: campusChanged,
                        revertTitle: "还原",
                        saveTitle: "保存",
                        revert: {
                            for key in DesktopCredentials.campus { draft[key] = saved[key] }
                            catalog = [:]
                            checks[.campus] = nil
                            campusMessage = ""
                            campusFailed = false
                        },
                        save: { if let bridge = model.bridge { saveCampus(bridge) } }
                    )
                }
            }
            privacy
        }
        .sheet(isPresented: $enrolling) {
            if let bridge = model.bridge, let student = draft["STUID"], let password = draft["UISPSW"] {
                CampusEnrollment(bridge: bridge, student: student.trimmingCharacters(in: .whitespacesAndNewlines), password: password) { secret in
                    draft["UIS_OTP_SECRET"] = secret
                    for key in DesktopCredentials.campus { saved[key] = draft[key] }
                    checks[.campus] = nil
                    message = "已绑定动态口令并保存校园账号。"
                }
            }
        }
        .task(id: otpCandidate) {
            otpAvailableFor = nil
            guard let student = otpCandidate, let bridge = model.bridge else { return }
            do {
                try await Task.sleep(for: .milliseconds(400))
                let store = bridge.credentials
                let result = try await Task.detached {
                    try store.projectOTP(at: bridge.engineRoot, student: student, reveal: false)
                }.value
                guard !Task.isCancelled, student == otpCandidate else { return }
                if result["status"] == "available" { otpAvailableFor = student }
            } catch {
                // Missing or unreadable projects leave manual entry available.
            }
        }
    }

    private var api: some View {
        Group {
            if let bridge = model.bridge {
                card {
                    ModelLibraryEditor(bridge: bridge, catalog: model.agy,
                                       officialKey: draft[DesktopCredentials.api], settings: $ai, accent: accent, editing: $editingModel)
                    if !onboarding, savingAI || aiSaveError != nil {
                        Divider()
                        HStack(spacing: 10) {
                            if savingAI {
                                ProgressView().controlSize(.small)
                                Text("正在保存模型配置…").font(.callout).foregroundStyle(.secondary)
                            } else if let error = aiSaveError {
                                Text(error).font(.callout).foregroundStyle(.orange)
                                    .fixedSize(horizontal: false, vertical: true)
                                Spacer()
                                Button("重试") { saveAISettings(bridge) }
                            }
                        }
                    }
                }
                card {
                    ServiceList(bridge: bridge, catalog: model.agy,
                                officialKey: draft[DesktopCredentials.api], settings: $ai)
                    Divider()
                    DisclosureGroup("DeepSeek 密钥与连接") {
                        HStack {
                            Text("DeepSeek").font(.headline)
                            Spacer()
                            Link("获取 API Key ↗", destination: URL(string: "https://platform.deepseek.com/api_keys")!)
                        }
                        PrivateEntry(title: "DeepSeek API Key", text: field(DesktopCredentials.api))
                        probe(.api, "测试连接")
                        Text("使用官方接口读取模型列表，不生成内容，也不检查余额。").font(.callout).foregroundStyle(.secondary)
                        if !onboarding {
                            scopedActionBar(
                                busy: savingAPIKey,
                                status: apiKeyMessage,
                                failed: apiKeyFailed,
                                dirty: apiKeyChanged,
                                revertTitle: "取消",
                                saveTitle: "保存密钥",
                                revert: {
                                    draft[DesktopCredentials.api] = saved[DesktopCredentials.api]
                                    checks[.api] = nil
                                    apiKeyMessage = ""
                                    apiKeyFailed = false
                                },
                                save: { saveAPIKey(bridge) }
                            )
                        }
                    }
                }
            }
            Label("API 密钥按工作区存入本机钥匙串。请保存配置后再开始识别。", systemImage: "lock.shield")
                .font(.callout).foregroundStyle(.secondary)
        }
    }

    private var privacy: some View {
        Label(personal ? "校园账号共用，API 密钥按工作区保存在本机钥匙串。验证使用当前输入，保存后生效。" :
                "留空的账号组或密钥沿用项目文件。可先在工作区导入，再验证当前输入。", systemImage: "lock.shield")
            .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
    }

    private func isVerified(_ item: Page) -> Bool {
        if item == .resources { return model.installer.ready }
        if item == .courses { return !courses.isEmpty }
        return ["direct", "webvpn", "connected"].contains(checks[item] ?? "")
    }

    private func probe(_ item: Page, _ title: String) -> some View {
        HStack {
            let status = checks[item]
            let keys = item == .api ? [DesktopCredentials.api] : DesktopCredentials.campus
            let ready = saved[keys[0]] != nil && keys.allSatisfy { saved[$0] == draft[$0] }
            Text(status.map { feedback($0, item) } ?? (ready ? "已保存 · 未验证" : "尚未验证"))
                .foregroundStyle(status == nil ? Color.secondary : isVerified(item) ? .green : .orange)
                .font(.callout)
            Spacer()
            Button(title) { perform(.check(item)) }
                .disabled(item == .api ? draft[DesktopCredentials.api] == nil : draft["STUID"] == nil || draft["UISPSW"] == nil)
        }
    }

    private func feedback(_ code: String, _ item: Page) -> String {
        switch code {
        case "direct": "已登录 · 校园直连"
        case "webvpn": "已登录 · WebVPN"
        case "connected": "已连接 · 可读取模型列表"
        case "otp_required": "当前环境无法弹出动态码窗口，请更新应用或配置自动验证。"
        case "otp_unavailable": "学校未提供验证器选项，请先在 UIS 检查验证方式。"
        case "otp_invalid": "密钥格式有误，请填写 Base32 绑定密钥。"
        case "otp_cancelled": "已取消或超时，请重新登录。"
        case "otp_rejected": "动态码未通过，请检查系统时间并使用最新动态码。"
        case "captcha_required": "学校要求图形验证码，请先在浏览器完成一次 UIS 登录。"
        case "rejected": item == .campus ? "认证失败，请检查学号和密码" : "密钥无效，请检查 API Key"
        case "denied": "当前密钥无访问权限"
        case "limited": "请求过于频繁，请稍后重试"
        case "balance": "余额不足"
        case "missing": "请补全输入"
        default: "无法连接，请检查网络或稍后重试"
        }
    }

    private var nextTitle: String {
        switch page {
        case .campus: catalog[term] == nil ? "登录并获取课程" : "下一步"
        case .welcome: "开始设置"
        case .resources: "查看就绪情况"
        case .ready: model.installer.ready ? "完成设置" : model.installer.running ? "保存并后台准备" : "保存并稍后准备"
        default: "下一步"
        }
    }

    private func finishSetup(openRecognition: Bool) {
        model.account.defaults.set(true, forKey: "personalSetupComplete")
        model.showSetup = false
        if openRecognition { model.showWorkbench(.recognize) }
    }

    private func advance() {
        message = ""
        failed = true
        switch page {
        case .welcome: page = .campus
        case .campus:
            guard loginFilled else { message = "请填写学号和密码。"; return }
            if catalog[term] == nil { perform(.check(.courses)); return }
            page = .courses
        case .courses:
            guard (try? PersonalWorkspace.normalize(courses)) != nil else {
                message = "请检查课程 ID。"; return
            }
            page = .api
        case .api:
            do { _ = try ai.resolved(draft[DesktopCredentials.api]) } catch { message = error.localizedDescription; return }
            guard provider == .gemini || hasAPI else {
                message = "请填写 API Key 或选择 Antigravity。"; return
            }
            page = .resources
        case .resources: page = .ready
        case .ready:
            if !loginFilled { page = .campus; message = "请先填写校园账号。"; return }
            guard (try? PersonalWorkspace.normalize(courses)) != nil else {
                page = .courses; message = "请检查课程 ID。"; return
            }
            if provider == .deepSeek && !hasAPI {
                page = .api; message = "请填写 API Key 或选择 Antigravity。"; return
            }
            finishAfterSave = true
            perform(.save)
        case .workspace, .prompts, .health, .updates: break
        }
        failed = false
    }

    // Validate both drafts before changing either store. Keep the previous Keychain
    // record in memory only until the prompt file has been committed.
    static func saveWithPrompts<T>(
        credentials: DesktopCredentials.Values?,
        read: @escaping @Sendable () throws -> DesktopCredentials.Values,
        write: @escaping @Sendable (DesktopCredentials.Values) throws -> Void,
        savePrompts: () async throws -> T
    ) async throws -> T {
        guard let credentials else { return try await savePrompts() }
        let previous = try await Task.detached {
            let previous = try read()
            try write(credentials)
            return previous
        }.value
        do {
            return try await savePrompts()
        } catch {
            do {
                try await Task.detached { try write(previous) }.value
            } catch {
                throw BridgeError(message: "摘要风格保存失败，钥匙串未能恢复，请重新检查设置。")
            }
            throw error
        }
    }

    private enum Operation: Equatable { case load, loadPrompts, save, reset, importLegacy, reloadCampus, importOTP(String), check(Page), changeWorkspace }

    private func saveProfileNow() {
        savingProfile = true
        profile.save(to: model.account.defaults)
        savedProfile = profile
        profileMessage = "已自动保存。"
        savingProfile = false
    }

    private func saveLocalCourses(_ bridge: Bridge) {
        guard !savingCourses else { return }
        savingCourses = true
        coursesSaveError = nil
        defer { savingCourses = false }
        do {
            let ids = try PersonalWorkspace.normalize(courses)
            model.account.defaults.set(followCloud ? nil : ids, forKey: bridge.courseKey)
            model.inventory = nil
            model.selection = []
            savedFollowCloud = followCloud
            savedCourses = followCloud ? "" : ids
            courses = savedCourses
        } catch {
            coursesSaveError = error.localizedDescription
        }
    }

    private func saveAISettings(_ bridge: Bridge) {
        guard !savingAI else { return }
        let target = ai
        let toEncode = settingsToSave
        let store = bridge.credentials
        let apiKey = saved[DesktopCredentials.api]
        savingAI = true
        aiSaveError = nil
        Task { @MainActor in
            do {
                _ = try toEncode.resolved(apiKey)
                let encoded = try toEncode.encoded()
                _ = try await Task.detached {
                    try store.update { current in
                        var next = current
                        next[AISettings.storage] = encoded
                        return next
                    }
                }.value
                savingAI = false
                savedAI = target
                model.activeLibrary = toEncode.library
                legacyModels = toEncode.library == nil
                if ai != savedAI {
                    saveAISettings(bridge)
                }
            } catch {
                savingAI = false
                aiSaveError = Self.errorText(error, fallback: "模型配置保存失败，更改已保留。")
            }
        }
    }

    /// Determines whether committing a campus account change should clear personal local courses.
    /// Draft-only edits must never clear persisted courses before commit.
    static func shouldClearPersonalCourses(personal: Bool, previousStudent: String?, committedStudent: String?) -> Bool {
        guard personal, let previous = previousStudent, !previous.isEmpty else { return false }
        return previous != committedStudent
    }

    /// Merges a committed value back into the live draft only when the user has not
    /// modified the draft while the save request was in flight.
    @discardableResult
    static func mergeCommitted<T: Equatable>(submitted: T, committed: T, live: inout T) -> Bool {
        if live == submitted {
            live = committed
            return true
        }
        return false
    }

    private func saveAPIKey(_ bridge: Bridge) {
        guard !savingAPIKey else { return }
        let newValue = draft[DesktopCredentials.api]
        let subset: DesktopCredentials.Values = newValue.map { [DesktopCredentials.api: $0] } ?? [:]
        let store = bridge.credentials
        savingAPIKey = true
        apiKeyFailed = false
        apiKeyMessage = ""
        Task { @MainActor in
            defer { savingAPIKey = false }
            do {
                let valid = subset.isEmpty ? [:] : try await Task.detached { try store.validated(subset) }.value
                let finalValue = valid[DesktopCredentials.api]
                _ = try await Task.detached {
                    try store.update { current in
                        var next = current
                        next[DesktopCredentials.api] = finalValue
                        return next
                    }
                }.value
                saved[DesktopCredentials.api] = finalValue
                var liveValue = draft[DesktopCredentials.api]
                let applied = Self.mergeCommitted(submitted: newValue, committed: finalValue, live: &liveValue)
                draft[DesktopCredentials.api] = liveValue
                apiKeyMessage = applied ? "已保存。" : "已保存上一版；当前还有新修改未保存。"
            } catch {
                apiKeyFailed = true
                apiKeyMessage = Self.errorText(error, fallback: "密钥保存失败，请重试。")
            }
        }
    }

    private func saveCampus(_ bridge: Bridge) {
        guard !savingCampus else { return }
        let submitted = draft.filter { DesktopCredentials.campus.contains($0.key) }
        let previousStudent = saved["STUID"]
        let isPersonal = personal
        let store = bridge.credentials
        savingCampus = true
        campusFailed = false
        campusMessage = ""
        Task { @MainActor in
            defer { savingCampus = false }
            do {
                let valid = try await Task.detached { try store.validated(submitted) }.value
                let committed = valid.filter { DesktopCredentials.campus.contains($0.key) }
                _ = try await Task.detached {
                    try store.update { current in
                        var next = current
                        for key in DesktopCredentials.campus { next[key] = committed[key] }
                        return next
                    }
                }.value
                for key in DesktopCredentials.campus { saved[key] = committed[key] }
                var liveCampus = draft.filter { DesktopCredentials.campus.contains($0.key) }
                let applied = Self.mergeCommitted(submitted: submitted, committed: committed, live: &liveCampus)
                if applied {
                    for key in DesktopCredentials.campus { draft[key] = liveCampus[key] }
                }
                if Self.shouldClearPersonalCourses(personal: isPersonal, previousStudent: previousStudent, committedStudent: committed["STUID"]) {
                    courses = ""
                    followCloud = false
                    saveLocalCourses(bridge)
                }
                campusMessage = applied ? "已保存。" : "已保存上一版；当前还有新修改未保存。"
            } catch {
                campusFailed = true
                campusMessage = Self.errorText(error, fallback: "校园账号保存失败，请重试。")
            }
        }
    }

    private func requestCloudSave() {
        do {
            try cloud.prepare()
            if cloudChanged { confirmCloud = true }
        } catch {
            cloudFailed = true
            cloudMessage = error.localizedDescription
        }
    }

    private func saveCloud(_ bridge: Bridge) {
        guard !savingCloud else { return }
        let repo = repository, list = cloud.ids
        savingCloud = true
        cloudFailed = false
        cloudMessage = ""
        Task { @MainActor in
            defer { savingCloud = false }
            do {
                guard RepositoryPicker.current(bridge) == repo else {
                    throw BridgeError(message: "同步仓库已更改，请重新打开设置。")
                }
                try await Task.detached {
                    try CloudSubscription.update(list, repo: repo, path: bridge.executablePath)
                }.value
                model.account.defaults.set(list, forKey: "cloudCourses." + repo)
                let applied = cloud.accept(list, ifCurrentIs: list)
                if applied {
                    cloudMessage = list.isEmpty ? "已同步，云端自动识别已暂停。" : "已同步到云端。"
                } else {
                    cloudMessage = "已同步上一版；当前还有新修改未同步。"
                }
            } catch {
                cloudFailed = true
                cloudMessage = Self.errorText(error, fallback: "云端订阅同步失败，请重试。")
            }
        }
    }

    private func savePrompts(_ bridge: Bridge) {
        guard !savingPrompts, let currentPromptDraft = promptDraft, let currentPromptSnapshot = promptSnapshot else { return }
        savingPrompts = true
        promptsFailed = false
        promptsMessage = ""
        Task { @MainActor in
            defer { savingPrompts = false }
            do {
                let payload = try currentPromptDraft.encodedPayload(maxChars: currentPromptSnapshot.maxChars)
                let updated = try await bridge.run(["summary-prompts-save"], input: payload, as: SummaryPromptsSnapshot.self)
                promptSnapshot = updated
                let next = SummaryPromptsDraft(from: updated)
                savedPromptDraft = next
                let applied = Self.mergeCommitted(submitted: Optional(currentPromptDraft), committed: Optional(next), live: &promptDraft)
                promptsMessage = applied ? "已保存，下次启动或重生成摘要时生效。" : "已保存上一版；当前还有新修改未保存。"
            } catch {
                promptsFailed = true
                promptsMessage = Self.errorText(error, fallback: "摘要风格保存失败，请重试。")
            }
        }
    }

    private static func errorText(_ error: Error, fallback: String) -> String {
        switch error {
        case let e as BridgeError: return e.message
        case DesktopCredentials.Failure.invalid: return "请同时填写学号和密码，并检查 OTP 密钥格式。"
        case DesktopCredentials.Failure.keychain: return "无法访问钥匙串，请解锁后重试。"
        default: return fallback
        }
    }

    private func requestSave() {
        do {
            _ = try PersonalWorkspace.normalize(courses)
            if cloudChanged {
                try cloud.prepare()
                if cloudChanged { confirmCloud = true; return }
            }
            perform(.save)
        } catch {
            failed = true
            message = error.localizedDescription
        }
    }

    private func savePreferences(_ bridge: Bridge, ids: String) {
        if profile != savedProfile {
            profile.save(to: model.account.defaults)
            savedProfile = profile
        }
        if localChanged {
            model.account.defaults.set(followCloud ? nil : ids, forKey: bridge.courseKey)
            model.inventory = nil
            model.selection = []
            savedFollowCloud = followCloud
            savedCourses = followCloud ? "" : ids
            courses = savedCourses
        }
        if options.variant != savedOptions.variant {
            model.account.defaults.set(options.variant, forKey: AgyModel.key)
            savedOptions.variant = options.variant
        }
        if provider != savedProvider {
            model.account.defaults.set(provider.rawValue, forKey: "recognitionProvider")
            savedProvider = provider
        }
    }

    private func perform(_ action: Operation) {
        guard let bridge = model.bridge, !busy else { return }
        if case .loadPrompts = action {
            busy = true
            promptLoadError = nil
            Task { @MainActor in
                defer { busy = false }
                do {
                    let snap = try await bridge.run(["summary-prompts-get"], as: SummaryPromptsSnapshot.self)
                    promptSnapshot = snap
                    let next = SummaryPromptsDraft(from: snap)
                    promptDraft = next
                    savedPromptDraft = next
                } catch {
                    promptLoadError = error.localizedDescription
                }
            }
            return
        }
        let store = bridge.credentials
        let settings = settingsToSave
        let values = draft
        let requestedTerm = term
        let shouldSavePrompts = action == .save && promptsChanged
        let currentPromptDraft = promptDraft
        let currentPromptSnapshot = promptSnapshot
        if case .check(let item) = action { checks[item] = nil }
        busy = true
        failed = false
        message = action == .check(.courses) ? "正在登录并读取课表…" : ""
        Task { @MainActor in
            var cloudUpdated = false
            defer { busy = false; finishAfterSave = false }
            do {
                if case .changeWorkspace = action {
                    guard model.canSwitchWorkspace else {
                        throw BridgeError(message: "请等任务完成或暂停后再切换。")
                    }
                    if !personal { _ = try await Task.detached { try PersonalWorkspace.prepare(at: bridge.account.root) }.value }
                    switchWorkspace(!personal)
                    return
                }
                let promptsOnly = shouldSavePrompts && !credentialsChanged && !onboarding
                let ids = try action == .save ? PersonalWorkspace.normalize(courses) : ""
                if action == .save && cloudChanged {
                    let repo = repository, list = cloud.ids
                    guard RepositoryPicker.current(bridge) == repo else {
                        throw BridgeError(message: "同步仓库已更改，请重新打开设置。")
                    }
                    try await Task.detached {
                        try CloudSubscription.update(list, repo: repo, path: bridge.executablePath)
                    }.value
                    model.account.defaults.set(list, forKey: "cloudCourses." + repo)
                    cloud.accept(list)
                    cloudUpdated = true
                }
                if action == .save && !onboarding && !credentialsChanged && !promptsChanged {
                    savePreferences(bridge, ids: ids)
                    message = cloudUpdated && cloud.ids.isEmpty ? "已保存，云端自动识别已暂停。" : "已保存。"
                    return
                }
                let result = try await Task.detached {
                    switch action {
                    case .load: return try store.read()
                    case .reset: return try store.update { _ in [:] }
                    case .save:
                        if promptsOnly { return [:] }
                        _ = try settings.resolved(values[DesktopCredentials.api])
                        var valid = try store.validated(values)
                        valid[AISettings.storage] = try settings.encoded()
                        if !shouldSavePrompts { try store.update { _ in valid } }
                        return valid
                    case .importOTP(let student):
                        return try store.projectOTP(at: bridge.engineRoot, student: student, reveal: true)
                    case .reloadCampus, .importLegacy: return try store.validated([:], importing: true)
                    case .check(let item):
                        let subset = values.filter { ($0.key == DesktopCredentials.api) == (item == .api) }
                        return try store.validated(subset, importing: item == .courses && !bridge.personal && subset["STUID"] == nil, check: item == .api ? "api" : item == .courses ? "courses" : "campus", term: requestedTerm)
                    case .loadPrompts, .changeWorkspace: return [:]
                    }
                }.value
                if shouldSavePrompts, let currentPromptDraft, let currentPromptSnapshot {
                    let payload = try currentPromptDraft.encodedPayload(maxChars: currentPromptSnapshot.maxChars)
                    let updated = try await Self.saveWithPrompts(
                        credentials: promptsOnly ? nil : result,
                        read: { try store.read() }, write: { try store.write($0) }
                    ) {
                        try await bridge.run(["summary-prompts-save"], input: payload, as: SummaryPromptsSnapshot.self)
                    }
                    promptSnapshot = updated
                    let next = SummaryPromptsDraft(from: updated)
                    promptDraft = next
                    savedPromptDraft = next
                    if promptsOnly {
                        savePreferences(bridge, ids: ids)
                        failed = false
                        message = "已保存，下次启动或重生成摘要时生效。"
                        return
                    }
                }
                if case .load = action, !onboarding {
                    do {
                        let snap = try await bridge.run(["summary-prompts-get"], as: SummaryPromptsSnapshot.self)
                        promptSnapshot = snap
                        let next = SummaryPromptsDraft(from: snap)
                        promptDraft = next
                        savedPromptDraft = next
                        promptLoadError = nil
                    } catch {
                        promptLoadError = error.localizedDescription
                    }
                }
                if case .check = action, let status = result["status"],
                   ["otp_required", "otp_invalid", "otp_rejected", "otp_cancelled"].contains(status) {
                    page = .campus
                    showOTP = draft["UIS_OTP_SECRET"] != nil
                }
                switch action {
                case .check(.courses):
                    let code = result["status"] ?? "unavailable"
                    checks[.campus] = code
                    guard isVerified(.campus), let data = result["courses"] else {
                        failed = true; message = feedback(code, .campus); return
                    }
                    let rows = try JSONDecoder().decode([CampusCourse].self, from: Data(data.utf8))
                    catalog[requestedTerm] = rows
                    message = "已获取 \(rows.count) 门课程"
                    page = .courses
                case .check(let item): checks[item] = result["status"] ?? "unavailable"
                case .importOTP(let student):
                    guard student == otpCandidate, let seed = result["UIS_OTP_SECRET"] else {
                        otpAvailableFor = nil
                        failed = true
                        message = "项目配置已变化，请重新检查学号或手动填写。"
                        return
                    }
                    field("UIS_OTP_SECRET").wrappedValue = seed
                    showOTP = true
                    message = "已填入密钥，保存后生效。"
                case .reloadCampus:
                    guard result["STUID"] != nil, result["UISPSW"] != nil else {
                        failed = true
                        message = "项目没有完整的校园账号，表单未更改。"
                        return
                    }
                    for key in DesktopCredentials.campus { draft[key] = result[key] }
                    checks[.campus] = nil
                    showOTP = draft["UIS_OTP_SECRET"] != nil
                    message = "已从项目填入校园账号，请验证后保存。"
                case .importLegacy:
                    if DesktopCredentials.campus.allSatisfy({ draft[$0] == nil }) {
                        for key in DesktopCredentials.campus { draft[key] = result[key] }
                    }
                    if draft[DesktopCredentials.api] == nil { draft[DesktopCredentials.api] = result[DesktopCredentials.api] }
                    checks = [:]
                    message = values == draft ? "没有可补充的凭据。" : "已填入，请检查后保存。"
                default:
                    if case .save = action {
                        model.activeLibrary = settings.library
                        savePreferences(bridge, ids: ids)
                    }
                    if action == .load {
                        repository = RepositoryPicker.current(bridge)
                        cloud.accept(model.account.defaults.string(forKey: "cloudCourses." + repository) ?? "")
                        savedProfile = DisplayProfile(defaults: model.account.defaults)
                        profile = savedProfile
                    }
                    if action == .reset { catalog = [:] }
                    savedOptions = RecognitionOptions()
                    options = savedOptions
                    savedProvider = model.account.defaults.string(forKey: "recognitionProvider").flatMap(SummaryProvider.init(rawValue:)) ?? .deepSeek
                    provider = savedProvider
                    savedAI = try AISettings.read(result)
                    model.activeLibrary = savedAI.library
                    legacyModels = savedAI.library == nil
                    savedAI.library = ModelLibrary.initial(savedAI, provider: provider, options: options)
                    ai = savedAI
                    saved = result.filter { $0.key != AISettings.storage }
                    draft = saved
                    loaded = true
                    savedFollowCloud = !personal && model.account.defaults.string(forKey: bridge.courseKey) == nil
                    followCloud = savedFollowCloud
                    savedCourses = model.account.defaults.string(forKey: bridge.courseKey) ?? ""
                    courses = savedCourses
                    if case .save = action {
                        message = "已保存，下次启动任务时生效。"
                        if finishAfterSave { finishSetup(openRecognition: true) }
                    }
                    else { checks = [:] }
                }
            } catch {
                failed = true
                if case .importOTP = action {
                    otpAvailableFor = nil
                    message = "无法读取项目密钥，请检查项目配置或手动填写。"
                    return
                }
                switch error {
                case let e as BridgeError: message = e.message
                case DesktopCredentials.Failure.invalid: message = "请同时填写学号和密码，并检查 OTP 密钥格式。"
                case DesktopCredentials.Failure.keychain: message = "无法访问钥匙串，请解锁后重试。"
                default: message = "操作失败，请检查运行环境或网络。"
                }
                if cloudUpdated { message = "云端订阅已更新。本地设置未全部保存。" + message }
            }
        }
    }
}

private struct FeaturesCard: View {
    let session: ReaderScrollSession?
    let bridge: Bridge?
    @AppStorage(NativeReaderScroll.preferenceKey) private var nativeScroll = NativeReaderScroll.defaultEnabled
    @State private var lowMemory = LocalAccount.current.defaults.bool(forKey: "qwenLowMemory")
    @State private var switching = false
    @State private var message: String?

    private var supportsEightLanes: Bool {
        guard let bridge, let helper = try? bridge.helper("local_history/providers.py") else { return false }
        return FileManager.default.fileExists(atPath: helper.path)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label("功能", systemImage: "switch.2").font(.headline)
                Spacer()
                if switching { ProgressView().controlSize(.small) }
            }
            if session != nil {
                Divider()
                HStack(alignment: .center, spacing: 16) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("原生滚动")
                            .fontWeight(.medium)
                        Text("默认开启，由 macOS 负责滚动。阅读长文时可能占用更多内存，关闭后使用 WebKit。切换时会重新加载笔记并恢复阅读位置。")
                            .font(.callout).foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 12)
                    Toggle("原生滚动", isOn: Binding(get: { nativeScroll }, set: changeMode))
                        .labelsHidden()
                        .toggleStyle(.switch)
                        .accessibilityLabel("原生滚动")
                        .disabled(switching)
                }
            }
            if bridge != nil {
                Divider()
                if supportsEightLanes {
                    HStack(alignment: .center, spacing: 16) {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("本机语音识别 · 双路省内存")
                                .fontWeight(.medium)
                            Text("开启后 Qwen BF16 最多并行解码两个片段以节省内存；关闭时默认最多并行八个片段。暂停的任务继续沿用原模式。")
                                .font(.callout).foregroundStyle(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        Spacer(minLength: 12)
                        Toggle("本机语音识别 · 双路省内存", isOn: Binding(get: { lowMemory }, set: { value in
                            lowMemory = value
                            LocalAccount.current.defaults.set(value, forKey: "qwenLowMemory")
                        }))
                            .labelsHidden()
                            .toggleStyle(.switch)
                            .accessibilityLabel("本机语音识别 · 双路省内存")
                    }
                } else {
                    Text("当前项目使用 Qwen 双路。更新项目后端后可选择八路。")
                        .font(.callout).foregroundStyle(.secondary)
                }
            }
            if let message {
                Text(message)
                    .font(.callout).foregroundStyle(.orange)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .onAppear {
            lowMemory = LocalAccount.current.defaults.bool(forKey: "qwenLowMemory")
        }
    }

    private func changeMode(_ native: Bool) {
        guard let session, !switching, native != nativeScroll else { return }
        switching = true
        message = nil
        Task { @MainActor in
            defer { switching = false }
            if await session.prepareSwitch() {
                nativeScroll = native
            } else {
                message = "请等笔记加载完成，保存批注并关闭弹窗或批注汇总后再切换。"
            }
        }
    }
}
