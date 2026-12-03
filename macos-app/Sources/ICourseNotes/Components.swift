import AppKit
import SwiftUI

enum AppAccent: String, CaseIterable, Identifiable {
    case clay, things, linear, perplexity, bear, graphite

    var id: Self { self }

    var title: String {
        switch self {
        case .clay: return "赤陶"
        case .things: return "晴蓝"
        case .linear: return "极光靛"
        case .perplexity: return "青岚"
        case .bear: return "绯红"
        case .graphite: return "石墨"
        }
    }

    var lightRGB: (CGFloat, CGFloat, CGFloat) {
        switch self {
        case .clay:       return (0xb5 / 255, 0x53 / 255, 0x2a / 255)
        case .things:     return (0x2f / 255, 0x6c / 255, 0xb0 / 255)
        case .linear:     return (0x5e / 255, 0x6a / 255, 0xd2 / 255)
        case .perplexity: return (0x1e / 255, 0x7a / 255, 0x78 / 255)
        case .bear:       return (0xb5 / 255, 0x44 / 255, 0x46 / 255)
        case .graphite:   return (0x44 / 255, 0x41 / 255, 0x3c / 255)
        }
    }

    var darkRGB: (CGFloat, CGFloat, CGFloat) {
        switch self {
        case .clay:       return (0xe8 / 255, 0x93 / 255, 0x5f / 255)
        case .things:     return (0x73 / 255, 0xaa / 255, 0xe8 / 255)
        case .linear:     return (0x90 / 255, 0x9b / 255, 0xf5 / 255)
        case .perplexity: return (0x5e / 255, 0xc4 / 255, 0xc0 / 255)
        case .bear:       return (0xe4 / 255, 0x80 / 255, 0x82 / 255)
        case .graphite:   return (0xc8 / 255, 0xc2 / 255, 0xb6 / 255)
        }
    }
}

/// Shared warm-paper editorial palette matching web/note.css in both Light and Dark appearances.
enum AppTheme {
    private static func dynamic(light: (CGFloat, CGFloat, CGFloat, CGFloat),
                                dark: (CGFloat, CGFloat, CGFloat, CGFloat)) -> Color {
        Color(nsColor: NSColor(name: nil) { appearance in
            let c = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? dark : light
            return NSColor(srgbRed: c.0, green: c.1, blue: c.2, alpha: c.3)
        })
    }

    static let paperBackground = dynamic(
        light: (0xfb / 255, 0xf9 / 255, 0xf4 / 255, 1),
        dark:  (0x1b / 255, 0x1a / 255, 0x18 / 255, 1)
    )
    static let sidebarBackground = dynamic(
        light: (0xf3 / 255, 0xef / 255, 0xe7 / 255, 1),
        dark:  (0x22 / 255, 0x20 / 255, 0x1c / 255, 1)
    )
    static let cardBackground = dynamic(
        light: (0xf4 / 255, 0xf0 / 255, 0xe6 / 255, 1),
        dark:  (0x25 / 255, 0x23 / 255, 0x1e / 255, 1)
    )
    static let cardBorder = dynamic(
        light: (60 / 255, 50 / 255, 30 / 255, 0.11),
        dark:  (255 / 255, 245 / 255, 225 / 255, 0.09)
    )
    static let hoverFill = dynamic(
        light: (60 / 255, 50 / 255, 30 / 255, 0.055),
        dark:  (255 / 255, 245 / 255, 225 / 255, 0.06)
    )
    static let guideLine = dynamic(
        light: (60 / 255, 50 / 255, 30 / 255, 0.11),
        dark:  (255 / 255, 245 / 255, 225 / 255, 0.10)
    )

    static func accent(for preset: AppAccent) -> Color {
        let l = preset.lightRGB, d = preset.darkRGB
        return dynamic(light: (l.0, l.1, l.2, 1), dark: (d.0, d.1, d.2, 1))
    }

    static func accentSoft(for preset: AppAccent) -> Color {
        let l = preset.lightRGB, d = preset.darkRGB
        let la: CGFloat = preset == .graphite ? 0.095 : 0.105
        let da: CGFloat = preset == .graphite ? 0.13 : 0.15
        return dynamic(light: (l.0, l.1, l.2, la), dark: (d.0, d.1, d.2, da))
    }

    static let accent = accent(for: .clay)
    static let accentSoft = accentSoft(for: .clay)
}

extension Color {
    static func status(_ s: String?) -> Color {
        switch s ?? "" {
        case "running", "starting", "publishing": return .blue
        // Three meanings only: orange needs you, red failed, blue is the system working; the rest is quiet.
        case "paused", "awaiting_content_review", "awaiting_review", "awaiting_publication": return .orange
        case "failed", "publication_failed", "coordinator_failed", "interrupted", "finished_with_failures", "blocked_resource": return .red
        default: return .secondary
        }
    }
}

