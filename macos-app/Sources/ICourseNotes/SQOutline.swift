import SwiftUI

struct SQHeading: Codable, Identifiable, Equatable {
    let id, title, preview: String
    let level: Int
}

struct SQOutline: View {
    let items: [SQHeading]
    let active: String
    let jump: (String) -> Void
    @State private var hover: String?

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView(.vertical, showsIndicators: false) {
                LazyVStack(alignment: .trailing, spacing: 1) {
                    ForEach(items) { item in
                        let on = item.id == active
                        Button { jump(item.id) } label: {
                            Capsule()
                                .fill(on ? Color.accentColor : Color.primary.opacity(hover == item.id ? 0.7 : 0.27))
                                .frame(width: max(6, 22 - CGFloat(item.level) * 3), height: on ? 3 : 1.6)
                                .frame(width: 28, height: 13, alignment: .trailing).contentShape(Rectangle())
                        }
                        .id(item.id).buttonStyle(.plain)
                        .onHover { if $0 { hover = item.id } else if hover == item.id { hover = nil } }
                        .help(item.title + "\n" + item.preview)
                        .accessibilityLabel(item.title).accessibilityAddTraits(on ? .isSelected : [])
                    }
                }.padding(.vertical, 20).padding(.trailing, 8)
            }
            .onChange(of: active, initial: true) { _, id in proxy.scrollTo(id) }
        }.frame(width: 36)
    }
}
