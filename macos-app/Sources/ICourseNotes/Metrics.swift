import Charts
import SwiftUI

enum TrendRange: Int, CaseIterable, Identifiable {
    case five = 5, fifteen = 15, hour = 60
    var id: Int { rawValue }
    var label: String { self == .hour ? "1 小时" : "\(rawValue) 分钟" }
}

// MARK: - hardware

struct HardwareStrip: View {
    let macmon: Macmon
    var body: some View {
        let s = macmon.latest
        let recent = Array(macmon.samples.suffix(90))
        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 12), count: 5), spacing: 12) {
            MetricTile(icon: "cpu", title: "GPU 活跃", value: s.map { String(format: "%.0f", $0.gpuPercent) }, unit: "%",
                       detail: s?.gpuMHz.map { String(format: "%.0f MHz", $0) }, tint: .blue,
                       spark: recent.map(\.gpuPercent), sparkMax: 100)
            MetricTile(icon: "bolt.fill", title: "系统功耗", value: s.map { String(format: "%.1f", $0.systemWatts) }, unit: "W",
                       detail: s.map { String(format: "CPU %.1f W · ANE %.1f W", $0.cpuWatts, $0.aneWatts) }, tint: .orange,
                       spark: recent.map(\.systemWatts))
            MetricTile(icon: "square.stack.3d.up.fill", title: "GPU 功耗", value: s.map { String(format: "%.1f", $0.gpuWatts) }, unit: "W",
                       detail: s.map { $0.systemWatts > 0 ? String(format: "占系统 %.0f%%", $0.gpuWatts / $0.systemWatts * 100) : "—" },
                       tint: .pink, spark: recent.map(\.gpuWatts))
            MemoryTile(sample: s)
            MetricTile(icon: "thermometer.medium", title: "温度", value: s?.gpuTemp.map { String(format: "%.0f", $0) }, unit: "°C",
                       detail: s?.cpuTemp.map { String(format: "CPU %.0f °C", $0) }, tint: .teal,
                       spark: recent.compactMap(\.gpuTemp))
        }
    }
}

struct MetricTile: View {
    let icon: String
    let title: String
    let value: String?
    let unit: String
    var detail: String?
    let tint: Color
    var spark: [Double] = []
    var sparkMax: Double? = nil

    var body: some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 6) {
                Label(title, systemImage: icon).font(.caption.weight(.medium)).foregroundStyle(.secondary)
                    .labelStyle(TintedIconLabel(tint: tint))
                HStack(alignment: .firstTextBaseline, spacing: 3) {
                    Text(value ?? "—").font(.system(size: 28, weight: .semibold, design: .rounded)).monospacedDigit()
                        .contentTransition(.numericText())
                    Text(unit).font(.callout.weight(.medium)).foregroundStyle(.secondary)
                }
                Sparkline(values: spark, max: sparkMax, tint: tint).frame(height: 22)
                Text(detail ?? " ").font(.caption2).foregroundStyle(.tertiary).lineLimit(1)
            }
        }
    }
}

struct MemoryTile: View {
    let sample: HardwareSample?
    var body: some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 6) {
                Label("内存", systemImage: "memorychip").font(.caption.weight(.medium)).foregroundStyle(.secondary)
                    .labelStyle(TintedIconLabel(tint: .purple))
                HStack(alignment: .firstTextBaseline, spacing: 3) {
                    Text(sample.map { String(format: "%.1f", $0.ramGib) } ?? "—")
                        .font(.system(size: 28, weight: .semibold, design: .rounded)).monospacedDigit()
                    Text(sample.map { String(format: "/ %.0f GB", $0.ramTotalGib) } ?? "GB").font(.callout.weight(.medium)).foregroundStyle(.secondary)
                }
                let ratio = sample.map { $0.ramTotalGib > 0 ? $0.ramGib / $0.ramTotalGib : 0 } ?? 0
                GeometryReader { g in
                    ZStack(alignment: .leading) {
                        Capsule().fill(.quaternary)
                        Capsule().fill(LinearGradient(colors: [.purple.opacity(0.7), ratio > 0.85 ? .red : .purple], startPoint: .leading, endPoint: .trailing))
                            .frame(width: g.size.width * ratio)
                    }
                }
                .frame(height: 8).padding(.vertical, 7)
                Text(sample.map { String(format: "Swap %.2f GB", $0.swapGib) } ?? " ").font(.caption2).foregroundStyle(.tertiary)
            }
        }
    }
}

