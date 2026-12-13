import SwiftUI

/// Keep clicks, the hold affordance and native dragging on the same mouse stream.
struct CourseDragHandle: NSViewRepresentable {
    let key: String
    let title: String
    let click: () -> Void
    let lift: (Bool) -> Void
    let indicate: (Bool?) -> Void
    let insert: (String, Bool) -> Bool

    func makeNSView(context: Context) -> Handle { Handle(self) }
    func updateNSView(_ view: Handle, context: Context) { view.row = self }

    final class Handle: NSView, NSDraggingSource {
        private static let type = NSPasteboard.PasteboardType("org.icoursenotes.course-order")
        var row: CourseDragHandle
        private var press: NSPoint?
        private var lifted = false
        private var timer: Timer?

        init(_ row: CourseDragHandle) {
            self.row = row
            super.init(frame: .zero)
            registerForDraggedTypes([Self.type])
        }
        required init?(coder: NSCoder) { nil }

        override func hitTest(_ point: NSPoint) -> NSView? {
            // Let the underlying SwiftUI button handle secondary clicks and its menu.
            if let event = NSApp.currentEvent,
               event.type == .rightMouseDown || event.modifierFlags.contains(.control) { return nil }
            return super.hitTest(point)
        }

        override func mouseDown(with event: NSEvent) {
            press = event.locationInWindow
            timer?.invalidate()
            timer = Timer.scheduledTimer(withTimeInterval: 0.4, repeats: false) { [weak self] _ in
                MainActor.assumeIsolated {
                    guard let self, self.press != nil, self.window?.isKeyWindow == true,
                          NSEvent.pressedMouseButtons & 1 != 0 else { return }
                    self.lifted = true
                    self.row.lift(true)
                }
            }
        }

        private func resetPress() {
            timer?.invalidate()
            press = nil
            if lifted { row.lift(false) }
            lifted = false
        }

        override func mouseUp(with event: NSEvent) {
            let click = press != nil && !lifted && bounds.contains(convert(event.locationInWindow, from: nil))
            resetPress()
            if click { row.click() }
        }

        override func mouseDragged(with event: NSEvent) {
            guard let start = press else { return }
            let p = event.locationInWindow
            guard lifted || hypot(p.x - start.x, p.y - start.y) >= 5 else { return }
            resetPress()
            let data = NSPasteboardItem()
            data.setString("move", forType: Self.type)
            let item = NSDraggingItem(pasteboardWriter: data)
            let image = ImageRenderer(content: Text(row.title).font(.system(size: 13, weight: .medium))
                .lineLimit(1).padding(.horizontal, 10).frame(width: bounds.width, height: bounds.height)
                .background(AppTheme.sidebarBackground, in: RoundedRectangle(cornerRadius: 7)))
            image.scale = window?.backingScaleFactor ?? 2
            item.setDraggingFrame(bounds, contents: image.nsImage)
            beginDraggingSession(with: [item], event: event, source: self)
        }

        func draggingSession(_ session: NSDraggingSession, sourceOperationMaskFor context: NSDraggingContext) -> NSDragOperation {
            context == .withinApplication ? .move : []
        }

        private func before(_ sender: NSDraggingInfo) -> Bool {
            let point = convert(sender.draggingLocation, from: nil)
            return isFlipped ? point.y < bounds.midY : point.y > bounds.midY
        }

        override func draggingEntered(_ sender: NSDraggingInfo) -> NSDragOperation {
            draggingUpdated(sender)
        }

        override func draggingUpdated(_ sender: NSDraggingInfo) -> NSDragOperation {
            guard let source = sender.draggingSource as? Handle, source !== self,
                  source.window === window else { return [] }
            row.indicate(before(sender))
            return .move
        }

        override func draggingExited(_ sender: NSDraggingInfo?) { row.indicate(nil) }
        override func draggingEnded(_ sender: NSDraggingInfo) { row.indicate(nil) }

        override func performDragOperation(_ sender: NSDraggingInfo) -> Bool {
            row.indicate(nil)
            guard let source = sender.draggingSource as? Handle, source.window === window else { return false }
            return row.insert(source.row.key, before(sender))
        }
    }
}
