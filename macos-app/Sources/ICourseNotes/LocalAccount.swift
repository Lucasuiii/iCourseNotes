import SwiftUI

/// The original account keeps its existing paths, preference domain and Keychain items.
struct LocalAccount: Hashable, Identifiable, Sendable {
    let id: UUID?
    static let original = LocalAccount(id: nil)
    static var current: Self {
        Self(id: UserDefaults.standard.string(forKey: "ICN.currentAccount").flatMap(UUID.init(uuidString:)))
    }
    static var all: [Self] {
        let ids = UserDefaults.standard.stringArray(forKey: "ICN.accounts") ?? []
        return [.original] + ids.compactMap { UUID(uuidString: $0).map { Self(id: $0) } }
    }

    var defaults: UserDefaults {
        guard let id else { return .standard }
        return UserDefaults(suiteName: "io.github.lucasuiii.icoursenotes.account." + id.uuidString)!
    }
    var name: String {
        let value = defaults.string(forKey: "displayUsername")?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        if !value.isEmpty { return value }
        if let data = defaults.data(forKey: "cachedGitHubProfile"),
           let profile = try? JSONDecoder().decode(GitHubProfile.self, from: data) { return profile.displayName }
        return fallbackName
    }
    var fallbackName: String {
        id.map { "账号 " + $0.uuidString.prefix(6) } ?? "默认账号"
    }
    var root: URL {
        guard let id else { return PersonalWorkspace.root }
        return URL.applicationSupportDirectory.appending(path: "iCourseNotes/Accounts/\(id.uuidString)/Personal", directoryHint: .isDirectory)
    }
    var courseKey: String {
        id.map { "personalCourseIDs." + $0.uuidString } ?? PersonalWorkspace.courses
    }
    func activate() {
        if let id, !Self.all.contains(self) {
            let ids = Self.all.compactMap { $0.id?.uuidString }
            UserDefaults.standard.set(ids + [id.uuidString], forKey: "ICN.accounts")
        }
        UserDefaults.standard.set(id?.uuidString, forKey: "ICN.currentAccount")
    }
}

struct AccountChooser: View {
    let model: AppModel
    let switchWorkspace: (Bool) -> Void
    @State private var creating = false
    @State private var name = ""
    @State private var error = ""
    @State private var preparing = false
    @AppStorage("displayUsername") private var username = ""

    var body: some View {
        HStack {
            Label("本机账号", systemImage: "person.crop.circle").font(.headline)
            Spacer()
            Menu("切换账号") {
                ForEach(LocalAccount.all) { account in
                    Button { select(account) } label: {
                        if account == .current {
                            Label(username.isEmpty ? account.name : username, systemImage: "checkmark")
                        } else { Text(account.name) }
                    }.disabled(account == .current)
                }
                Divider()
                Button("新建账号…") { name = ""; creating = true }
            }.fixedSize().disabled(preparing)
        }
        .alert("新建本机账号", isPresented: $creating) {
            TextField("账号名称", text: $name)
            Button("取消", role: .cancel) {}
            Button("创建并切换") { select(LocalAccount(id: UUID()), newName: name.trimmingCharacters(in: .whitespacesAndNewlines)) }
                .disabled(name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        } message: {
            Text("新账号使用独立的个人笔记库、校园登录和模型配置。")
        }
        if !error.isEmpty { Text(error).foregroundStyle(.red) }
    }

    private func select(_ account: LocalAccount, newName: String? = nil) {
        guard !preparing, model.canSwitchWorkspace else {
            error = "请等当前任务结束后再切换账号。"; return
        }
        if let newName, LocalAccount.all.contains(where: { $0.name.localizedCaseInsensitiveCompare(newName) == .orderedSame }) {
            error = "这个账号名称已使用。"; return
        }
        preparing = true
        Task {
            defer { preparing = false }
            do {
                let personal = account.defaults.bool(forKey: PersonalWorkspace.preference) ||
                    Bridge.locateProject(for: account).map { !Bridge(projectRoot: $0, account: account).hasProjectSettings } ?? true
                if personal { _ = try await Task.detached { try PersonalWorkspace.prepare(at: account.root, allowRetry: true) }.value }
                guard model.canSwitchWorkspace, model.bridge != nil else { throw BridgeError(message: "工作区状态已变化，请重试。") }
                if let newName { account.defaults.set(newName, forKey: "displayUsername") }
                account.activate()
                switchWorkspace(personal)
            } catch let failure as DesktopCredentials.Failure {
                self.error = failure.message
            } catch {
                self.error = (error as? BridgeError)?.message ?? error.localizedDescription
            }
        }
    }
}
