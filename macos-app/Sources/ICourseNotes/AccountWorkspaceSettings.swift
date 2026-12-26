import SwiftUI

struct AccountWorkspaceSettings: View {
    let model: AppModel
    let bridge: Bridge
    let onboarding: Bool
    let accent: Color
    let hasChanges: Bool
    let canResetCredentials: Bool
    @Binding var profile: DisplayProfile
    let savingProfile: Bool
    let profileMessage: String
    let switchWorkspace: (Bool) -> Void
    let requestSwitch: () -> Void
    let importLegacy: () -> Void
    let requestReset: () -> Void
    let setMessage: (String) -> Void

    private var personal: Bool { model.personal }

    var body: some View {
        Group {
            AccountSettingsCard {
                AccountChooser(model: model, switchWorkspace: switchWorkspace).disabled(hasChanges)
                ProfileEditor(profile: $profile)
                if !onboarding, savingProfile || !profileMessage.isEmpty {
                    HStack(spacing: 8) {
                        if savingProfile { ProgressView().controlSize(.small) }
                        Text(savingProfile ? "正在保存…" : profileMessage)
                            .font(.callout).foregroundStyle(.secondary)
                    }
                }
            }
            AccountSettingsCard {
                Label("工作区", systemImage: "folder").font(.headline)
                ForEach([true, false], id: \.self) { local in
                    if !local { Divider() }
                    Button { if local != personal { requestSwitch() } } label: {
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
                    }.buttonStyle(.plain).disabled(hasChanges || (!local && !bridge.hasProjectSettings))
                }
                if bridge.account != .original && !bridge.hasProjectSettings {
                    Button("关联独立项目…") {
                        let panel = NSOpenPanel()
                        panel.canChooseFiles = false
                        panel.canChooseDirectories = true
                        guard panel.runModal() == .OK, let url = panel.url else { return }
                        guard model.canSwitchWorkspace else { setMessage("请等当前任务完成。"); return }
                        guard Bridge(projectRoot: url).hasProjectSettings else { setMessage("请选择已配置的项目目录。"); return }
                        guard Bridge.availableProject(url, for: bridge.account) else {
                            setMessage("此项目已关联其他本机账号，请选择独立的项目目录。"); return
                        }
                        bridge.account.defaults.set(url.path, forKey: "projectRoot")
                        switchWorkspace(false)
                    }.disabled(hasChanges)
                }
            }
            if !personal {
                AccountSettingsCard {
                    RepositoryPicker(model: model, bridge: bridge, hasChanges: hasChanges) {
                        switchWorkspace(false)
                    }
                }
            }
            AccountSettingsCard {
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
                    if !personal { Button("导入项目凭据") { importLegacy() } }
                    Spacer()
                    Button("清除凭据…", role: .destructive) { requestReset() }.disabled(!canResetCredentials || hasChanges)
                }
            }
        }
    }
}
