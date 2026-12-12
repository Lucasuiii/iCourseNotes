import SwiftUI

struct AccountSettings: View {
    let bridge: Bridge?
    @State private var draft: DesktopCredentials.Values = [:]
    @State private var saved: DesktopCredentials.Values = [:]
    @State private var message = ""
    @State private var failed = false
    @State private var busy = false
    @State private var loaded = false
    @State private var confirmReset = false

    private func field(_ key: String) -> Binding<String> {
        Binding(get: { draft[key] ?? "" }, set: { value in
            if key == "STUID", value != draft[key] {
                draft["UISPSW"] = nil
                draft["UIS_OTP_SECRET"] = nil
            }
            draft[key] = value.isEmpty ? nil : value
            message = ""
        })
    }

    var body: some View {
        Form {
            if let bridge {
                Section("校园账号") {
                    TextField("复旦学号", text: field("STUID"))
                    SecureField("UIS 密码", text: field("UISPSW"))
                    DisclosureGroup("双重验证（可选）") {
                        SecureField("OTP 密钥", text: field("UIS_OTP_SECRET"), prompt: Text("非六位动态验证码"))
                    }
                }
                Section("AI 服务") {
                    SecureField("DeepSeek API Key", text: field(DesktopCredentials.api))
                    Text("在识别页选择 DeepSeek 时使用。使用本机 Antigravity 时可留空。")
                        .font(.callout).foregroundStyle(.secondary)
                }
                Section("当前项目") {
                    Text(bridge.projectRoot.path).font(.callout).textSelection(.enabled)
                    Text("凭据保存在本机钥匙串。未填写的账号或 API Key 仍沿用项目配置。导入只补全空缺的整组凭据，保存后生效。")
                        .foregroundStyle(.secondary).font(.callout)
                    HStack {
                        Button("从当前项目导入") { perform(.importLegacy) }
                        Spacer()
                        Button("恢复项目配置…", role: .destructive) { confirmReset = true }
                            .disabled(saved.isEmpty)
                    }
                }
            } else {
                Section("尚未关联项目") {
                    Text("请先在主窗口选择已有的 iCourseNotes 项目目录，再设置校园账号和模型密钥。")
                }
            }
        }
        .formStyle(.grouped)
        .disabled(busy || !loaded)
        .safeAreaInset(edge: .bottom) {
            if bridge != nil {
                HStack {
                    if busy { ProgressView().controlSize(.small) }
                    Text(message).font(.callout).foregroundStyle(failed ? Color.red : Color.secondary)
                    Spacer()
                    if !loaded {
                        Button("重新读取") { perform(.load) }.disabled(busy)
                    } else {
                        Button("撤销更改") { draft = saved; message = "" }
                            .disabled(busy || draft == saved)
                        Button("保存") { perform(.save) }.keyboardShortcut(.defaultAction)
                            .disabled(busy || draft == saved)
                    }
                }.padding()
            }
        }
        .frame(width: 540, height: bridge == nil ? 180 : 530)
        .onAppear { perform(.load) }
        .onDisappear { draft = [:]; saved = [:]; loaded = false }
        .confirmationDialog("删除当前项目在钥匙串中的凭据？", isPresented: $confirmReset, titleVisibility: .visible) {
            Button("删除并恢复项目配置", role: .destructive) { perform(.reset) }
        } message: { Text("原项目文件保持不变，后续任务将使用原配置。") }
    }

    private enum Operation { case load, save, reset, importLegacy }

    private func perform(_ action: Operation) {
        guard let bridge, !busy else { return }
        let store = DesktopCredentials(root: bridge.projectRoot)
        let values = draft
        busy = true
        failed = false
        message = ""
        Task { @MainActor in
            defer { busy = false }
            do {
                let result = try await Task.detached {
                    switch action {
                    case .load: return try store.read()
                    case .reset: try store.write([:]); return [:]
                    case .save:
                        let valid = try store.validated(values)
                        try store.write(valid)
                        return valid
                    case .importLegacy: return try store.validated([:], importing: true)
                    }
                }.value
                if action == .importLegacy {
                    if DesktopCredentials.campus.allSatisfy({ draft[$0] == nil }) {
                        for key in DesktopCredentials.campus { draft[key] = result[key] }
                    }
                    if draft[DesktopCredentials.api] == nil { draft[DesktopCredentials.api] = result[DesktopCredentials.api] }
                    message = values == draft ? "没有可补充的凭据。" : "已填入，请检查后保存。"
                } else {
                    saved = result
                    draft = result
                    loaded = true
                    switch action {
                    case .save: message = "已保存。下次扫描或启动任务时生效，尚未联网验证。"
                    case .reset: message = "已恢复项目配置。"
                    default: message = result.isEmpty ? "正在沿用项目配置。" : "已从钥匙串读取，尚未联网验证。"
                    }
                }
            } catch {
                failed = true
                switch error {
                case DesktopCredentials.Failure.invalid: message = "请同时填写学号和密码，并检查 OTP 密钥格式。"
                case DesktopCredentials.Failure.keychain: message = "无法访问钥匙串，请解锁后重试。"
                default: message = "操作失败，请检查项目环境和私密配置文件权限。"
                }
            }
        }
    }
}
