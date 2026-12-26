import SwiftUI

struct AccountSetupSidebar: View {
    private let pages = AccountSettingsPage.onboardingOrder
    let page: AccountSettingsPage
    private var step: Int { page.onboardingStep ?? 0 }
    let accent: Color
    let personal: Bool
    let installer: ModelInstaller
    let isVerified: (AccountSettingsPage) -> Bool
    let selectPage: (AccountSettingsPage) -> Void
    let openResources: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 9) {
                Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 37, height: 37)
                Text("iCourseNotes").font(.system(size: 15, weight: .semibold, design: .serif))
            }.padding(.leading, 8).padding(.bottom, 22)
            HStack { Text("首次设置"); Spacer(); Text("\(step + 1) / \(pages.count)").monospacedDigit() }.font(.callout.weight(.medium)).foregroundStyle(.secondary)
            HStack(spacing: 4) {
                ForEach(pages.indices, id: \.self) { index in
                    Capsule().fill(index <= step ? accent.opacity(0.82) : AppTheme.guideLine).frame(height: 3)
                }
            }.padding(.top, 4).padding(.bottom, 15)
            ForEach(pages, id: \.self) { item in
                Button { selectPage(item) } label: {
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
            if installer.running, page != .resources {
                Button { openResources() } label: {
                    VStack(alignment: .leading, spacing: 6) {
                        if installer.downloading {
                            ProgressView(value: installer.progress)
                            Text(installer.status).monospacedDigit()
                        } else { Text(installer.status) }
                    }.font(.caption).padding(.bottom, 10)
                }.buttonStyle(.plain)
            }
            Label(personal ? "个人工作区" : "项目工作区", systemImage: personal ? "internaldrive" : "arrow.triangle.2.circlepath")
                .font(.callout).foregroundStyle(.secondary).padding(.leading, 10)
        }.padding(.horizontal, 14).padding(.vertical, 24).frame(width: 204).background(AppTheme.sidebarBackground)
    }
}

struct AccountSetupWelcome: View {
    let accent: Color

    var body: some View {
        VStack(alignment: .leading, spacing: 19) {
            CampusBanner()
            Text("欢迎使用 iCourseNotes").font(.system(size: 27, weight: .semibold, design: .serif))
            Text("从个人课表选择课程，把课堂回放整理成可搜索的笔记。")
                .font(.title3).foregroundStyle(.secondary)
            Divider()
            ForEach([AccountSettingsPage.campus, .courses, .api, .resources], id: \.self) { item in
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
}

struct AccountSetupReadiness: View {
    let page: AccountSettingsPage
    let accent: Color
    let campusDetail: String
    let campusVerified: Bool
    let courseCount: Int
    let apiDetail: String
    let apiVerified: Bool
    let installer: ModelInstaller
    let selectPage: (AccountSettingsPage) -> Void
    let personal: Bool

    private func readinessRow(_ item: AccountSettingsPage, _ detail: String, ok: Bool) -> some View {
        Button {
            selectPage(item)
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

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            AccountSettingsCard {
                readinessRow(.campus, campusDetail, ok: campusVerified)
                Divider()
                readinessRow(.courses, courseCount == 0 ? "未订阅 · 可稍后选课" : "已选 " + String(courseCount) + " 门", ok: courseCount > 0)
                Divider()
                readinessRow(.api, apiDetail, ok: apiVerified)
                Divider()
                readinessRow(.resources, installer.status, ok: installer.ready)
            }
            Label(installer.ready ? "本地模型已就绪。识别前请先检查新回放。" : "可以先保存设置。模型校验通过后即可开始识别。",
                  systemImage: "info.circle").foregroundStyle(.secondary)
            AccountPrivacyNotice(personal: personal)
        }
    }
}

struct AccountPrivacyNotice: View {
    let personal: Bool

    var body: some View {
        Label(personal ? "校园账号共用，API 密钥按工作区保存在本机钥匙串。验证使用当前输入，保存后生效。" :
                "留空的账号组或密钥沿用项目文件。可先在工作区导入，再验证当前输入。", systemImage: "lock.shield")
            .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
    }
}
