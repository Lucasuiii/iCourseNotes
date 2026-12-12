import SwiftUI

struct AccountSettings: View {
    let model: AppModel
    let switchWorkspace: (Bool) -> Void
    private enum Page: String, CaseIterable {
        case workspace = "工作区", campus = "校园账号", api = "AI 服务"
        var icon: String {
            switch self {
            case .workspace: "folder.fill"
            case .campus: "graduationcap.fill"
            case .api: "sparkles"
            }
        }
        var hint: String {
            switch self {
            case .workspace: "选择笔记的保存位置和同步方式。"
            case .campus: "使用复旦统一身份认证访问 iCourse 回放。"
            case .api: "选择课次时可切换笔记生成服务。"
            }
        }
    }

    @State private var page = Page.workspace
    @State private var draft: DesktopCredentials.Values = [:]
    @State private var saved: DesktopCredentials.Values = [:]
    @State private var courses = ""
    @State private var savedCourses = ""
    @State private var checks: [Page: String] = [:]
    @State private var message = ""
    @State private var failed = false
    @State private var busy = false
    @State private var loaded = false
    @State private var confirmReset = false
    @State private var confirmSwitch = false
    private var changed: Bool { draft != saved || courses != savedCourses }
    private var accent: Color { AppTheme.accent(for: model.accent) }
    private var personal: Bool { model.personal }

    private func field(_ key: String) -> Binding<String> {
        Binding(get: { draft[key] ?? "" }, set: { value in
            if key == "STUID", value != draft[key] {
                draft["UISPSW"] = nil
                draft["UIS_OTP_SECRET"] = nil
            }
            draft[key] = value.isEmpty ? nil : value
            checks[key == DesktopCredentials.api ? .api : .campus] = nil
            message = ""
        })
    }

