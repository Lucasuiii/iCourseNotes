import SwiftUI
import WebKit
import CryptoKit

struct RenderReport: Equatable { var katex = 0; var katexErrors = 0; var figures = 0; var unformattedMath = false }

enum ReaderDirection: String { case previous, next }

struct ReaderNeighbors: Encodable, Equatable {
    var previous: String?
    var next: String?
}

struct ReaderPosition: Codable, Equatable {
    let heading: String
    let index: Int
    let offset: Double
    let fraction: Double

    private final class KeyCache: @unchecked Sendable {
        static let shared = KeyCache()
        private let lock = NSLock()
        private var cache: [String: String] = [:]
        func key(for path: String) -> String {
            lock.lock()
            defer { lock.unlock() }
            if let existing = cache[path] { return existing }
            let digest = SHA256.hash(data: Data(path.utf8))
            let result = "readerPositions." + digest.map { String(format: "%02x", $0) }.joined()
            cache[path] = result
            return result
        }
    }

    static func storageKey(_ project: URL?) -> String {
        KeyCache.shared.key(for: project?.path ?? "")
    }

    static func load(_ id: String, key: String) -> ReaderPosition? {
        guard let data = UserDefaults.standard.data(forKey: key + "." + id) else { return nil }
        return try? JSONDecoder().decode(Self.self, from: data)
    }

    func save(_ id: String, key: String) {
        if let data = try? JSONEncoder().encode(self) {
            UserDefaults.standard.set(data, forKey: key + "." + id)
        }
    }
}

struct ReaderRequest: Encodable {
    let id = UUID()
    let noteID: String
    var query: String? = nil
    var heading: String? = nil
    var position: ReaderPosition? = nil
}