struct TintedIconLabel: LabelStyle {
    let tint: Color
    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: 5) { configuration.icon.foregroundStyle(tint); configuration.title }
    }
}

struct Sparkline: View {
    let values: [Double]
    var max: Double?
    let tint: Color

    var body: some View {
        Canvas { context, size in
            guard values.count >= 2, size.width > 0, size.height > 0 else { return }
            let upper = Swift.max(max ?? ((values.max() ?? 1) * 1.1), 1e-6)
            let stepX = size.width / CGFloat(values.count - 1)
            let insetY: CGFloat = 1
            let usableH = Swift.max(1, size.height - insetY * 2)

            var line = Path()
            for (i, v) in values.enumerated() {
                let x = CGFloat(i) * stepX
                let ratio = CGFloat(Swift.min(1, Swift.max(0, v / upper)))
                let y = size.height - insetY - ratio * usableH
                let pt = CGPoint(x: x, y: y)
                if i == 0 { line.move(to: pt) } else { line.addLine(to: pt) }
            }

            var area = line
            area.addLine(to: CGPoint(x: size.width, y: size.height))
            area.addLine(to: CGPoint(x: 0, y: size.height))
            area.closeSubpath()

            context.fill(area, with: .linearGradient(
                Gradient(colors: [tint.opacity(0.35), tint.opacity(0.02)]),
                startPoint: .zero,
                endPoint: CGPoint(x: 0, y: size.height)
            ))
            context.stroke(line, with: .color(tint), style: StrokeStyle(lineWidth: 1.4, lineCap: .round, lineJoin: .round))
        }
    }
}

private struct TrendPoint: Identifiable {
    let id: Int
    let time: Date
    let primary: Double
    let secondary: Double?
}

struct TrendChart: View {
    let title: String
    let unit: String
    let points: [HardwareSample]
    let value: KeyPath<HardwareSample, Double>
    let color: Color
    var domain: ClosedRange<Double>? = nil
    var secondary: KeyPath<HardwareSample, Double>? = nil
    var secondaryLabel: String = ""
    var start: Date = .distantPast

    var body: some View {
        let stats = summaryStats
        let plotted = downsampledPoints
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 10) {
                Text(title).font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                if let mean = stats.mean { Text(String(format: "均值 %.1f %@", mean, unit)).font(.caption2).foregroundStyle(.tertiary) }
                if secondary != nil {
                    Spacer()
                    HStack(spacing: 4) { Capsule().fill(Color.pink).frame(width: 10, height: 3); Text(secondaryLabel).font(.caption2).foregroundStyle(.secondary) }
                }
            }
            Chart {
                ForEach(plotted) { p in
                    AreaMark(x: .value("时间", p.time), y: .value(title, p.primary), series: .value("s", "a"))
                        .foregroundStyle(LinearGradient(colors: [color.opacity(0.28), color.opacity(0.0)], startPoint: .top, endPoint: .bottom))
                        .interpolationMethod(.monotone)
                    LineMark(x: .value("时间", p.time), y: .value(title, p.primary), series: .value("s", "a"))
                        .foregroundStyle(color).lineStyle(StrokeStyle(lineWidth: 1.6)).interpolationMethod(.monotone)
                    if let sec = p.secondary {
                        LineMark(x: .value("时间", p.time), y: .value(secondaryLabel, sec), series: .value("s", "b"))
                            .foregroundStyle(Color.pink.opacity(0.85)).lineStyle(StrokeStyle(lineWidth: 1.2, dash: [3, 2]))
                            .interpolationMethod(.monotone)
                    }
                }
            }
            .chartYScale(domain: domain ?? 0...Swift.max(1, stats.peak * 1.15))
            .chartXScale(domain: start...Date())
            .chartXAxis { AxisMarks(values: .automatic(desiredCount: 5)) { _ in AxisGridLine().foregroundStyle(.quaternary); AxisValueLabel(format: .dateTime.hour(.twoDigits(amPM: .omitted)).minute()) } }
            .chartYAxis { AxisMarks(position: .leading, values: .automatic(desiredCount: 4)) { _ in AxisGridLine().foregroundStyle(.quaternary); AxisValueLabel() } }
            .frame(height: 160)
        }
    }

    private var summaryStats: (mean: Double?, peak: Double) {
        guard !points.isEmpty else { return (nil, 1) }
        var sum = 0.0
        var peak = 1.0
        for p in points {
            let v = p[keyPath: value]
            sum += v
            if v > peak { peak = v }
        }
        return (sum / Double(points.count), peak)
    }

    /// Caps rendered spline points to ~140 buckets so 1-hour (3600s) charts stay smooth during ASR.
    private var downsampledPoints: [TrendPoint] {
        let maxBuckets = 140
        let count = points.count
        guard count > maxBuckets else {
            return points.enumerated().map { idx, p in
                TrendPoint(id: idx, time: p.time, primary: p[keyPath: value], secondary: secondary.map { p[keyPath: $0] })
            }
        }
        var out: [TrendPoint] = []
        out.reserveCapacity(maxBuckets)
        let bucketSize = Double(count) / Double(maxBuckets)
        for b in 0..<maxBuckets {
            let lo = Int(Double(b) * bucketSize)
            let hi = Swift.min(count, Swift.max(lo + 1, Int(Double(b + 1) * bucketSize)))
            var sumPrimary = 0.0
            var sumSecondary = 0.0
            let n = Double(hi - lo)
            for i in lo..<hi {
                let sample = points[i]
                sumPrimary += sample[keyPath: value]
                if let secondary { sumSecondary += sample[keyPath: secondary] }
            }
            let midTime = points[(lo + hi - 1) / 2].time
            out.append(TrendPoint(id: b, time: midTime, primary: sumPrimary / n,
                                  secondary: secondary != nil ? sumSecondary / n : nil))
        }
        return out
    }
}

