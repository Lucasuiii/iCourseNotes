import SwiftUI
import WebKit

struct SQTranscript: NSViewRepresentable {
    let turns: [SQTurn]
    let busy: Bool
    var reveal: SQSource? = nil
    let action: (String, UUID, String) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(self) }
    func makeNSView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.userContentController.add(context.coordinator, name: "chat")
        let view = WKWebView(frame: .zero, configuration: config)
        view.navigationDelegate = context.coordinator
        view.setValue(false, forKey: "drawsBackground")
        if let dir = Bundle.main.resourceURL?.appending(path: "web") {
            view.loadFileURL(dir.appending(path: "chat.html"), allowingReadAccessTo: dir)
        }
        return view
    }

    func updateNSView(_ view: WKWebView, context: Context) {
        context.coordinator.parent = self
        context.coordinator.render(view)
    }
    static func dismantleNSView(_ view: WKWebView, coordinator: Coordinator) {
        view.configuration.userContentController.removeScriptMessageHandler(forName: "chat")
    }

    @MainActor final class Coordinator: NSObject, WKNavigationDelegate, WKScriptMessageHandler {
        var parent: SQTranscript
        var ready = false
        private var lastTurns: [SQTurn]?
        private var lastReveal: UUID?
        private var lastBusy = false
        init(_ parent: SQTranscript) { self.parent = parent }
        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            lastTurns = nil
            ready = true
            render(webView)
        }
        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            decisionHandler(!ready && action.request.url?.isFileURL == true ? .allow : .cancel)
        }
        func render(_ view: WKWebView) {
            guard ready else { return }
            if let target = parent.reveal, let reply = target.replyID, lastReveal != target.id {
                lastReveal = target.id
                view.callAsyncJavaScript("window.revealReply(id, block)",
                                         arguments: ["id": reply.uuidString, "block": target.replyBlock ?? -1],
                                         in: nil, in: .page, completionHandler: nil)
            }
            let turns = parent.turns
            let data: Data
            if let old = lastTurns, let tail = turns.last, old.count == turns.count,
               old.last?.id == tail.id, old.dropLast().elementsEqual(turns.dropLast()) {
                guard parent.busy != lastBusy || old.last != tail,
                      let encoded = try? JSONEncoder().encode(tail) else { return }
                data = encoded
            } else {
                guard lastTurns != turns || parent.busy != lastBusy,
                      let encoded = try? JSONEncoder().encode(turns) else { return }
                data = encoded
            }
            lastTurns = parent.turns
            lastBusy = parent.busy
            view.callAsyncJavaScript("window.update(turns, busy)",
                                     arguments: ["turns": String(decoding: data, as: UTF8.self), "busy": parent.busy],
                                     in: nil, in: .page, completionHandler: nil)
        }
        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
            guard message.frameInfo.isMainFrame, let body = message.body as? [String: String],
                  let id = UUID(uuidString: body["id"] ?? ""), let action = body["action"] else { return }
            parent.action(action, id, body["value"] ?? "")
        }
    }
}
