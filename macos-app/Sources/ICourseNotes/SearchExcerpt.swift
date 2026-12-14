import SwiftUI
import WebKit

/// One offscreen typesetter for the visible sidebar. Never allocate a browser per row.
@MainActor
final class ExcerptTypesetter {
    static let shared = ExcerptTypesetter()
    private let web: WKWebView
    private var busy = false

    private init() {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        web = WKWebView(frame: CGRect(x: 0, y: 0, width: 220, height: 64), configuration: config)
        web.setValue(false, forKey: "drawsBackground")
    }

    func image(text: String, query: String, width: Int) async throws -> NSImage? {
        guard let dir = Bundle.main.resourceURL?.appending(path: "web"), width > 20 else { return nil }
        while busy { try await Task.sleep(for: .milliseconds(40)) }
        busy = true
        defer { busy = false }
        web.frame.size.width = CGFloat(width)
        if web.url == nil {
            web.loadFileURL(dir.appending(path: "excerpt.html"), allowingReadAccessTo: dir)
        }
        for _ in 0..<100 {
            if !web.isLoading && web.url != nil { break }
            try await Task.sleep(for: .milliseconds(20))
        }
        let height = try await web.callAsyncJavaScript("""
            const el = document.body;
            ICS.render.mathPreview(el, text, query);
            void el.offsetHeight; // Start font loads before awaiting the FontFaceSet.
            await document.fonts.ready;
            return Math.min(60, el.offsetHeight);
            """, arguments: ["text": text, "query": query], in: nil, contentWorld: .page)
        guard let height = height as? NSNumber, height.intValue > 0 else { return nil }
        let options = WKSnapshotConfiguration()
        options.rect = CGRect(x: 0, y: 0, width: CGFloat(width), height: CGFloat(height.intValue))
        let result = try await web.takeSnapshot(configuration: options)
        result.isTemplate = true
        return result
    }
}

struct SearchExcerpt: View {
    let text: String
    let query: String
    @State private var width = 0
    @State private var image: NSImage?

    var body: some View {
        Group {
            if let image {
                Image(nsImage: image).renderingMode(.template).accessibilityLabel(text)
            } else {
                Text(text).font(.caption).lineLimit(3)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(GeometryReader { geo in
            Color.clear.onChange(of: geo.size.width, initial: true) { _, value in width = Int(value) }
        })
        .task(id: "\(width)|\(query)|\(text)") {
            image = nil
            guard width > 20, text.contains("$") || text.contains("\\(") || text.contains("\\[") else { return }
            let result = try? await ExcerptTypesetter.shared.image(text: text, query: query, width: width)
            if !Task.isCancelled { image = result }
        }
    }
}
