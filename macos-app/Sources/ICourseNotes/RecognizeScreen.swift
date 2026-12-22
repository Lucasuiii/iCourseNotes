import SwiftUI

/// One page for recognition: check new playback, choose lectures, follow the queue.
/// Hardware monitoring appears only while a queue is actually recognising.
struct RecognizeScreen: View {
    @Environment(AppModel.self) private var model
    @State private var range: TrendRange = .fifteen
    @State private var choosingNote = false
    @State private var configuring: InventoryLecture?
    @State private var confirmStart = false
    @State private var pauseConfirm: (queue: QueueInfo, message: String)?
    @State private var reviewRetryConfirm: (queue: QueueInfo, only: String?, message: String)?
    @State private var choosingCourses = false
    @State private var showOverview = false
    @AppStorage("qwenLowMemory") private var qwenLowMemory = false
    @AppStorage("recognitionProvider") private var summaryProvider = SummaryProvider.deepSeek
    @AppStorage(AgyModel.key) private var variant = AgyModel.selection()
    private var legacyAgent: Bool { model.activeLibrary == nil && summaryProvider == .gemini }
    private var modelLabel: String {
        model.activeLibrary?.choice(.summary)?.name ?? (legacyAgent ? model.agy.label(variant) : "课程摘要")
    }
    private var selectedCount: Int { model.recognitionSelection.count }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                Text("识别").font(.system(size: 24, weight: .semibold))
                if let job = model.recognitionStore.polish {
                    HandoutActivityCard(job: job).id(ObjectIdentifier(job))
                }
                if let bridge = model.bridge, bridge.personal, !model.installer.ready {
                    ModelSetup(installer: model.installer, bridge: bridge)
                        .padding(18).background(.background, in: RoundedRectangle(cornerRadius: 14))
                }
                if let q = model.currentQueue, q.coordinatorAlive {
                    queueBlock(q)
                    scanBlock
                } else {
                    scanBlock
                    if let q = model.currentQueue { queueBlock(q) }
                }
                if let err = model.statusError {
                    HStack(spacing: 6) {
                        Label(err, systemImage: "exclamationmark.triangle")
                        FreshnessLabel(prefix: "· 显示的是", time: model.status?.time, staleAfter: 0)
                        Text("的状态")
                    }
                    .font(.caption).foregroundStyle(.orange)
                }
            }
            .padding(.horizontal, 32).padding(.vertical, 24)
            .frame(maxWidth: 880)
            .frame(maxWidth: .infinity)
        }
        .background(AppTheme.paperBackground)
        .task { await model.ensureActiveLibraryLoaded() }
        .sheet(isPresented: $choosingNote) { PolishNoteChooser { choosingNote = false } }
        .sheet(item: $configuring) { lecture in
            if let bridge = model.bridge {
                MaterialPanel(bridge: bridge, course: lecture.courseId, title: lecture.courseTitle + " · " + lecture.date,
                              automatic: { model.recognitionStore.handouts[lecture.subId] = $0 },
                              existing: model.recognitionStore.handouts[lecture.subId])
            }
        }
        .confirmationDialog("用 \(modelLabel) 处理 \(selectedCount) 堂？", isPresented: $confirmStart) {
            Button("开始识别") {
                let selectedModel = legacyAgent ? variant : nil
                Task { await model.startRecognition(agyModel: selectedModel) }
            }
            Button("取消", role: .cancel) {}
        } message: {
            let plans = model.recognitionSelection.compactMap { model.recognitionStore.handouts[$0] }
            if !plans.isEmpty {
                let names = Set(plans.map { plan in plan.api.map { "\($0.name) · \(plan.model)" } ?? model.agy.label(plan.model) })
                Text("其中 \(plans.count) 讲将额外发送摘要和所选资料给 \(names.sorted().joined(separator: "、")) 润色，补充仅存本机。")
            }
            if let library = model.activeLibrary {
                Text("将按任务使用 " + Set(AITask.allCases.filter { $0 != .handout }.compactMap { library.choice($0)?.name }).sorted().joined(separator: "、"))
            } else if legacyAgent {
                Text(model.personal ? "由 \(modelLabel) 生成笔记，完成后保存在个人工作区。" : "由 \(modelLabel) 写初稿，完成配图和理论复核后进入待审核。")
            } else {
                Text(model.personal ? "识别完成后可在个人笔记中阅读，课程和笔记不会同步到 GitHub。" : "按最新优先依次处理：获取音频 → 本机 Qwen 识别 → 课件 OCR、作业视觉、精选配图 → 摘要与理论复核。完成后停在待审核，不会自动推送或发邮件。")
            }
        }
        .confirmationDialog("现在暂停不太安全", isPresented: Binding(get: { pauseConfirm != nil }, set: { if !$0 { pauseConfirm = nil } }),
                            presenting: pauseConfirm) { c in
            Button("本堂完成后暂停") { Task { _ = await model.pause(c.queue, afterCurrent: true) } }
            Button("仍然立即暂停", role: .destructive) { Task { _ = await model.pause(c.queue, force: true) } }
            Button("取消", role: .cancel) {}
        } message: { c in Text(c.message) }
        .confirmationDialog("确认重新执行摘要审查", isPresented: Binding(get: { reviewRetryConfirm != nil }, set: { if !$0 { reviewRetryConfirm = nil } }),
                            presenting: reviewRetryConfirm) { c in
            Button("确认重试审查", role: .destructive) {
                Task { await model.resume(c.queue, retryFailed: true, only: c.only, confirmReviewRetry: true) }
            }
            Button("取消", role: .cancel) {}
        } message: { c in Text(c.message) }
    }

    // MARK: scan

    private var scanBlock: some View {
        let ready = model.courseSequence.sorted(model.inventory?.ready ?? []) { ("", $0.courseId, $0.courseTitle) }
        let selectable = ready.filter { $0.selectable == true }
        return VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .firstTextBaseline) {
                VStack(alignment: .leading, spacing: 4) {
                    Text("新回放").font(.system(size: 19, weight: .semibold, design: .serif))
                    Group {
                        if model.scanning, let s = model.scanStarted {
                            TimelineView(.periodic(from: s, by: 1)) { ctx in
                                Text("正在登录校园并核对课程的播放地址… \(Int(ctx.date.timeIntervalSince(s))) 秒")
                            }
                        } else if let t = model.inventory?.scannedAt {
                            HStack(spacing: 4) {
                                FreshnessLabel(prefix: model.inventory?.temporaryCourses == true ? "临时选课" : "上次检查", time: t, staleAfter: 24 * 3600)
                                if model.inventory != nil && ready.isEmpty { Text("· 没有新的可识别回放") }
                            }
                        } else {
                            Text(model.personal ? "选择本学期课程，检查回放后勾选要识别的课次" : "检查订阅课程是否有新的课堂回放")
                        }
                    }
                    .font(.callout).foregroundStyle(.secondary)
                }
                Spacer()
                Button("润色已有摘要…") { choosingNote = true }
                    .disabled(model.bridge == nil || model.recognitionStore.polish?.running == true)
                Button("本学期选课") { choosingCourses = true }
                    .disabled(model.scanning)
                    .sheet(isPresented: $choosingCourses) { TermCourseSheet() }
                Button { Task { await model.scan() } } label: {
                    Label(model.scanning ? "检查中" : "检查新回放", systemImage: "arrow.clockwise")
                }
                .controlSize(.large)
                .disabled(model.scanning)
            }

            if model.scanning && model.inventory == nil {
                ProgressView().frame(maxWidth: .infinity).padding(30)
            } else if model.inventory != nil {
                if !ready.isEmpty {
                    VStack(spacing: 0) {
                        ForEach(Array(ready.enumerated()), id: \.element.id) { i, l in
                            if i > 0 { Divider().padding(.leading, 64) }
                            ReadyRow(lecture: l, checked: model.selection.contains(l.subId), started: model.inventory?.started == true) { on in
                                if on { model.selection.insert(l.subId) } else {
                                    model.selection.remove(l.subId)
                                    model.recognitionStore.handouts[l.subId] = nil
                                }
                            }
                            if model.selection.contains(l.subId), l.selectable == true, model.inventory?.started != true {
                                HStack {
                                    Spacer()
                                    Button {
                                        configuring = l
                                    } label: {
                                        if let plan = model.recognitionStore.handouts[l.subId] {
                                            Label(plan.search == nil ? "已选 \(plan.pages.count) 页 · 识别后润色" : "AI 找页 · 识别后润色", systemImage: "checkmark.circle.fill")
                                        } else { Label("识别后润色…", systemImage: "book.pages") }
                                    }.buttonStyle(.borderless).disabled(model.starting)
                                }.padding(.trailing, 16).padding(.bottom, 8)
                            }
                        }
                    }
                    .background(AppTheme.cardBackground, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(AppTheme.cardBorder, lineWidth: 0.8))
                    if !selectable.isEmpty {
                        launchActionBar
                        if model.status?.workerActive == true {
                            Label("已有识别在运行，一次只加载一个模型；完成后再开始。", systemImage: "info.circle").font(.caption).foregroundStyle(.orange)
                        }
                    }
                }
                otherLectures
            }
        }
    }

    private var launchActionBar: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                Label(qwenLowMemory || model.inventory?.supportsEightLanes != true ? "Qwen · 双路" : "Qwen · 八路", systemImage: "waveform")
                Image(systemName: "arrow.right").foregroundStyle(.tertiary)
                Text(modelLabel)
                Spacer()
                startButton
            }
            Divider()
            HStack(spacing: 7) {
                Circle()
                    .fill(AppTheme.accent(for: model.accent))
                    .frame(width: 5, height: 5)
                    .accessibilityHidden(true)
                Text(model.personal ? "识别完成后保存在个人工作区" : legacyAgent
                     ? "执行转录、课件 OCR、作业读图、精选配图和理论复核。\(modelLabel) 写初稿，完成后进入待审核"
                     : "本机 Qwen BF16 识别 · 含课件 OCR、作业视觉、精选配图与理论复核 · 完成后停在待审核")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 12)
        .background(AppTheme.cardBackground, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(AppTheme.cardBorder, lineWidth: 0.8))
    }

    private var startButton: some View {
        Button { confirmStart = true } label: {
            HStack(spacing: 6) {
                if model.starting { ProgressView().controlSize(.small) }
                Text(model.starting ? "正在准备…" : "开始识别 \(selectedCount) 堂")
            }
            .padding(.horizontal, 6)
        }
        .buttonStyle(.borderedProminent).controlSize(.large)
        .disabled((model.personal && !model.installer.ready) || selectedCount == 0 || model.starting || model.status?.workerActive == true ||
                  model.currentQueue?.coordinatorAlive == true)
    }

    @ViewBuilder private var otherLectures: some View {
        let deferred = model.courseSequence.sorted(model.inventory?.deferred ?? []) { ("", $0.courseId, $0.courseTitle) }
        let courses = model.courseSequence.sorted(model.inventory?.courses ?? []) { ("", $0.courseId, $0.courseTitle) }
        if !deferred.isEmpty || !courses.isEmpty {
            DisclosureGroup(isExpanded: $showOverview) {
                VStack(alignment: .leading, spacing: 14) {
                    if !deferred.isEmpty {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("暂无播放地址").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                            ForEach(deferred) { l in
                                HStack {
                                    Text(shortDate(l.date)).monospacedDigit().frame(width: 64, alignment: .leading)
                                    Text(l.courseTitle)
                                    Text(sessionLabel(l.title, date: l.date)).foregroundStyle(.secondary)
                                    Spacer()
                                    Text("稍后再查").foregroundStyle(.tertiary)
                                }
                                .font(.callout)
                            }
                        }
                    }
                    ForEach(courses) { c in
                        VStack(alignment: .leading, spacing: 6) {
                            Text(c.courseTitle).font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                            ForEach(c.lectures.prefix(4)) { l in
                                HStack {
                                    Text(l.date.map(shortDate) ?? "").monospacedDigit().frame(width: 64, alignment: .leading)
                                    Text(sessionLabel(l.title, date: l.date)).foregroundStyle(.secondary)
                                    Spacer()
                                    Text(state(l)).foregroundStyle(state(l) == "已有笔记" ? Color.green : Color.secondary)
                                }
                                .font(.callout)
                            }
                        }
                    }
                }
                .padding(.top, 10)
            } label: {
                Text("本次课程概览").font(.callout).foregroundStyle(.secondary)
            }
        }
    }

    private func state(_ l: CourseLecture) -> String {
        if l.deleted == true { return "已删除" }
        if (model.inventory?.deferred ?? []).contains(where: { $0.subId == l.subId }) { return "暂无播放地址" }
        if l.hasSummary == true { return "已有笔记" }
        if l.localPending == true { return "本地处理中" }
        if l.localNotNeeded == true { return "无需处理" }
        if l.sessionSelected == false { return "课表排除" }
        if l.available == false { return "未开放" }
        return "可识别"
    }

    // MARK: queue

    @ViewBuilder private func queueBlock(_ q: QueueInfo) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .firstTextBaseline) {
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 10) {
                        Text(q.coordinatorAlive ? "正在识别" : "最近一次识别").font(.system(size: 19, weight: .semibold, design: .serif))
                        StatusPill(status: q.isRunning ? "running" : q.status, label: q.pauseRequested ? "将暂停" : nil)
                    }
                    Text("启动于 \(shortTime(q.startedDate))\(q.appManaged ? "" : " · 旧流程启动，仅查看")")
                        .font(.callout).foregroundStyle(.secondary)
                }
                Spacer()
                queueButtons(q)
            }
            if q.coordinatorAlive {
                VStack(alignment: .leading, spacing: 12) {
                    HardwareStrip(macmon: model.macmon)
                    trend
                }
            }
            let isCurrent = { (l: LectureRun) in l.subId == q.currentSubId && q.coordinatorAlive }
            let finished = q.lectures.filter { !isCurrent($0) && LectureRunCard.settled.contains($0.status) }
            // Lectures that still need attention or are running keep their own card, on top.
            ForEach(q.lectures.filter { l in !finished.contains { $0.subId == l.subId } }) { lecture in
                HStack {
                    if let start = lecture.attemptStarted, lecture.workerAlive == true {
                        TimelineView(.periodic(from: .now, by: 1)) { context in
                            Text("本次已用 " + Labels.duration(max(0, context.date.timeIntervalSince1970 - start)))
                                .foregroundStyle(.secondary).monospacedDigit()
                        }
                    }
                    if q.appManaged && !q.coordinatorAlive {
                        if lecture.status == "pending" && q.status == "paused" {
                            Button("优先处理") { Task { await model.editQueue(q, id: lecture.subId, action: "first") } }
                            Button("取消此课次") { Task { await model.editQueue(q, id: lecture.subId, action: "cancel") } }
                        } else if lecture.status == "failed" {
                            Button("仅重试本课次") {
                                Task {
                                    if let r = await model.resume(q, retryFailed: true, only: lecture.subId), r.needsConfirmation == true {
                                        reviewRetryConfirm = (q, lecture.subId, r.message ?? "")
                                    }
                                }
                            }
                        }
                    }
                }.font(.caption).controlSize(.small).disabled(model.busyAction != nil || model.status?.workerActive == true)
                LectureRunCard(lecture: lecture, isCurrent: isCurrent(lecture),
                               history: lecture.subId == q.currentSubId ? (model.status?.history ?? []) : [])
            }
            if !finished.isEmpty {
                Card(padding: 0) {
                    VStack(spacing: 0) {
                        ForEach(Array(finished.enumerated()), id: \.element.id) { i, lecture in
                            if i > 0 { Divider().padding(.leading, 16) }
                            LectureRunCard(lecture: lecture, isCurrent: false, history: [], grouped: true)
                        }
                    }
                }
            }
        }
    }

    @ViewBuilder private func queueButtons(_ q: QueueInfo) -> some View {
        HStack(spacing: 8) {
            if model.busyAction != nil { ProgressView().controlSize(.small) }
            if q.appManaged && q.coordinatorAlive && !q.pauseRequested {
                Button {
                    Task {
                        if let r = await model.pause(q), r.needsConfirmation == true { pauseConfirm = (q, r.message ?? "") }
                    }
                } label: { Label("暂停", systemImage: "pause.fill") }
                .help("保存检查点后停止；之后可以从断点续跑")
            }
            if q.canResume {
                Button { Task { await model.resume(q, retryFailed: false) } } label: {
                    Label(q.status == "not_started" ? "开始识别" : "继续", systemImage: "play.fill")
                }
                .buttonStyle(.borderedProminent)
                .disabled(model.status?.workerActive ?? false)
            }
            if q.canRetryFailed {
                Button {
                    Task {
                        if let r = await model.resume(q, retryFailed: true), r.needsConfirmation == true {
                            reviewRetryConfirm = (q, nil, r.message ?? "")
                        }
                    }
                } label: { Label("重试失败课次", systemImage: "arrow.counterclockwise") }
                    .disabled(model.status?.workerActive ?? false)
                    .help("复用已保存的识别块继续；不明确的模型请求会先请您确认")
            }
        }
        .controlSize(.large)
        .disabled(model.busyAction != nil)
    }

    private var trend: some View {
        Card {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Text("趋势").font(.headline)
                    Text("全机数据，含其他应用").font(.caption).foregroundStyle(.tertiary)
                    Spacer()
                    Picker("", selection: $range) { ForEach(TrendRange.allCases) { Text($0.label).tag($0) } }
                        .pickerStyle(.segmented).frame(width: 210)
                }
                let cutoff = Date().addingTimeInterval(-Double(range.rawValue) * 60)
                let pts = model.macmon.samples.filter { $0.time >= cutoff }
                if pts.count < 2 {
                    Text(model.macmon.error ?? "等待采样…").font(.callout).foregroundStyle(.secondary).frame(height: 150)
                } else {
                    HStack(spacing: 24) {
                        TrendChart(title: "GPU 活跃", unit: "%", points: pts, value: \.gpuPercent, color: .blue, domain: 0...100, start: cutoff)
                        TrendChart(title: "系统功耗", unit: "W", points: pts, value: \.systemWatts, color: .orange,
                                   secondary: \.gpuWatts, secondaryLabel: "GPU", start: cutoff)
                    }
                }
            }
        }
    }

    private func quietCard(icon: String, text: String) -> some View {
        HStack(spacing: 10) {
            Image(systemName: icon).foregroundStyle(.secondary)
            Text(text).font(.callout).foregroundStyle(.secondary)
            Spacer()
        }
        .padding(16)
        .background(.background.secondary, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
    }
}