/// Renders notes with the production render.js pipeline (marked → DOMPurify → KaTeX)
/// from vendored, offline copies. Nothing is loaded from the network.
struct NoteWebView: NSViewRepresentable {
    let payload: Data?
    let payloadVersion: Int
    let noteID: String?
    let positionKey: String
    let request: ReaderRequest?
    let scale: Double
    let accent: String
    let isActive: Bool
    let tocToggleSignal: Int
    let neighbors: ReaderNeighbors
    @Binding var report: RenderReport
    let onNavigate: (ReaderDirection) -> Void
    let onTocDrawerChange: (Bool, Bool) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeNSView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.userContentController.add(context.coordinator, name: "ics")
        config.websiteDataStore = .nonPersistent()
        let web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = context.coordinator
        web.setValue(false, forKey: "drawsBackground")
        if let dir = Bundle.main.resourceURL?.appending(path: "web") {
            web.loadFileURL(dir.appending(path: "note.html"), allowingReadAccessTo: dir)
        }
        context.coordinator.web = web
        context.coordinator.installKeyboardMonitor()
        return web
    }

    static func dismantleNSView(_ web: WKWebView, coordinator: Coordinator) {
        coordinator.removeKeyboardMonitor()
        web.configuration.userContentController.removeScriptMessageHandler(forName: "ics")
    }

    func updateNSView(_ web: WKWebView, context: Context) {
        context.coordinator.parent = self
        context.coordinator.apply()
    }

    final class Coordinator: NSObject, WKScriptMessageHandler, WKNavigationDelegate {
        var parent: NoteWebView
        weak var web: WKWebView?
        var ready = false
        var shownPayloadVersion: Int?
        var shownNoteID: String?
        var previousNoteID: String?
        var shownRequest: UUID?
        var shownScale: Double?
        var shownAccent: String?
        var lastTocToggleSignal: Int = 0
        var shownNeighbors: ReaderNeighbors?
        private var keyboardMonitor: Any?

        init(_ parent: NoteWebView) { self.parent = parent }

        func installKeyboardMonitor() {
            // WebKit handles shortcuts while it has focus. This also works after clicking a lecture in the list.
            keyboardMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] event in
                guard let self, let web = self.web, let window = web.window, event.window === window,
                      window.isKeyWindow, window.attachedSheet == nil, NSApp.modalWindow == nil,
                      self.parent.isActive, self.parent.payload != nil,
                      event.modifierFlags.intersection([.shift, .control, .option, .command]).isEmpty else { return event }
                let responder = window.firstResponder
                if responder is NSText || responder is NSTextField { return event }
                if let view = responder as? NSView, view === web || view.isDescendant(of: web) { return event }
                let key: String
                switch event.keyCode {
                case 123: key = "ArrowLeft"
                case 124: key = "ArrowRight"
                case 125: key = "ArrowDown"
                case 126: key = "ArrowUp"
                default: return event
                }
                web.evaluateJavaScript("ICSApp.handleArrow('\(key)', \(event.isARepeat))")
                return nil
            }
        }

        func removeKeyboardMonitor() {
            if let keyboardMonitor { NSEvent.removeMonitor(keyboardMonitor) }
            keyboardMonitor = nil
        }

        func apply() {
            guard ready, let web else { return }
            if parent.accent != shownAccent {
                shownAccent = parent.accent
                web.evaluateJavaScript("ICSApp.setAccent(\(encode(parent.accent)))")
            }
            if parent.scale != shownScale {
                shownScale = parent.scale
                web.evaluateJavaScript("ICSApp.setScale(\(parent.scale))")
            }
            if parent.tocToggleSignal != lastTocToggleSignal {
                lastTocToggleSignal = parent.tocToggleSignal
                web.evaluateJavaScript("ICSApp.toggleToc()")
            }
            let noteChanged = parent.noteID != shownNoteID || parent.payloadVersion != shownPayloadVersion
            let request = parent.request.flatMap { $0.noteID == parent.noteID && $0.id != shownRequest ? $0 : nil }
            if noteChanged {
                previousNoteID = shownNoteID
                shownNoteID = parent.noteID
                shownPayloadVersion = parent.payloadVersion
                if let id = parent.noteID, let data = parent.payload,
                   let json = String(data: data, encoding: .utf8) {
                    let location = ReaderPosition.load(id, key: parent.positionKey)
                    if let request { shownRequest = request.id }
                    web.evaluateJavaScript("ICSApp.load(\(json), {readerID:\(encode(id)), position:\(encode(location)), request:\(encode(request))})")
                } else {
                    web.evaluateJavaScript("ICSApp.clear()")
                }
            } else if let request, parent.payload != nil {
                shownRequest = request.id
                web.evaluateJavaScript("ICSApp.openLocation(\(encode(request)))")
            }
            if noteChanged || parent.neighbors != shownNeighbors {
                shownNeighbors = parent.neighbors
                if let data = try? JSONEncoder().encode(parent.neighbors), let json = String(data: data, encoding: .utf8) {
                    web.evaluateJavaScript("ICSApp.setNeighbors(\(json))")
                }
            }
        }

        private func encode<T: Encodable>(_ value: T) -> String {
            guard let data = try? JSONEncoder().encode(value) else { return "null" }
            return String(decoding: data, as: UTF8.self)
        }

        func userContentController(_ c: WKUserContentController, didReceive message: WKScriptMessage) {
            guard message.frameInfo.isMainFrame, let body = message.body as? [String: Any] else { return }
            switch body["type"] as? String {
            case "ready":
                ready = true; shownPayloadVersion = nil; shownNoteID = nil; shownRequest = nil
                shownScale = nil; shownAccent = nil; shownNeighbors = nil
                lastTocToggleSignal = parent.tocToggleSignal; apply()
            case "tocDrawer":
                let active = body["active"] as? Bool ?? false
                let open = body["open"] as? Bool ?? false
                DispatchQueue.main.async { self.parent.onTocDrawerChange(active, open) }
            case "navigate":
                if let raw = body["direction"] as? String, let direction = ReaderDirection(rawValue: raw) {
                    parent.onNavigate(direction)
                }
            case "position":
                if let id = body["readerID"] as? String, id == shownNoteID || id == previousNoteID,
                   let raw = body["position"], let data = try? JSONSerialization.data(withJSONObject: raw),
                   let position = try? JSONDecoder().decode(ReaderPosition.self, from: data),
                   position.heading.count <= 500, position.offset.isFinite,
                   (0...1).contains(position.fraction) {
                    position.save(id, key: parent.positionKey)
                }
            case "rendered":
                let r = RenderReport(katex: body["katex"] as? Int ?? 0, katexErrors: body["katexErrors"] as? Int ?? 0,
                                     figures: body["figures"] as? Int ?? 0,
                                     unformattedMath: body["unformattedMath"] as? Bool ?? false)
                DispatchQueue.main.async {
                    if self.parent.report != r { self.parent.report = r }
                }
            default: break
            }
        }

        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            if action.navigationType == .linkActivated, let url = action.request.url {
                if url.fragment != nil && url.path == webView.url?.path { decisionHandler(.allow); return }
                if url.scheme == "https" { NSWorkspace.shared.open(url) }
                decisionHandler(.cancel); return
            }
            decisionHandler(.allow)
        }
    }
}