// MARK: - lecture card

struct LectureRunCard: View {
    @Environment(AppModel.self) private var model
    let lecture: LectureRun
    let isCurrent: Bool
    let history: [PerfPoint]
    /// Inside the shared card of finished lectures: no own background, rows divided by the parent.
    var grouped = false

    static let steps: [(String, String)] = [("acquisition", "获取"), ("vad", "切分"), ("ppt", "课件"), ("asr", "识别"),
                                            ("summary", "摘要"), ("candidate_validation", "校验"), ("independent_review", "审核")]
    static let settled: Set<String> = ["completed", "completed_editorial", "complete", "delivered", "published",
                                      "superseded", "not_needed", "no_content", "transcript_ready"]
    private static let transcriptSteps = [("acquisition", "获取"), ("vad", "切分"), ("asr", "识别"), ("transcript_ready", "导出")]
    private static let geminiSteps = [("acquisition", "获取"), ("vad", "切分"), ("asr", "识别"), ("agy_summary", "成稿")]

    private var transcriptURL: URL? {
        guard lecture.status == "transcript_ready" || lecture.phase == "agy_summary",
              let output = lecture.output else { return nil }
        return URL(fileURLWithPath: output, isDirectory: true).appendingPathComponent("transcript.md")
    }

    private var isLegacyGeminiRun: Bool {
        lecture.phase == "agy_summary" || (lecture.transcriptOnly == true && lecture.agyModel != nil)
    }

    private var canOpenExternalNote: Bool {
        isLegacyGeminiRun && lecture.status == "completed"
    }

    private var geminiDisplayName: String? {
        guard let raw = lecture.agyModel else { return nil }
        return model.agy.label(raw)
    }

    private var subtitleText: String {
        var base = "\(lecture.date.map { shortDate($0) + " " + weekday($0) } ?? "") \(sessionLabel(lecture.title, date: lecture.date))"
            .trimmingCharacters(in: .whitespaces)
        if let geminiDisplayName {
            base = base.isEmpty ? geminiDisplayName : "\(base) · \(geminiDisplayName)"
        }
        return base
    }

