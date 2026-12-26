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
    private typealias Page = AccountSettingsPage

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
        guard !onboarding, let destination = tab.settingsPage else { return }
        selectPage(destination)
    }

    private func selectPage(_ destination: Page) {
        page = destination
        message = ""
    }

    var body: some View {
        HStack(spacing: 0) {
            if onboarding {
                AccountSetupSidebar(
                    page: page,
                    accent: accent,
                    personal: personal,
                    installer: model.installer,
                    isVerified: isVerified,
                    selectPage: selectPage,
                    openResources: { page = .resources }
                )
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
                            AccountSettingsCard {
                                HStack {
                                    Text(message.isEmpty ? "未能读取当前设置。" : message)
                                        .font(.callout).foregroundStyle(failed ? Color.red : Color.secondary)
                                    Spacer()
                                    Button("重新读取") { perform(.load) }.disabled(busy)
                                }
                            }
                        }
                        if page == .updates {
                            AccountSettingsCard {
                                Label("软件更新", systemImage: "arrow.triangle.2.circlepath").font(.headline)
                                UpdatePanel(updates: updates, model: model, hasChanges: anyUnsaved)
                            }
                            if readerSession != nil || model.bridge != nil {
                                AccountSettingsCard { AccountFeaturesCard(session: readerSession, bridge: model.bridge) }
                            }
                        } else if let bridge = model.bridge {
                            switch page {
                            case .welcome: AccountSetupWelcome(accent: accent)
                            case .ready: readiness
                            case .workspace:
                                AccountWorkspaceSettings(
                                    model: model,
                                    bridge: bridge,
                                    onboarding: onboarding,
                                    accent: accent,
                                    hasChanges: anyUnsaved,
                                    canResetCredentials: !(saved.isEmpty && savedAI == AISettings()),
                                    profile: $profile,
                                    savingProfile: savingProfile,
                                    profileMessage: profileMessage,
                                    switchWorkspace: switchWorkspace,
                                    requestSwitch: { confirmSwitch = true },
                                    importLegacy: { perform(.importLegacy) },
                                    requestReset: { confirmReset = true },
                                    setMessage: { message = $0 }
                                )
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
                                    SettingsActionBar(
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
                                AccountSettingsCard {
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
                                            SettingsActionBar(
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
                                AccountSettingsCard { ModelSetup(installer: model.installer, bridge: bridge) }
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
                        Text(message.isEmpty && anyUnsaved ? "有未保存的更改" : message)
                            .font(.callout).foregroundStyle(failed ? Color.red : Color.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer()
                        Button("稍后设置") { finishSetup(openRecognition: false) }
                            .help("关闭引导，未保存的输入将被清除")
                        if let previous = page.previousSetupPage { Button("上一步") { selectPage(previous) } }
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
            guard let target = page.workbenchTab else { return }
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

    private var readiness: some View {
        let count = (try? PersonalWorkspace.normalize(courses).split(separator: ",").count) ?? 0
        let summary = ai.library?.choice(.summary)
        let agy = summary?.isAgy ?? (provider == .gemini)
        let apiDetail: String
        if agy {
            apiDetail = "Antigravity · 需本机登录"
        } else if (summary?.service ?? ai.primary) != AISettings.official {
            apiDetail = (summary?.name ?? ai.title(ai.primary)) + " · 已配置"
        } else {
            apiDetail = checks[.api].map(Page.api.feedback) ?? (hasAPI ? "已填写 · 未验证" : "待填写")
        }
        return AccountSetupReadiness(
            page: page,
            accent: accent,
            campusDetail: checks[.campus].map(Page.campus.feedback) ?? (loginFilled ? "已填写 · 未验证" : "待填写"),
            campusVerified: isVerified(.campus),
            courseCount: count,
            apiDetail: apiDetail,
            apiVerified: !agy && ai.primary == AISettings.official && isVerified(.api),
            installer: model.installer,
            selectPage: selectPage,
            personal: personal
        )
    }

    private var campus: some View {
        VStack(alignment: .leading, spacing: 18) {
            AccountSettingsCard {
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
                    SettingsActionBar(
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
            AccountPrivacyNotice(personal: personal)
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
                AccountSettingsCard {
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
                AccountSettingsCard {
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
                            SettingsActionBar(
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

    private func isVerified(_ item: Page) -> Bool {
        if item == .resources { return model.installer.ready }
        if item == .courses { return !courses.isEmpty }
        return Page.isVerifiedStatus(checks[item])
    }

    private func probe(_ item: Page, _ title: String) -> some View {
        HStack {
            let status = checks[item]
            let keys = item == .api ? [DesktopCredentials.api] : DesktopCredentials.campus
            let ready = saved[keys[0]] != nil && keys.allSatisfy { saved[$0] == draft[$0] }
            Text(status.map(item.feedback) ?? (ready ? "已保存 · 未验证" : "尚未验证"))
                .foregroundStyle(status == nil ? Color.secondary : isVerified(item) ? .green : .orange)
                .font(.callout)
            Spacer()
            Button(title) { perform(.check(item)) }
                .disabled(item == .api ? draft[DesktopCredentials.api] == nil : draft["STUID"] == nil || draft["UISPSW"] == nil)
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
                    if !personal { _ = try await Task.detached { try PersonalWorkspace.prepare(at: bridge.account.root, allowRetry: true) }.value }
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
                        failed = true; message = Page.campus.feedback(code); return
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
                        model.setActiveLibrary(settings.library)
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
                    model.setActiveLibrary(savedAI.library)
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
                case let failure as DesktopCredentials.Failure: message = failure.message
                default: message = "操作失败，请检查运行环境或网络。"
                }
                if cloudUpdated { message = "云端订阅已更新。本地设置未全部保存。" + message }
            }
        }
    }
}
