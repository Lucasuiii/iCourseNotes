import SwiftUI

struct GitHubProfile: Decodable {
    let id: Int
    let login: String
    let name: String?

    var displayName: String {
        let trimmed = name?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return trimmed.isEmpty ? login : trimmed
    }

    var avatar: URL? { URL(string: "https://avatars.githubusercontent.com/u/\(id)?s=64") }
}

struct SidebarAccount: View {
    @Environment(AppModel.self) private var model
    let profile: GitHubProfile?
    let personal: Bool

    var body: some View {
        HStack(spacing: 9) {
            AsyncImage(url: profile?.avatar) { image in
                image.resizable().scaledToFill()
            } placeholder: {
                Image(systemName: "person.crop.circle.fill")
                    .resizable().foregroundStyle(.secondary)
            }
            .frame(width: 26, height: 26)
            .clipShape(Circle())
            .accessibilityHidden(true)

            Text(profile?.displayName ?? (personal ? "个人工作区" : "项目工作区"))
                .font(.callout.weight(.medium))
                .lineLimit(1)
                .truncationMode(.tail)
                .help(profile.map { "GitHub · @\($0.login)" } ?? "本机工作区")
            Spacer(minLength: 0)
            Button { model.showWorkbench(.settings) } label: {
                Image(systemName: "gearshape")
                    .font(.system(size: 14))
                    .frame(width: 28, height: 28)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .foregroundStyle(.secondary)
            .accessibilityLabel("设置")
            .help("设置（⌘,）")
        }
        .padding(.horizontal, 13)
        .padding(.vertical, 10)
        .overlay(alignment: .top) { Divider().padding(.horizontal, 12) }
    }
}