    private func compactIconButton(systemImage: String, help: String, tint: Color? = nil, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: systemImage)
                .font(.system(size: 11.5, weight: .medium))
                .foregroundStyle(tint ?? Color.secondary)
                .frame(width: 26, height: 24)
                .background(AppTheme.paperBackground, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 6, style: .continuous).strokeBorder(AppTheme.cardBorder, lineWidth: 0.8))
        }
        .buttonStyle(.plain)
        .help(help)
    }

    @State private var expanded = false

    /// Finished lectures fold to one line; running, failed and waiting ones stay open.
    private var folded: Bool { !expanded && !isCurrent && Self.settled.contains(lecture.status) }

    var body: some View {
        if folded { compact } else { full }
    }

    private var compact: some View {
        HStack(spacing: 6) {
            compactDetails
            if let url = transcriptURL {
                HStack(spacing: 6) {
                    if canOpenExternalNote {
                        compactIconButton(systemImage: "book.pages", help: "打开笔记", tint: AppTheme.accent(for: model.accent)) {
                            Task { await model.openExternalSummary(subId: lecture.subId) }
                        }
                    }
                    compactIconButton(systemImage: "folder", help: "在访达显示转录") {
                        NSWorkspace.shared.activateFileViewerSelecting([url])
                    }
                }
                .padding(.trailing, 14)
            }
        }
        .background { if !grouped { RoundedRectangle(cornerRadius: 12, style: .continuous).fill(AppTheme.cardBackground) } }
    }

    private var compactDetails: some View {
        Button { withAnimation(.snappy) { expanded = true } } label: {
            HStack(spacing: 14) {
                Text(lecture.courseTitle ?? lecture.courseId).font(.body.weight(.medium))
                Text("\(lecture.date.map { shortDate($0) + " " + weekday($0) } ?? "") \(sessionLabel(lecture.title, date: lecture.date))")
                    .foregroundStyle(.secondary)
                Spacer()
                if let a = lecture.audioSeconds { Text(Labels.duration(a)).foregroundStyle(.secondary) }
                if let m = lecture.missingSeconds, m > 0 {
                    Label("缺口 \(Int(m)) 秒", systemImage: "exclamationmark.triangle").foregroundStyle(.orange)
                }
                if let c = lecture.dataCommit { Text("data \(c.prefix(7))").font(.caption.monospaced()).foregroundStyle(.secondary) }
                Text(Labels.status(lecture.publication?.status ?? lecture.status)).foregroundStyle(.secondary)
                Image(systemName: "chevron.down").font(.caption).foregroundStyle(.tertiary)
            }
            .font(.callout)
            .padding(.horizontal, 16).padding(.vertical, 11)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help("展开查看各阶段")
    }

    @ViewBuilder private var full: some View {
        if grouped {
            details.padding(16)
        } else {
            Card { details }
                .overlay(alignment: .leading) {
                    if isCurrent {
                        RoundedRectangle(cornerRadius: 2)
                            .fill(AppTheme.accent(for: model.accent))
                            .frame(width: 3)
                            .padding(.vertical, 14)
                    }
                }
        }
    }

    private var details: some View {
        Group {
            VStack(alignment: .leading, spacing: 12) {
                HStack(alignment: .firstTextBaseline) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(lecture.courseTitle ?? lecture.courseId).font(.headline)
                        if let state = lecture.handoutStatus {
                            Text(state == "failed" ? "自动润色未完成，原摘要已保留。可在「润色已有摘要」重试。" :
                                 state == "complete" ? "已添加讲义补充" : "正在润色讲义…")
                                .font(.caption).foregroundStyle(state == "failed" ? Color.orange : Color.secondary)
                            if state == "failed", let reason = lecture.handoutError, !reason.isEmpty {
                                Text(reason).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
                            }
                        }
                        Text(subtitleText)
                            .font(.callout).foregroundStyle(.secondary)
                    }
                    Spacer()
                    if let e = lecture.errorType ?? lecture.runtimeErrorType, ["failed", "publication_failed", "paused"].contains(lecture.status) {
                        Text(e).font(.caption.monospaced()).foregroundStyle(.secondary).padding(.trailing, 4)
                    }
                    StatusPill(status: lecture.status, label: lecture.phase == "agy_summary" && lecture.status == "running" ? "Antigravity 成稿中" : nil)
                    if expanded {
                        Button { withAnimation(.snappy) { expanded = false } } label: { Image(systemName: "chevron.up") }
                            .buttonStyle(.borderless).help("收起")
                    }
                }
                StageStepper(steps: isLegacyGeminiRun ? Self.geminiSteps :
                             lecture.transcriptOnly == true ? Self.transcriptSteps : Self.steps,
                             current: currentStep, status: lecture.status)
                if let progress = lecture.acquisitionProgress {
                    let active = lecture.workerAlive == true && ["running", "starting"].contains(lecture.status)
                    if active {
                        TimelineView(.periodic(from: .now, by: 1)) { context in
                            acquisitionProgressView(progress, active: true, now: context.date.timeIntervalSince1970)
                        }
                    } else {
                        acquisitionProgressView(progress, active: false, now: progress.updated)
                    }
                }
                if let why = lecture.failureExplanation {
                    Label(why, systemImage: "waveform.slash")
                        .font(.callout).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if showBlocks {
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Text("识别块").font(.caption.weight(.medium)).foregroundStyle(.secondary)
                            Spacer()
                            Text(blocksText).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                        }
                        ProgressView(value: lecture.fraction ?? 0)
                            .tint(Color.status(lecture.status, accent: AppTheme.accent(for: model.accent)))
                    }
                }
                HStack(spacing: 14) {
                    if let a = lecture.audioSeconds { Fact(icon: "waveform", text: "音频 \(Labels.duration(a))") }
                    if let m = lecture.missingSeconds, m > 0 { Fact(icon: "exclamationmark.triangle", text: "缺口 \(Int(m)) 秒") }
                    if let eta { Fact(icon: "timer", text: eta) }
                    if let t = lecture.checkpointTime, !Self.settled.contains(lecture.status) {
                        Fact(icon: "externaldrive", text: "检查点 \(relative(Date(timeIntervalSince1970: t)))")
                    }
                    if let c = lecture.dataCommit { Fact(icon: "arrow.up.doc", text: "data \(c.prefix(7))") }
                    if let p = lecture.publication?.status { Fact(icon: "paperplane", text: "发布 \(Labels.status(p))") }
                    Spacer(minLength: 8)
                    if let url = transcriptURL {
                        HStack(spacing: 8) {
                            Button {
                                NSWorkspace.shared.activateFileViewerSelecting([url])
                            } label: {
                                Label("在访达显示转录", systemImage: "folder")
                                    .font(.caption.weight(.medium))
                                    .padding(.horizontal, 10).padding(.vertical, 5)
                                    .foregroundStyle(.secondary)
                                    .background(AppTheme.paperBackground, in: RoundedRectangle(cornerRadius: 7, style: .continuous))
                                    .overlay(RoundedRectangle(cornerRadius: 7, style: .continuous).strokeBorder(AppTheme.cardBorder, lineWidth: 0.8))
                            }
                            .buttonStyle(.plain)
                            if canOpenExternalNote {
                                Button {
                                    Task { await model.openExternalSummary(subId: lecture.subId) }
                                } label: {
                                    Label("打开笔记", systemImage: "book.pages")
                                        .font(.caption.weight(.semibold))
                                        .padding(.horizontal, 10).padding(.vertical, 5)
                                        .foregroundStyle(AppTheme.accent(for: model.accent))
                                        .background(AppTheme.accentSoft(for: model.accent), in: RoundedRectangle(cornerRadius: 7, style: .continuous))
                                        .overlay(RoundedRectangle(cornerRadius: 7, style: .continuous).strokeBorder(AppTheme.accentBorder(for: model.accent), lineWidth: 0.8))
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }
                }
            }
        }
    }

    private func acquisitionProgressView(_ progress: AcquisitionProgress, active: Bool, now: Double) -> some View {
        let elapsed = (active ? now : progress.updated) - progress.started
        let idle = now - progress.updated
        return VStack(alignment: .leading, spacing: 4) {
            Label(active ? progress.title : "最后进展 · \(progress.title)", systemImage: "waveform")
                .font(.callout.weight(.medium))
            HStack(spacing: 12) {
                if active { Text("当前步骤 \(Labels.duration(max(0, elapsed)))") }
                if let bytes = progress.decodedBytes, bytes > 0 {
                    Text("已解码约 \(Labels.duration(bytes / 64_000)) 音频")
                }
                if active && idle >= 2 { Text("距上次进展 \(Labels.duration(idle))") }
            }
            .font(.caption.monospacedDigit()).foregroundStyle(.secondary)
        }
    }

    private var currentStep: Int {
        let stage = lecture.stage ?? lecture.phase ?? "acquisition"
        if isLegacyGeminiRun {
            if lecture.status == "completed" { return Self.geminiSteps.count }
            if lecture.phase == "agy_summary" || lecture.status == "transcript_ready" { return 3 }
            if stage == "asr_fallback" || stage == "gpu_wait" { return 2 }
            return Self.geminiSteps.firstIndex { $0.0 == stage } ?? 0
        }
        if lecture.transcriptOnly == true {
            if lecture.status == "transcript_ready" { return Self.transcriptSteps.count }
            if stage == "asr_fallback" || stage == "gpu_wait" { return 2 }
            return Self.transcriptSteps.firstIndex { $0.0 == stage } ?? 0
        }
        switch lecture.status {
        case "awaiting_content_review", "awaiting_review", "awaiting_publication": return 6
        case "completed", "completed_editorial", "delivered", "published", "publishing": return 7
        default: break
        }
        switch stage {
        case "starting", "authentication", "source_selection", "acquisition": return 0
        case "vad": return 1
        case "ppt": return 2
        case "gpu_wait", "asr", "asr_fallback": return 3
        case "summary": return 4
        case "candidate_validation", "complete", "content_validation": return 5
        case "independent_review": return 6
        default: return 0
        }
    }

    private var showBlocks: Bool { (lecture.plannedBlocks ?? 0) > 0 }
    private var blocksText: String {
        let s = Int(lecture.savedBlocks ?? 0), p = Int(lecture.plannedBlocks ?? 0)
        return "\(s) / \(p) 块" + (p > 0 ? String(format: " · %.0f%%", Double(s) / Double(p) * 100) : "")
    }

    /// ASR-only remaining time from the block rate of the last ~10 minutes.
    private var eta: String? {
        if let seconds = lecture.remaining, !isCurrent || history.count < 2 {
            return "识别剩余约 \(Labels.duration(seconds))"
        }
        guard isCurrent, lecture.stage == "asr", let planned = lecture.plannedBlocks, let saved = lecture.savedBlocks, planned > saved else { return nil }
        let pts = history.compactMap { p -> (Double, Double)? in
            guard let t = p.time, let b = p.savedBlocks else { return nil }; return (t, b)
        }.filter { $0.0 > max(lecture.attemptStarted ?? 0, Date().timeIntervalSince1970 - 900) }
        guard let first = pts.first, let last = pts.last, last.1 > first.1, last.0 > first.0 else { return nil }
        let rate = (last.1 - first.1) / (last.0 - first.0)
        return "识别剩余约 \(Labels.duration((planned - saved) / rate))"
    }
}

