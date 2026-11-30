import SwiftUI
import WebKit

struct RenderReport: Equatable { var katex = 0; var katexErrors = 0; var figures = 0; var unformattedMath = false }

enum ReaderDirection: String { case previous, next }

struct ReaderNeighbors: Encodable, Equatable {
    var previous: String?
    var next: String?
}

/// Renders notes with the production render.js pipeline (marked → DOMPurify → KaTeX)
/// from vendored, offline copies. Nothing is loaded from the network.
struct NoteWebView: NSViewRepresentable {
    let payload: Data?
    let scale: Double
    let neighbors: ReaderNeighbors
    @Binding var report: RenderReport
    let onNavigate: (ReaderDirection) -> Void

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
        var shownPayload: Data?
        var shownScale: Double?
        var shownNeighbors: ReaderNeighbors?
        private var keyboardMonitor: Any?

        init(_ parent: NoteWebView) { self.parent = parent }

        func installKeyboardMonitor() {
            // WebKit handles shortcuts while it has focus. This also works after clicking a lecture in the list.
            keyboardMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] event in
                guard let self, let web = self.web, let window = web.window, event.window === window,
                      window.isKeyWindow, window.attachedSheet == nil, NSApp.modalWindow == nil,
                      self.parent.payload != nil,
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
            if parent.scale != shownScale {
                shownScale = parent.scale
                web.evaluateJavaScript("ICSApp.setScale(\(parent.scale))")
            }
            let noteChanged = parent.payload != shownPayload
            if noteChanged {
                shownPayload = parent.payload
                if let data = parent.payload, let json = String(data: data, encoding: .utf8) {
                    web.evaluateJavaScript("ICSApp.load(\(json))")
                } else {
                    web.evaluateJavaScript("ICSApp.clear()")
                }
            }
            if noteChanged || parent.neighbors != shownNeighbors {
                shownNeighbors = parent.neighbors
                if let data = try? JSONEncoder().encode(parent.neighbors), let json = String(data: data, encoding: .utf8) {
                    web.evaluateJavaScript("ICSApp.setNeighbors(\(json))")
                }
            }
        }

        func userContentController(_ c: WKUserContentController, didReceive message: WKScriptMessage) {
            guard let body = message.body as? [String: Any] else { return }
            switch body["type"] as? String {
            case "ready":
                ready = true; shownPayload = nil; shownScale = nil; shownNeighbors = nil; apply()
            case "navigate":
                if let raw = body["direction"] as? String, let direction = ReaderDirection(rawValue: raw) {
                    parent.onNavigate(direction)
                }
            case "rendered":
                let r = RenderReport(katex: body["katex"] as? Int ?? 0, katexErrors: body["katexErrors"] as? Int ?? 0,
                                     figures: body["figures"] as? Int ?? 0,
                                     unformattedMath: body["unformattedMath"] as? Bool ?? false)
                DispatchQueue.main.async { self.parent.report = r }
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
