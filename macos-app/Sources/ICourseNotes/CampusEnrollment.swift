import SwiftUI

private struct CampusStep: Decodable {
    let stage: String
    var phone: String?
    var image: Data?
    var piece: Data?
    var wait: Int?
    var message: String?
    var secret: String?
}

/// Keep one isolated account-center session alive until the sheet closes.
private actor CampusSession {
    private let process = Process()
    private let input = Pipe()
    private let output = Pipe()

    func request(_ action: String, value: String, student: String, password: String) throws -> CampusStep {
        if action == "login" {
            guard let root = Bridge.bundledEngine else { throw DesktopCredentials.Failure.unavailable }
            let engine = Bridge(projectRoot: root)
            process.executableURL = engine.python
            process.arguments = ["-I", "-B", try engine.helper("mac_otp_enrollment.py").path]
            process.currentDirectoryURL = root
            process.environment = ["PATH": engine.executablePath, "HOME": URL.homeDirectory.path]
            process.standardInput = input
            process.standardOutput = output
            process.standardError = FileHandle.nullDevice
            try process.run()
        }
        guard process.isRunning else { throw DesktopCredentials.Failure.unavailable }
        let parameter: Any = action == "login" ? ["student": student, "password": password] as Any : value
        var data = try JSONSerialization.data(withJSONObject: ["action": action, "value": parameter])
        data.append(10)
        try input.fileHandleForWriting.write(contentsOf: data)
        let timeout = DispatchWorkItem { [process] in if process.isRunning { process.terminate() } }
        DispatchQueue.global().asyncAfter(deadline: .now() + 100, execute: timeout)
        defer { timeout.cancel() }
        var response = Data()
        while response.count < 4_000_000 {
            let part = output.fileHandleForReading.availableData
            if part.isEmpty { break }
            response.append(part)
            if response.last == 10 { return try JSONDecoder().decode(CampusStep.self, from: response) }
        }
        throw DesktopCredentials.Failure.unavailable
    }

    func close() {
        try? input.fileHandleForWriting.close()
        if process.isRunning { process.terminate() }
    }
}

struct CampusEnrollment: View {
    let bridge: Bridge
    let student: String
    let password: String
    let saved: (String) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var session = CampusSession()
    @State private var step = CampusStep(stage: "start")
    @State private var phone = ""
    @State private var code = ""
    @State private var offset = 0.0
    @State private var retry = Date.distantPast
    @State private var busy = false
    @State private var error = ""
    @State private var confirm = false

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Label("绑定校园动态口令", systemImage: "lock.shield").font(.title2.bold())
            Text("复旦统一身份认证 · \(student)").foregroundStyle(.secondary)
            Divider()
            switch step.stage {
            case "start", "restart":
                Text("登录后，通过手机短信验证身份并绑定动态口令。已有验证器？建议优先导入原密钥。")
                Button("登录账号中心") { send("login") }
            case "captcha":
                if let data = step.image, let image = NSImage(data: data) { Image(nsImage: image) }
                TextField("图片验证码", text: $code)
                Button("继续") { send("captcha", code) }.disabled(code.isEmpty)
            case "mobile":
                Text("接收短信的手机尾号为 \(phone)。")
                Button("获取短信验证码") { send("send") }
            case "puzzle":
                puzzle
            case "sms":
                Text("短信已发送至尾号 \(phone) 的手机。")
                SecureField("短信验证码", text: $code)
                HStack {
                    TimelineView(.periodic(from: .now, by: 1)) { clock in
                        let remaining = max(0, Int(ceil(retry.timeIntervalSince(clock.date))))
                        Button(remaining == 0 ? "重新发送" : "\(remaining) 秒后重发") { send("send") }
                            .disabled(remaining > 0)
                    }
                    Spacer()
                    Button("验证并绑定…") { confirm = true }.disabled(code.isEmpty).buttonStyle(.borderedProminent)
                }
            case "confirmed":
                Text("学校已确认绑定。请保存密钥后再关闭。")
                Button("重试保存到钥匙串") { persist() }
            default: Text("验证会话已结束，请重新打开。")
            }
            if !error.isEmpty { Text(error).foregroundStyle(.orange) }
            HStack {
                if busy { ProgressView().controlSize(.small); Text("正在处理…") }
                Spacer()
                Button("取消") { dismiss() }.disabled(step.stage == "confirmed").keyboardShortcut(.cancelAction)
            }
        }.lineLimit(nil).padding(24).frame(width: 450).fixedSize(horizontal: false, vertical: true).disabled(busy).interactiveDismissDisabled(busy || step.stage == "confirmed")
        .confirmationDialog("为 \(student) 绑定新的动态口令？", isPresented: $confirm, titleVisibility: .visible) {
            Button("确认绑定并保存校园账号") { send("bind", code) }
            Button("取消", role: .cancel) {}
        } message: {
            Text("重新绑定可能让原验证器失效。学校确认后，将立即把此学号、密码和新密钥存入当前 ICN 账号的本机钥匙串。")
        }
        .onDisappear { let current = session; Task { await current.close() } }
    }

    @ViewBuilder private var puzzle: some View {
        if let bg = step.image.flatMap(NSImage.init(data:)), let piece = step.piece.flatMap(NSImage.init(data:)) {
            let width = max(1, bg.size.width)
            let scale = min(1.25, 390 / width)
            Text("拖动滑块，将拼图移到缺口处。")
            ZStack(alignment: .topLeading) {
                Image(nsImage: bg).resizable().frame(width: width * scale, height: bg.size.height * scale)
                Image(nsImage: piece).resizable().frame(width: piece.size.width * scale, height: piece.size.height * scale)
                    .offset(x: offset * scale)
            }
            Slider(value: $offset, in: 0...max(1, width - piece.size.width), step: 1)
            HStack {
                Button("更换拼图") { send("refresh") }
                Spacer()
                Button("验证并发送短信") { send("solve", String(Int(offset))) }
            }
        } else { Button("重新获取拼图") { send("refresh") } }
    }

    private func send(_ action: String, _ value: String = "") {
        guard !busy else { return }
        if step.stage == "restart" { session = CampusSession() }
        busy = true
        code = ""
        error = ""
        Task {
            defer { busy = false }
            do {
                step = try await session.request(action, value: value, student: student, password: password)
                if let number = step.phone { phone = number }
                if let wait = step.wait { retry = Date().addingTimeInterval(Double(wait)) }
                offset = 0
                error = step.message ?? ""
                if step.stage == "confirmed" { persist() }
            } catch {
                await session.close()
                step = CampusStep(stage: "restart")
                self.error = "未收到账号中心的确认，请检查网络和绑定状态。"
            }
        }
    }

    private func persist() {
        guard let secret = step.secret else { return }
        do {
            guard bridge.account == .current else { throw DesktopCredentials.Failure.invalid }
            let store = bridge.credentials
            var values = try store.read()
            values["STUID"] = student
            values["UISPSW"] = password
            values["UIS_OTP_SECRET"] = secret
            try store.write(values)
            saved(secret)
            dismiss()
        } catch { self.error = "保存失败，请解锁钥匙串后重试，无需再次绑定。" }
    }
}
