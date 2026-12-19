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
    var annotationId: String? = nil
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
    let summaryToggleSignal: Int
    let visibilityToggleSignal: Int
    let hideHandouts: Bool
    let openHandout: (Int, Int) -> Void
    let annotationsJSON: String
    let annotationsVersion: Int
    let relatedLookupResponse: RelatedLookupResponse?
    let summaryCourseHint: String?
    let neighbors: ReaderNeighbors
    @Binding var report: RenderReport
    let onNavigate: (ReaderDirection) -> Void
    let onTocDrawerChange: (Bool, Bool) -> Void
    let onAnnotationUpsert: ([String: Any]) -> Void
    let onAnnotationDelete: (String) -> Void
    let onOpenAnnotationTarget: (String, String, String, String?, String?, ReaderPosition?) -> Void
    let onLookupRelated: (RelatedLookupRequest) -> Void
    let onOpenRelatedTarget: (String, String?, String?, ReaderPosition?) -> Void
    let onSummaryViewChange: (Bool) -> Void
    let onAnnotationsVisibilityChange: (Bool) -> Void
    let onExportAnnotationSummary: (String, String, String) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeNSView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.userContentController.add(context.coordinator, name: "ics")
        config.websiteDataStore = .nonPersistent()
        let web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = context.coordinator
        web.setValue(false, forKey: "drawsBackground")
        if let dir = Bundle.main.resourceURL?.appending(path: "web") {
            web.loadFileURL(dir.appending(path: "reader.html"), allowingReadAccessTo: dir)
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
        var hiddenHandouts: Bool?
        var lastTocToggleSignal: Int = 0
        var lastSummaryToggleSignal: Int = 0
        var lastVisibilityToggleSignal: Int = 0
        var shownAnnotationsVersion: Int?
        var shownRelatedToken: UUID?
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
                case 46 where !event.isARepeat:
                    web.evaluateJavaScript("ICSApp.toggleAnnotationsVisible()")
                    return nil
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
            if parent.hideHandouts != hiddenHandouts {
                hiddenHandouts = parent.hideHandouts
                web.evaluateJavaScript("document.documentElement.classList.toggle('hide-handouts', \(parent.hideHandouts))")
            }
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
            if parent.visibilityToggleSignal != lastVisibilityToggleSignal {
                lastVisibilityToggleSignal = parent.visibilityToggleSignal
                web.evaluateJavaScript("ICSApp.toggleAnnotationsVisible()")
            }
            let noteChanged = parent.noteID != shownNoteID || parent.payloadVersion != shownPayloadVersion
            let request = parent.request.flatMap { $0.noteID == parent.noteID && $0.id != shownRequest ? $0 : nil }
            if noteChanged {
                previousNoteID = shownNoteID
                shownNoteID = parent.noteID
                shownPayloadVersion = parent.payloadVersion
                shownAnnotationsVersion = parent.annotationsVersion
                if let id = parent.noteID, let data = parent.payload,
                   let json = String(data: data, encoding: .utf8) {
                    let location = ReaderPosition.load(id, key: parent.positionKey)
                    if let request { shownRequest = request.id }
                    shownRelatedToken = parent.relatedLookupResponse?.token
                    web.evaluateJavaScript("ICSApp.load(\(json), {readerID:\(encode(id)), position:\(encode(location)), request:\(encode(request)), allAnnotations:\(parent.annotationsJSON), relatedLookup:true})")
                } else {
                    web.evaluateJavaScript("ICSApp.clear()")
                }
            } else {
                if parent.annotationsVersion != shownAnnotationsVersion {
                    shownAnnotationsVersion = parent.annotationsVersion
                    web.evaluateJavaScript("ICSApp.setAnnotations(\(parent.annotationsJSON))")
                }
                if let resp = parent.relatedLookupResponse, resp.token != shownRelatedToken {
                    shownRelatedToken = resp.token
                    web.evaluateJavaScript("ICSApp.receiveRelatedResults(\(encode(resp)))")
                }
                if let request, parent.payload != nil {
                    shownRequest = request.id
                    web.evaluateJavaScript("ICSApp.openLocation(\(encode(request)))")
                }
            }
            if parent.summaryToggleSignal != lastSummaryToggleSignal {
                lastSummaryToggleSignal = parent.summaryToggleSignal
                let hint = parent.summaryCourseHint ?? "ALL"
                web.evaluateJavaScript("ICSApp.toggleAnnotationsSummary(\(parent.annotationsJSON), {course:\(encode(hint))})")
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
            case "handout":
                if let index = body["index"] as? Int, let page = body["page"] as? Int,
                   let id = body["readerID"] as? String, id == parent.noteID { parent.openHandout(index, page) }
            case "ready":
                hiddenHandouts = nil
                ready = true; shownPayloadVersion = nil; shownNoteID = nil; shownRequest = nil
                shownScale = nil; shownAccent = nil; shownNeighbors = nil; shownAnnotationsVersion = nil
                shownRelatedToken = nil
                lastTocToggleSignal = parent.tocToggleSignal
                lastSummaryToggleSignal = parent.summaryToggleSignal
                lastVisibilityToggleSignal = parent.visibilityToggleSignal
                apply()
            case "annotationUpsert":
                if let item = body["item"] as? [String: Any] {
                    DispatchQueue.main.async { self.parent.onAnnotationUpsert(item) }
                }
            case "annotationDelete":
                if let id = body["id"] as? String {
                    DispatchQueue.main.async { self.parent.onAnnotationDelete(id) }
                }
            case "openAnnotationTarget":
                let annId = body["annotationId"] as? String ?? ""
                let lkey = body["lectureKey"] as? String ?? ""
                let nid = body["noteId"] as? String ?? ""
                let heading = body["heading"] as? String
                let quote = body["quote"] as? String
                let retPos = Self.parsePosition(body["returnPosition"])
                DispatchQueue.main.async {
                    self.parent.onOpenAnnotationTarget(annId, lkey, nid, heading, quote, retPos)
                }
            case "lookupRelated":
                guard let reqId = body["requestId"] as? String,
                      reqId.range(of: #"^[A-Za-z0-9_-]{1,64}$"#, options: .regularExpression) != nil,
                      let rawQuery = body["query"] as? String,
                      let sourceNoteId = body["sourceNoteId"] as? String,
                      sourceNoteId == self.shownNoteID,
                      let scope = body["scope"] as? String,
                      scope == "course" || scope == "all" else { return }
                let query = String(rawQuery.trimmingCharacters(in: .whitespacesAndNewlines).prefix(400))
                guard !query.isEmpty else { return }
                let req = RelatedLookupRequest(
                    requestId: reqId,
                    query: query,
                    sourceNoteId: sourceNoteId,
                    sourceLectureKey: String((body["sourceLectureKey"] as? String ?? "").prefix(120)),
                    sourceHeading: String((body["sourceHeading"] as? String ?? "").prefix(300)),
                    sourceQuote: String((body["sourceQuote"] as? String ?? "").prefix(600)),
                    scope: scope,
                    beforeOnly: body["beforeOnly"] as? Bool ?? false,
                    annotationIds: Array((body["annotationIds"] as? [String] ?? []).prefix(3)),
                    annotationsOnly: body["annotationsOnly"] as? Bool ?? false
                )
                DispatchQueue.main.async {
                    self.parent.onLookupRelated(req)
                }
            case "openRelatedTarget":
                guard let noteId = body["noteId"] as? String,
                      !noteId.isEmpty, noteId.count <= 128 else { return }
                let heading = (body["heading"] as? String).map { String($0.prefix(300)) }
                let anchor = ((body["anchor"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? (body["query"] as? String))
                    .map { String($0.prefix(300)) }
                let retPos = Self.parsePosition(body["returnPosition"])
                DispatchQueue.main.async {
                    self.parent.onOpenRelatedTarget(noteId, heading, anchor, retPos)
                }
            case "summaryViewChanged":
                let open = body["open"] as? Bool ?? false
                DispatchQueue.main.async { self.parent.onSummaryViewChange(open) }
            case "annotationsVisibility":
                let hidden = body["hidden"] as? Bool ?? false
                DispatchQueue.main.async { self.parent.onAnnotationsVisibilityChange(hidden) }
            case "exportAnnotationSummary":
                let format = body["format"] as? String ?? "markdown"
                let title = body["title"] as? String ?? "课程标记与疑点汇总"
                let rawItems = body["items"] ?? []
                if let data = try? JSONSerialization.data(withJSONObject: rawItems),
                   let json = String(data: data, encoding: .utf8) {
                    DispatchQueue.main.async { self.parent.onExportAnnotationSummary(format, title, json) }
                }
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
                   let position = Self.parsePosition(body["position"]) {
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

        private static func parsePosition(_ raw: Any?) -> ReaderPosition? {
            guard let raw, let data = try? JSONSerialization.data(withJSONObject: raw),
                  let position = try? JSONDecoder().decode(ReaderPosition.self, from: data),
                  position.heading.count <= 500, position.offset.isFinite,
                  (0...1).contains(position.fraction) else { return nil }
            return position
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