struct Fact: View {
    let icon: String
    let text: String
    var body: some View {
        Label(text, systemImage: icon).font(.caption).foregroundStyle(.secondary)
    }
}

struct StageStepper: View {
    @Environment(AppModel.self) private var model
    let steps: [(String, String)]
    let current: Int
    let status: String

    var body: some View {
        let accentColor = AppTheme.accent(for: model.accent)
        HStack(spacing: 0) {
            ForEach(Array(steps.enumerated()), id: \.offset) { i, step in
                let done = i < current
                let active = i == current
                VStack(spacing: 5) {
                    ZStack {
                        Circle().fill(done ? Color.secondary.opacity(0.55) : active ? Color.status(status, accent: accentColor) : Color.secondary.opacity(0.15))
                            .frame(width: 18, height: 18)
                        if done { Image(systemName: "checkmark").font(.system(size: 9, weight: .bold)).foregroundStyle(.white) }
                        else if active && status == "running" { Circle().fill(.white).frame(width: 6, height: 6) }
                        else if active && status == "paused" { Image(systemName: "pause.fill").font(.system(size: 7)).foregroundStyle(.white) }
                        else if active && status.contains("fail") { Image(systemName: "xmark").font(.system(size: 8, weight: .bold)).foregroundStyle(.white) }
                    }
                    Text(step.1)
                        .font(.caption2.weight(active ? .semibold : .regular))
                        .foregroundStyle(active ? .primary : .secondary)
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                }
                .frame(minWidth: 44)
                if i < steps.count - 1 {
                    Rectangle().fill(i < current ? Color.secondary.opacity(0.4) : Color.secondary.opacity(0.15))
                        .frame(height: 2).offset(y: -9)
                }
            }
        }
    }
}