    var body: some View {
        HStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 9) {
                    Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 38, height: 38)
                    Text("iCourseNotes").font(.system(size: 15, weight: .semibold, design: .serif))
                }.padding(.bottom, 22)
                ForEach(Page.allCases, id: \.self) { item in
                    Button { page = item } label: {
                        HStack(spacing: 10) {
                            Image(systemName: item.icon).frame(width: 20)
                            Text(item.rawValue).fontWeight(.medium)
                            Spacer()
                            if isVerified(item) { Image(systemName: "checkmark.circle.fill") }
                        }
                        .padding(.horizontal, 12).frame(height: 37)
                        .background(page == item ? accent : .clear, in: RoundedRectangle(cornerRadius: 9))
                        .foregroundStyle(page == item ? Color.white : .primary)
                        .contentShape(Rectangle())
                    }.buttonStyle(.plain)
                }
                Spacer()
                Label(personal ? "个人工作区" : "项目工作区", systemImage: personal ? "internaldrive" : "arrow.triangle.2.circlepath")
                    .font(.callout).foregroundStyle(.secondary).padding(.leading, 10)
            }.padding(.horizontal, 14).padding(.vertical, 24).frame(width: 185).background(.thinMaterial)
            Divider()
            VStack(spacing: 0) {
                ScrollView {
                    VStack(alignment: .leading, spacing: 18) {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(page.rawValue).font(.system(size: 24, weight: .semibold, design: .serif))
                            Text(page.hint).foregroundStyle(.secondary)
                        }
                        if let bridge = model.bridge {
                            switch page {
                            case .workspace: workspace(bridge)
                            case .campus: campus
                            case .api: api
                            }
                        } else {
                            Text("请先在主窗口关联已安装的 iCourseNotes 运行环境。")
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading).padding(26)
                }.disabled(busy || !loaded)
                Divider()
                HStack {
                    if busy { ProgressView().controlSize(.small) }
                    Text(message.isEmpty && changed ? "有未保存的更改" : message)
                        .font(.callout).foregroundStyle(failed ? Color.red : Color.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer()
                    if loaded {
                        Button("还原") { draft = saved; courses = savedCourses; checks = [:]; message = "" }
                            .disabled(!changed)
                        Button("保存") { perform(.save) }.buttonStyle(.borderedProminent)
                            .keyboardShortcut(.defaultAction).disabled(!changed)
                    } else if model.bridge != nil {
                        Button("重新读取") { perform(.load) }
                    }
                }.disabled(busy).padding(.horizontal, 22).frame(minHeight: 62)
            }.background(AppTheme.paperBackground)
        }
        .frame(width: 736, height: 530)
        .onAppear { perform(.load) }
        .onDisappear { draft = [:]; saved = [:]; checks = [:]; loaded = false }
        .confirmationDialog("删除当前工作区的登录凭据和 API Key？", isPresented: $confirmReset, titleVisibility: .visible) {
            Button("删除凭据", role: .destructive) { perform(.reset) }
        } message: { Text("笔记库密钥和原项目文件均保留。") }
        .confirmationDialog("切换工作区？", isPresented: $confirmSwitch, titleVisibility: .visible) {
            Button("切换工作区") { perform(.changeWorkspace) }
        } message: { Text("两个工作区的账号、密钥和笔记独立保存。切换不会复制或删除已有数据。") }
    }

    private func card<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 14, content: content)
            .frame(maxWidth: .infinity, alignment: .leading).padding(16)
            .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 13))
            .overlay(RoundedRectangle(cornerRadius: 13).stroke(.primary.opacity(0.08)))
    }

    private func workspace(_ bridge: Bridge) -> some View {
        Group {
            card {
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
            }
            if personal {
                card {
                    Text("订阅课程").font(.headline)
                    TextField("输入 iCourse 课程 ID，用逗号分隔", text: $courses)
                        .onChange(of: courses) { _, _ in message = "" }
                    Text("填写课程详情页的数字 ID。保存后在识别页检查新回放。").font(.callout).foregroundStyle(.secondary)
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
                    Button("清除凭据…", role: .destructive) { confirmReset = true }.disabled(saved.isEmpty || changed)
                }
            }
        }
    }

    private var campus: some View {
        Group {
            card {
                LabeledContent("复旦学号") { TextField("学号", text: field("STUID")).frame(width: 295) }
                Divider()
                LabeledContent("UIS 密码") { SecureField("统一身份认证密码", text: field("UISPSW")).frame(width: 295) }
                Divider()
                DisclosureGroup("双重验证（可选）") {
                    SecureField("OTP 密钥，非六位动态验证码", text: field("UIS_OTP_SECRET")).padding(.top, 6)
                }
                probe(.campus, "验证登录")
            }
            privacy
        }
    }

    private var api: some View {
        Group {
            card {
                HStack {
                    Text("DeepSeek").font(.headline)
                    Spacer()
                    Link("获取 API Key ↗", destination: URL(string: "https://platform.deepseek.com/api_keys")!)
                }
                SecureField("DeepSeek API Key", text: field(DesktopCredentials.api))
                probe(.api, "测试连接")
                Text("使用官方接口读取模型列表，不生成内容，也不检查余额。").font(.callout).foregroundStyle(.secondary)
            }
            card {
                Label("Gemini · Antigravity", systemImage: "sparkles").font(.headline)
                Text("已安装并登录 agy 时，可在识别页直接选择，无需填写 API Key。").foregroundStyle(.secondary)
            }
            privacy
        }
    }

    private var privacy: some View {
        Label(personal ? "凭据按工作区保存在本机钥匙串。验证使用当前输入，保存后生效。" :
                "留空的账号组或密钥沿用项目文件。可先在工作区导入，再验证当前输入。", systemImage: "lock.shield")
            .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
    }

    private func isVerified(_ item: Page) -> Bool {
        ["direct", "webvpn", "connected"].contains(checks[item] ?? "")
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
        case "otp": "请检查双重验证密钥"
        case "rejected": item == .campus ? "认证失败，请检查学号和密码" : "密钥无效，请检查 API Key"
        case "denied": "当前密钥无访问权限"
        case "limited": "请求过于频繁，请稍后重试"
        case "balance": "余额不足"
        case "missing": "请补全输入"
        default: "无法连接，请检查网络或稍后重试"
        }
    }

    private enum Operation: Equatable { case load, save, reset, importLegacy, check(Page), changeWorkspace }

    private func perform(_ action: Operation) {
        guard let bridge = model.bridge, !busy else { return }
        let store = DesktopCredentials(root: bridge.projectRoot, engine: bridge.engineRoot)
        let values = draft
        if case .check(let item) = action { checks[item] = nil }
        busy = true
        failed = false
        message = ""
        Task { @MainActor in
            defer { busy = false }
            do {
                if case .changeWorkspace = action {
                    guard !model.scanning, !model.starting, !model.syncing, !model.publicationBusy,
                          !model.startingPush, model.busyAction == nil, model.exporting == nil,
                          !(model.status?.queues ?? []).contains(where: { $0.coordinatorAlive }) else {
                        throw BridgeError(message: "请等任务完成或暂停后再切换。")
                    }
                    if !personal { _ = try await Task.detached { try PersonalWorkspace.prepare() }.value }
                    switchWorkspace(!personal)
                    return
                }
                let ids = try personal && action == .save ? PersonalWorkspace.normalize(courses) : ""
                let result = try await Task.detached {
                    switch action {
                    case .load: return try store.read()
                    case .reset: try store.write([:]); return [:]
                    case .save:
                        let valid = try store.validated(values)
                        try store.write(valid)
                        return valid
                    case .importLegacy: return try store.validated([:], importing: true)
                    case .check(let item):
                        let subset = values.filter { ($0.key == DesktopCredentials.api) == (item == .api) }
                        return try store.validated(subset, check: item == .api ? "api" : "campus")
                    case .changeWorkspace: return [:]
                    }
                }.value
                switch action {
                case .check(let item): checks[item] = result["status"] ?? "unavailable"
                case .importLegacy:
                    if DesktopCredentials.campus.allSatisfy({ draft[$0] == nil }) {
                        for key in DesktopCredentials.campus { draft[key] = result[key] }
                    }
                    if draft[DesktopCredentials.api] == nil { draft[DesktopCredentials.api] = result[DesktopCredentials.api] }
                    checks = [:]
                    message = values == draft ? "没有可补充的凭据。" : "已填入，请检查后保存。"
                default:
                    if case .save = action, personal {
                        UserDefaults.standard.set(ids, forKey: PersonalWorkspace.courses)
                        model.inventory = nil
                        model.selection = []
                    }
                    saved = result
                    draft = result
                    loaded = true
                    savedCourses = personal ? UserDefaults.standard.string(forKey: PersonalWorkspace.courses) ?? "" : ""
                    courses = savedCourses
                    if case .save = action { message = "已保存，下次启动任务时生效。" }
                    else { checks = [:] }
                }
            } catch {
                failed = true
                switch error {
                case let e as BridgeError: message = e.message
                case DesktopCredentials.Failure.invalid: message = "请同时填写学号和密码，并检查 OTP 密钥格式。"
                case DesktopCredentials.Failure.keychain: message = "无法访问钥匙串，请解锁后重试。"
                default: message = "操作失败，请检查运行环境或网络。"
                }
            }
        }
    }
}
