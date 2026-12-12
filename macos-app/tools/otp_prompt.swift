import AppKit
import Darwin

// Standalone so a running queue can request a fresh code even if the main window is closed.
var info = stat()
guard fstat(STDOUT_FILENO, &info) == 0, info.st_mode & S_IFMT == S_IFIFO else { exit(1) }
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let alert = NSAlert()
alert.messageText = "复旦 UIS 双重验证"
alert.informativeText = "请在验证器中查看当前的六位动态码。仅用于本次验证，不会保存。"
alert.icon = NSImage(systemSymbolName: "lock.shield.fill", accessibilityDescription: nil)
let field = NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 280, height: 34))
field.placeholderString = "六位动态码"
field.alignment = .center
field.font = .monospacedDigitSystemFont(ofSize: 18, weight: .medium)
alert.accessoryView = field
alert.addButton(withTitle: "验证")
alert.addButton(withTitle: "取消")
alert.window.title = "iCourseNotes"
alert.window.initialFirstResponder = field
let parent = getppid()
let expires = ProcessInfo.processInfo.systemUptime + 90
let watchdog = Timer(timeInterval: 0.5, repeats: true) { _ in
    if getppid() != parent || ProcessInfo.processInfo.systemUptime >= expires { app.abortModal() }
}
RunLoop.main.add(watchdog, forMode: .modalPanel)
app.activate(ignoringOtherApps: true)
while alert.runModal() == .alertFirstButtonReturn {
    let code = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
    field.stringValue = ""
    if code.utf8.count == 6 && code.utf8.allSatisfy({ (48...57).contains($0) }) {
        FileHandle.standardOutput.write(Data(code.utf8))
        exit(0)
    }
    alert.informativeText = "请输入六位数字，包括开头的 0。"
}
exit(1)
