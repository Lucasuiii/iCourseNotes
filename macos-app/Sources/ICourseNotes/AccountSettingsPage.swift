enum AccountSettingsPage: String, CaseIterable {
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

    static let onboardingOrder: [AccountSettingsPage] = [.welcome, .campus, .courses, .api, .resources, .ready]

    var onboardingStep: Int? { Self.onboardingOrder.firstIndex(of: self) }

    var previousSetupPage: Self? {
        guard let step = onboardingStep, step > 0 else { return nil }
        return Self.onboardingOrder[step - 1]
    }

    var workbenchTab: WorkbenchTab? {
        WorkbenchTab.allCases.first { $0.settingsPage == self }
    }

    static func isVerifiedStatus(_ code: String?) -> Bool {
        ["direct", "webvpn", "connected"].contains(code ?? "")
    }

    func feedback(_ code: String) -> String {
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
        case "rejected": self == .campus ? "认证失败，请检查学号和密码" : "密钥无效，请检查 API Key"
        case "denied": "当前密钥无访问权限"
        case "limited": "请求过于频繁，请稍后重试"
        case "balance": "余额不足"
        case "missing": "请补全输入"
        default: "无法连接，请检查网络或稍后重试"
        }
    }
}
