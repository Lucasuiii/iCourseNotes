import SwiftUI
import ImageIO
import UniformTypeIdentifiers

struct GitHubProfile: Codable {
    let id: Int
    let login: String
    let name: String?

    var displayName: String {
        let trimmed = name?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return trimmed.isEmpty ? login : trimmed
    }

    var avatar: URL? { URL(string: "https://avatars.githubusercontent.com/u/\(id)?s=128") }
}

struct DisplayProfile: Equatable {
    var username: String
    var avatar: Data

    init(defaults: UserDefaults) {
        username = defaults.string(forKey: "displayUsername") ?? ""
        avatar = defaults.data(forKey: "displayAvatar") ?? Data()
    }

    func save(to defaults: UserDefaults) {
        defaults.set(username, forKey: "displayUsername")
        defaults.set(avatar, forKey: "displayAvatar")
    }
}

private struct AccountIdentity: View {
    let profile: GitHubProfile?
    var size: CGFloat = 26
    var preview: DisplayProfile?
    @AppStorage("displayUsername") private var username = ""
    @AppStorage("displayAvatar") private var avatar = Data()
    @AppStorage("cachedGitHubProfile") private var cached = Data()
    @AppStorage("cachedGitHubAvatar") private var githubImage = Data()

    var body: some View {
        let account = profile ?? (try? JSONDecoder().decode(GitHubProfile.self, from: cached))
        let avatar = preview?.avatar ?? self.avatar
        let name = (preview?.username ?? username).trimmingCharacters(in: .whitespacesAndNewlines)
        HStack(spacing: 10) {
            Group {
                if let image = NSImage(data: avatar.isEmpty ? githubImage : avatar) {
                    Image(nsImage: image).resizable().scaledToFill()
                } else {
                    Image(systemName: "person.crop.circle.fill").resizable().foregroundStyle(.secondary)
                }
            }.frame(width: size, height: size).clipShape(Circle()).accessibilityHidden(true)
            Text(name.isEmpty ? account?.displayName ?? LocalAccount.current.fallbackName : name)
                .font(.callout.weight(.medium)).lineLimit(1)
            Spacer(minLength: 0)
        }
    }
}

struct ProfileEditor: View {
    @Binding var profile: DisplayProfile
    @State private var error = ""

    var body: some View {
        HStack {
            AccountIdentity(profile: nil, size: 58, preview: profile)
            Button("选择头像…") { choose() }
            Button("恢复头像") { profile.avatar = Data(); error = "" }.disabled(profile.avatar.isEmpty)
        }
        Divider()
        HStack {
            Text("用户名")
            TextField("使用 GitHub 名称", text: $profile.username).textFieldStyle(.roundedBorder)
            Button("恢复名称") { profile.username = "" }.disabled(profile.username.isEmpty)
        }
        if !error.isEmpty { Text(error).foregroundStyle(.red) }
        Text("仅更改本机显示。个人工作区使用上次缓存的 GitHub 资料。")
            .font(.callout).foregroundStyle(.secondary)
    }

    private func choose() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.image]
        guard panel.runModal() == .OK, let url = panel.url else { return }
        guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
              let image = CGImageSourceCreateThumbnailAtIndex(source, 0, [
                kCGImageSourceCreateThumbnailFromImageAlways: true,
                kCGImageSourceCreateThumbnailWithTransform: true,
                kCGImageSourceThumbnailMaxPixelSize: 256
              ] as CFDictionary),
              let data = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:])
        else { error = "无法读取图片，请选择其他图片。"; return }
        profile.avatar = data
        error = ""
    }
}

struct SidebarAccount: View {
    @Environment(\.displayScale) private var displayScale
    let profile: GitHubProfile?
    @AppStorage("cachedGitHubProfile") private var cached = Data()
    @AppStorage("cachedGitHubAvatar") private var githubImage = Data()

    var body: some View {
        AccountIdentity(profile: profile)
            .task(id: profile?.id) {
                guard let profile, let url = profile.avatar else { return }
                if (try? JSONDecoder().decode(GitHubProfile.self, from: cached))?.id != profile.id { githubImage = Data() }
                cached = (try? JSONEncoder().encode(profile)) ?? Data()
                if let (data, _) = try? await URLSession.shared.data(from: url), !Task.isCancelled,
                   data.count < 512000, NSImage(data: data) != nil { githubImage = data }
            }
            .padding(.horizontal, 13)
            .padding(.vertical, 10)
            .overlay(alignment: .top) {
                Rectangle().fill(.separator).frame(height: 1 / displayScale).padding(.horizontal, 12)
            }
    }
}