private struct PolishNoteChooser: View {
    let closeChooser: () -> Void
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var query = ""
    private struct Selection: Identifiable {
        let id = UUID()
        let rows: [NoteRow]
    }
    @State private var selected: Selection?
    @State private var batching = false
    @State private var checked: Set<String> = []
    @State private var loading = true

    @State private var term = CampusCourse.currentTermLabel()
    @State private var course = ""

    var body: some View {
        let terms = model.termLabels
        let active = terms.contains(term) ? term : (terms.first ?? "")
        let rows = model.courseSequence.sorted(model.noteRows.filter { $0.termLabel == active }) { (active, $0.courseId, $0.courseTitle) }
        let groups = Dictionary(grouping: rows, by: \.courseId)
        var seen = Set<String>()
        let ids = rows.map(\.courseId).filter { seen.insert($0).inserted }
        let matches = rows.filter { row in
            (course.isEmpty || course == row.courseId) &&
            (query.isEmpty || "\(row.courseTitle) \(row.date) \(row.title)".localizedCaseInsensitiveContains(query))
        }
        let sections = Dictionary(grouping: matches, by: \.courseId)
        VStack(spacing: 0) {
            HStack {
                Image(systemName: "text.badge.star").font(.title2).foregroundStyle(Color.accentColor)
                    .frame(width: 36, height: 36).background(Color.accentColor.opacity(0.1), in: RoundedRectangle(cornerRadius: 10))
                VStack(alignment: .leading, spacing: 3) {
                    Text("润色已有摘要").font(.title3.weight(.semibold))
                    Text(batching ? "一次选择同一门课的多讲" : "选择课次，再对照课程资料补充笔记")
                        .font(.callout).foregroundStyle(.secondary)
                }
                Spacer()
                if batching {
                    Button("取消多选") { batching = false; checked = [] }
                    Button("批量润色（\(checked.count)）…") {
                        selected = Selection(rows: rows.filter { checked.contains($0.id) })
                    }.disabled(checked.isEmpty).buttonStyle(.borderedProminent)
                } else {
                    Button { batching = true } label: { Label("批量润色", systemImage: "checklist") }
                }
                Button("关闭") { dismiss() }.keyboardShortcut(.cancelAction)
            }.padding(18)
            Divider()
            HStack(spacing: 0) {
                VStack {
                    Picker("学期", selection: Binding(get: { active }, set: { term = $0; course = ""; query = ""; checked = [] })) {
                        if terms.isEmpty { Text("暂无学期").tag("") }
                        ForEach(terms, id: \.self) { Text($0).tag($0) }
                    }.labelsHidden().padding([.top, .horizontal], 12)
                    List {
                        courseButton("全部课程", "", rows.count)
                        ForEach(ids, id: \.self) { id in
                            courseButton(groups[id]?.first?.courseTitle ?? id, id, groups[id]?.count ?? 0)
                        }
                    }.listStyle(.sidebar).scrollContentBackground(.hidden)
                }.frame(width: 220).background(AppTheme.sidebarBackground)
                Divider()
                VStack(spacing: 0) {
                    HStack {
                        HStack(spacing: 7) {
                            Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                            TextField("搜索课程、日期或标题", text: $query).textFieldStyle(.plain)
                            if !query.isEmpty {
                                Button { query = "" } label: { Image(systemName: "xmark.circle.fill") }
                                    .buttonStyle(.plain).foregroundStyle(.secondary)
                            }
                        }.padding(9).background(AppTheme.hoverFill, in: RoundedRectangle(cornerRadius: 9))
                        Text("\(matches.count) 讲").monospacedDigit().foregroundStyle(.secondary).fixedSize()
                        if batching {
                            Button("全选本课") { checked = Set(matches.map(\.id)) }
                                .disabled(course.isEmpty || matches.isEmpty)
                            Button("清空") { checked = [] }
                        }
                    }.padding(14)
                    if batching {
                        Text("每批限同一门课程。切换课程会清空勾选。").font(.caption).foregroundStyle(.secondary)
                    }
                    List {
                        ForEach(ids, id: \.self) { id in
                            if let notes = sections[id], let first = notes.first {
                                Section(first.courseTitle) {
                                    ForEach(notes) { row in
                                        Button {
                                            if !batching { selected = Selection(rows: [row]); return }
                                            if course.isEmpty { course = row.courseId }
                                            if !checked.insert(row.id).inserted { checked.remove(row.id) }
                                        } label: {
                                            HStack {
                                                if batching {
                                                    Image(systemName: checked.contains(row.id) ? "checkmark.square.fill" : "square")
                                                        .foregroundStyle(Color.accentColor)
                                                }
                                                Text(row.date).font(.callout.monospacedDigit()).foregroundStyle(.secondary).frame(width: 92, alignment: .leading)
                                                Text(row.title.isEmpty ? row.courseTitle : row.title).lineLimit(2)
                                                Spacer()
                                                if !batching { Image(systemName: "chevron.right").font(.caption.weight(.semibold)).foregroundStyle(.tertiary) }
                                            }.padding(.vertical, 9).padding(.horizontal, 5).contentShape(Rectangle())
                                        }.buttonStyle(.plain)
                                    }
                                }
                            }
                        }
                    }.listStyle(.inset).scrollContentBackground(.hidden).overlay {
                        if matches.isEmpty {
                            if loading { ProgressView() } else { ContentUnavailableView("没有匹配的摘要", systemImage: "doc.text.magnifyingglass") }
                        }
                    }
                }
            }
        }.frame(width: 840, height: 560).background(AppTheme.paperBackground)
        .task { await model.loadNotes(syncIfEmpty: false); loading = false }
        .sheet(item: $selected) { selection in
            if let bridge = model.bridge, let row = selection.rows.first {
                let detail = selection.rows.count == 1 ? row.date : "\(selection.rows.count) 讲"
                MaterialPanel(bridge: bridge, course: row.courseId, title: "\(row.courseTitle) · \(detail)", rows: selection.rows, hasUnsavedAISettings: model.hasUnsavedAISettings, submitPlan: { plan, profile in
                    try model.startHandout(selection.rows, plan: plan, profile: profile)
                    selected = nil
                    closeChooser()
                })
            }
        }
    }
    private func courseButton(_ title: String, _ id: String, _ count: Int) -> some View {
        Button { if course != id { checked = [] }; course = id; query = "" } label: {
            HStack {
                Image(systemName: id.isEmpty ? "square.grid.2x2" : "book.closed").foregroundStyle(course == id ? Color.accentColor : .secondary)
                Text(title).lineLimit(2)
                Spacer()
                Text(String(count)).font(.callout.monospacedDigit()).foregroundStyle(.secondary)
            }.padding(7).background(course == id ? Color.accentColor.opacity(0.15) : .clear,
                                    in: RoundedRectangle(cornerRadius: 6)).contentShape(Rectangle())
        }.buttonStyle(.plain)
    }
}
