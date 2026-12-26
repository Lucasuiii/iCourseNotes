import SwiftUI

struct AccountFeaturesCard: View {
    let session: ReaderScrollSession?
    let bridge: Bridge?
    @AppStorage(NativeReaderScroll.preferenceKey) private var nativeScroll = NativeReaderScroll.defaultEnabled
    @State private var lowMemory = LocalAccount.current.defaults.bool(forKey: "qwenLowMemory")
    @State private var switching = false
    @State private var message: String?

    private var supportsEightLanes: Bool {
        guard let bridge, let helper = try? bridge.helper("local_history/providers.py") else { return false }
        return FileManager.default.fileExists(atPath: helper.path)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label("功能", systemImage: "switch.2").font(.headline)
                Spacer()
                if switching { ProgressView().controlSize(.small) }
            }
            if session != nil {
                Divider()
                HStack(alignment: .center, spacing: 16) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("原生滚动")
                            .fontWeight(.medium)
                        Text("默认开启，由 macOS 负责滚动。阅读长文时可能占用更多内存，关闭后使用 WebKit。切换时会重新加载笔记并恢复阅读位置。")
                            .font(.callout).foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 12)
                    Toggle("原生滚动", isOn: Binding(get: { nativeScroll }, set: changeMode))
                        .labelsHidden()
                        .toggleStyle(.switch)
                        .accessibilityLabel("原生滚动")
                        .disabled(switching)
                }
            }
            if bridge != nil {
                Divider()
                if supportsEightLanes {
                    HStack(alignment: .center, spacing: 16) {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("本机语音识别 · 双路省内存")
                                .fontWeight(.medium)
                            Text("开启后 Qwen BF16 最多并行解码两个片段以节省内存；关闭时默认最多并行八个片段。暂停的任务继续沿用原模式。")
                                .font(.callout).foregroundStyle(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        Spacer(minLength: 12)
                        Toggle("本机语音识别 · 双路省内存", isOn: Binding(get: { lowMemory }, set: { value in
                            lowMemory = value
                            LocalAccount.current.defaults.set(value, forKey: "qwenLowMemory")
                        }))
                            .labelsHidden()
                            .toggleStyle(.switch)
                            .accessibilityLabel("本机语音识别 · 双路省内存")
                    }
                } else {
                    Text("当前项目使用 Qwen 双路。更新项目后端后可选择八路。")
                        .font(.callout).foregroundStyle(.secondary)
                }
            }
            if let message {
                Text(message)
                    .font(.callout).foregroundStyle(.orange)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .onAppear {
            lowMemory = LocalAccount.current.defaults.bool(forKey: "qwenLowMemory")
        }
    }

    private func changeMode(_ native: Bool) {
        guard let session, !switching, native != nativeScroll else { return }
        switching = true
        message = nil
        Task { @MainActor in
            defer { switching = false }
            if await session.prepareSwitch() {
                nativeScroll = native
            } else {
                message = "请等笔记加载完成，保存批注并关闭弹窗或批注汇总后再切换。"
            }
        }
    }
}