struct StatusPill: View {
    let status: String?
    var label: String? = nil
    var body: some View {
        let c = Color.status(status)
        HStack(spacing: 5) {
            Circle().fill(c).frame(width: 6, height: 6)
                .overlay {
                    if status == "running" {
                        Circle().stroke(c.opacity(0.5), lineWidth: 2).scaleEffect(1.9)
                            .phaseAnimator([0.3, 1]) { v, p in v.opacity(1.2 - p) }
                    }
                }
            Text(label ?? Labels.status(status)).font(.caption.weight(.semibold))
        }
        .padding(.horizontal, 9).padding(.vertical, 4)
        .background(c.opacity(0.12), in: Capsule())
        .foregroundStyle(c == .secondary ? Color.secondary : c)
    }
}

struct Card<Content: View>: View {
    var padding: CGFloat = 16
    @ViewBuilder var content: Content
    var body: some View {
        content
            .padding(padding)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(AppTheme.cardBackground, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(AppTheme.cardBorder, lineWidth: 0.8))
    }
}

struct SectionHeader: View {
    let title: String
    var subtitle: String? = nil
    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title).font(.headline)
            if let subtitle { Text(subtitle).font(.caption).foregroundStyle(.secondary) }
        }
    }
}

struct EmptyState: View {
    let icon: String
    let title: String
    var message: String? = nil
    var body: some View {
        VStack(spacing: 10) {
            Image(systemName: icon).font(.system(size: 38, weight: .light)).foregroundStyle(.tertiary)
            Text(title).font(.title3.weight(.medium)).foregroundStyle(.secondary)
            if let message {
                Text(message).font(.callout).foregroundStyle(.tertiary).multilineTextAlignment(.center).frame(maxWidth: 380)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .padding(40)
    }
}

struct ToastView: View {
    let toast: Toast
    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: toast.isError ? "exclamationmark.triangle.fill" : "checkmark.circle.fill")
                .foregroundStyle(toast.isError ? .orange : .green)
            Text(toast.text).font(.callout)
        }
        .padding(.horizontal, 16).padding(.vertical, 10)
        .background(.regularMaterial, in: Capsule())
        .shadow(color: .black.opacity(0.15), radius: 12, y: 4)
        .padding(.bottom, 20)
    }
}

func relative(_ date: Date?) -> String {
    guard let date else { return "—" }
    let f = RelativeDateTimeFormatter()
    f.locale = Locale(identifier: "zh_CN")
    f.unitsStyle = .short
    return f.localizedString(for: date, relativeTo: Date())
}

func shortTime(_ date: Date?) -> String {
    guard let date else { return "—" }
    let f = DateFormatter()
    f.locale = Locale(identifier: "zh_CN")
    f.dateFormat = Calendar.current.isDateInToday(date) ? "今天 HH:mm" : "M月d日 HH:mm"
    return f.string(from: date)
}

func weekday(_ iso: String) -> String {
    let f = DateFormatter(); f.dateFormat = "yyyy-MM-dd"
    guard let d = f.date(from: iso) else { return "" }
    return ["周日", "周一", "周二", "周三", "周四", "周五", "周六"][Calendar.current.component(.weekday, from: d) - 1]
}

func shortDate(_ iso: String) -> String {
    let parts = iso.split(separator: "-")
    guard parts.count == 3, let m = Int(parts[1]), let d = Int(parts[2]) else { return iso }
    return "\(m)月\(d)日"
}

/// "2026-10-30第2-5节" → "第2-5节"
func sessionLabel(_ title: String?, date: String?) -> String {
    guard var t = title else { return "" }
    if let date, t.hasPrefix(date) { t.removeFirst(date.count) }
    return t.trimmingCharacters(in: .whitespaces)
}


/// "<prefix> 3 分钟前" that turns orange once the data is older than `staleAfter` seconds.
struct FreshnessLabel: View {
    let prefix: String
    let time: Double?
    let staleAfter: Double
    var body: some View {
        TimelineView(.periodic(from: .now, by: 30)) { ctx in
            let age = time.map { ctx.date.timeIntervalSince1970 - $0 } ?? .infinity
            Text("\(prefix) \(relative(time.map { Date(timeIntervalSince1970: $0) }))")
                .foregroundStyle(age > staleAfter ? Color.orange : Color.secondary)
                .help(age > staleAfter ? "数据可能已过期" : "")
        }
    }
}
