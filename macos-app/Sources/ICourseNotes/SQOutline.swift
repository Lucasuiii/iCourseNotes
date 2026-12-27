import SwiftUI

struct SQHeading: Codable, Identifiable, Equatable {
    let id, title, preview: String
    let level: Int
}

private struct HeadingAnchor: PreferenceKey {
    static var defaultValue: Anchor<CGRect>? { nil }
    static func reduce(value: inout Anchor<CGRect>?, nextValue: () -> Anchor<CGRect>?) {
        value = nextValue() ?? value
    }
}

struct SQOutline: View {
    let items: [SQHeading]
    let active: String
    let jump: (String) -> Void
    @State private var hovered: SQHeading?
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        GeometryReader { bounds in
            ScrollViewReader { proxy in
                ScrollView(.vertical, showsIndicators: false) {
                    LazyVStack(spacing: 0) {
                        let focus = hovered.flatMap { items.firstIndex(of: $0) }
                        ForEach(Array(items.enumerated()), id: \.element.id) { index, item in
                            tick(item, distance: focus.map { abs($0 - index) } ?? 4).id(item.id)
                        }
                    }
                    .padding(.vertical, 16)
                    .frame(minHeight: bounds.size.height)
                }
                .onChange(of: active, initial: true) { _, id in
                    if !id.isEmpty { proxy.scrollTo(id, anchor: .center) }
                }
                .onChange(of: items) { hovered = nil }
                .onHover { if !$0 { hovered = nil } }
            }
        }
        .frame(width: 38)
        .background(AppTheme.paperBackground)
        .overlayPreferenceValue(HeadingAnchor.self) { anchor in
            GeometryReader { bounds in
                if let anchor, let hovered {
                    let y = bounds[anchor].midY
                    if y >= 0 && y <= bounds.size.height {
                        preview(hovered)
                            .position(x: -158, y: min(max(64, y), max(64, bounds.size.height - 64)))
                    }
                }
            }
            .allowsHitTesting(false)
        }
    }

    private func tick(_ item: SQHeading, distance: Int) -> some View {
        let current = item.id == active
        let resting = max(5, 11 - CGFloat(item.level))
        let width = [26, 20, 14, 10][min(distance, 3)]
        return Button {
            hovered = nil
            jump(item.id)
        } label: {
            Rectangle()
                .fill(Color.primary.opacity(distance == 0 ? 1 : current ? 0.68 : 0.19))
                .frame(width: max(resting, distance < 4 ? CGFloat(width) : 0), height: 2)
                .frame(width: 30, height: 11, alignment: .trailing)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .animation(reduceMotion ? nil : .easeOut(duration: 0.12), value: distance)
        .onHover { inside in
            if inside { hovered = item } else if hovered == item { hovered = nil }
        }
        .anchorPreference(key: HeadingAnchor.self, value: .bounds) { distance == 0 ? $0 : nil }
        .accessibilityLabel(item.title).accessibilityAddTraits(current ? .isSelected : [])
    }

    private func preview(_ item: SQHeading) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(item.title).font(.headline).lineLimit(1)
            if !item.preview.isEmpty {
                Text(item.preview).font(.callout).foregroundStyle(.secondary).lineLimit(3)
            }
        }
        .padding(11).frame(width: 300, alignment: .leading).fixedSize(horizontal: false, vertical: true)
        .background(AppTheme.paperBackground, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(.quaternary))
        .shadow(color: .black.opacity(0.1), radius: 9, y: 3)
    }
}
