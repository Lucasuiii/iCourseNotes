import SwiftUI

struct ModelSetup: View {
    let installer: ModelInstaller
    let bridge: Bridge
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Image(systemName: "waveform").font(.title).foregroundStyle(.tint)
                VStack(alignment: .leading, spacing: 3) {
                    Text("Qwen3-ASR 1.7B").font(.headline)
                    Text("Apple Silicon · MLX bf16 · 4.08 GB").foregroundStyle(.secondary).font(.callout)
                }
                Spacer()
                if installer.ready { Image(systemName: "checkmark.circle.fill").foregroundStyle(.green).font(.title2) }
            }
            if installer.running {
                if installer.downloading {
                    ProgressView(value: installer.progress)
                    HStack {
                        Text(installer.status)
                        Spacer()
                        Text(installer.speed)
                        Text(installer.progress, format: .percent.precision(.fractionLength(1))).bold()
                    }.monospacedDigit().font(.callout)
                } else {
                    HStack { ProgressView().controlSize(.small); Text(installer.status) }
                }
                Button("暂停") { installer.pause() }
            } else {
                Text(installer.status).foregroundStyle(installer.ready ? Color.green : Color.secondary)
                if !installer.ready && installer.progress > 0 {
                    HStack {
                        ProgressView(value: installer.progress)
                        Text(installer.progress, format: .percent.precision(.fractionLength(1))).monospacedDigit()
                    }
                }
                HStack {
                    if !installer.ready {
                        Button(installer.progress > 0 ? "继续下载" : "下载语音模型") {
                            installer.inspect(bridge, download: true)
                        }.buttonStyle(.borderedProminent)
                    }
                    Button("选择已有模型…") { installer.select(bridge) }
                    if installer.ready { Button("重新校验") { installer.inspect(bridge) } }
                }
            }
            Divider()
            Text(installer.path.path).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
            Text("模型从 Hugging Face 下载，支持断点续传。识别在本机运行，生成笔记会使用你选择的 AI 服务。")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
    }
}
