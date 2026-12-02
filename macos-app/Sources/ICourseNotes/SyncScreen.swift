import SwiftUI

/// GitHub data: pull the newest published notes, push lectures reviewed on this Mac.
struct SyncScreen: View {
    @Environment(AppModel.self) private var model
    @State private var pushTarget: LocalNoteIndex?
    @State private var selection: Set<String> = []
    @State private var showBatchPush = false
    @State private var checking: String?
    @State private var dryRuns: [String: DryRunResult] = [:]
    @State private var showAllHistory = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 30) {
                pullBlock
                pushBlock
                historyBlock
            }
            .padding(.horizontal, 32).padding(.vertical, 24)
            .frame(maxWidth: 720)
            .frame(maxWidth: .infinity)
        }
        .background(AppTheme.paperBackground)
        .navigationTitle("")
        .task { await model.refreshPublication(); await model.checkRemote() }
        .onChange(of: selectable.map(\.control)) { _, controls in selection.formIntersection(controls) }
        .sheet(item: $pushTarget) { item in pushSheet(item) }
        .sheet(isPresented: $showBatchPush) {
            BatchPushSheet(items: selectable.filter { selection.contains($0.control) }) { showBatchPush = false }
        }
    }

    // MARK: pull

    private var pullBlock: some View {
        let r = model.remote
        return VStack(alignment: .leading, spacing: 12) {
            Text("GitHub data").font(.system(size: 19, weight: .semibold, design: .serif))
            HStack(spacing: 12) {
                let fresh = r?.upToDate ?? false
                Image(systemName: fresh ? "checkmark.icloud" : "icloud.and.arrow.down")
                    .font(.system(size: 16)).foregroundStyle(fresh ? Color.secondary : Color.orange)
                VStack(alignment: .leading, spacing: 3) {
                    if let r {
                        HStack(spacing: 8) {
                            Text(r.upToDate ? "本机笔记已是最新" : r.cachedRevision == nil ? "尚未拉取笔记" : "云端有新的提交")
                                .font(.callout.weight(.medium))
                            HStack(spacing: 4) {
                                Text("本机 \(r.cachedRevision?.prefix(7) ?? "—") ·")
                                FreshnessLabel(prefix: "检查于", time: r.checkedAt, staleAfter: 3600)
                            }
                            .font(.caption).foregroundStyle(.secondary)
                        }
                        if !r.upToDate {
                            Text("data \(r.remoteHead?.prefix(7) ?? "—") · 拉取于 \(relative(r.syncedAt.map { Date(timeIntervalSince1970: $0) }))")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        if let e = model.remoteError {
                            Label("最近一次检查失败：\(e)", systemImage: "exclamationmark.triangle").font(.caption).foregroundStyle(.orange)
                        }
                    } else {
                        Text(model.remoteError.map { "无法连接 GitHub：\($0)" } ?? "正在连接 GitHub…").font(.callout.weight(.medium))
                            .foregroundStyle(model.remoteError == nil ? Color.primary : Color.orange)
                    }
                }
                Spacer()
                Button { Task { await model.checkRemote() } } label: { Image(systemName: "arrow.clockwise") }
                    .help("重新检查云端")
                Button { Task { await model.syncNotes(); await model.checkRemote() } } label: {
                    HStack { if model.syncing { ProgressView().controlSize(.small) }; Text(model.syncing ? "拉取中" : "拉取最新") }
                }
                .buttonStyle(.borderedProminent).disabled(model.syncing)
                .help("拉取只读：解密云端 data 后加密缓存在本机，不修改云端。")
            }
            .padding(.horizontal, 14).padding(.vertical, 10)
            .background(AppTheme.cardBackground, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(AppTheme.cardBorder, lineWidth: 0.8))
        }
    }

    // MARK: push

    private var local: [LocalNoteIndex] { model.publication?.local ?? model.remote?.local ?? model.notes?.local ?? [] }

    private var selectable: [LocalNoteIndex] {
        local.filter { $0.approved == true && ($0.publicationStatus == nil || $0.publicationRetryable == true) }
    }

    private var pushBlock: some View {
        let approved = local.filter { $0.approved == true && $0.publicationStatus == nil }
        let reviewing = local.filter { $0.approved != true && $0.status == "awaiting_content_review" }
        let inFlight = local.filter { ["queued", "validating", "publishing", "mailing", "cleaning", "published"].contains($0.publicationStatus ?? "") }
        let failed = local.filter { $0.publicationStatus == "failed" }
        return VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline) {
                Text("推送").font(.system(size: 19, weight: .semibold, design: .serif))
                Spacer()
                if !selectable.isEmpty { Text("可多选课次，依次推送").font(.caption).foregroundStyle(.secondary) }
            }
            if !selectable.isEmpty {
                HStack {
                    Button(selection.count == selectable.count ? "取消全选" : "全选") {
                        selection = selection.count == selectable.count ? [] : Set(selectable.map(\.control))
                    }
                    Text("已选 \(selectable.filter { selection.contains($0.control) }.count) 堂").foregroundStyle(.secondary)
                    Spacer()
                    Button("推送所选…") { showBatchPush = true }
                        .buttonStyle(.borderedProminent)
                        .disabled(!selectable.contains { selection.contains($0.control) } || model.publicationBusy || model.startingPush)
                }
            }
            if let batch = model.publication?.batch {
                let done = batch.items.filter { $0.status == "completed" }.count
                let failedCount = batch.items.filter { $0.status == "failed" }.count
                if batch.status == "running" {
                    ProgressView(value: Double(done + failedCount), total: Double(max(batch.items.count, 1)))
                    Text("推送中 · 已完成 \(done)/\(batch.items.count) 堂 · 失败 \(failedCount) 堂").font(.caption).foregroundStyle(.secondary)
                } else if failedCount > 0 || batch.status == "interrupted" {
                    Text("上一批成功 \(done)/\(batch.items.count) 堂，请查看失败课次的说明").font(.caption).foregroundStyle(.orange)
                }
            }
            if approved.isEmpty && reviewing.isEmpty && inFlight.isEmpty && failed.isEmpty {
                Text("没有待推送的本机结果").font(.callout).foregroundStyle(.secondary)
            }
            ForEach(inFlight) { item in row(item, accessory: AnyView(HStack { ProgressView().controlSize(.small); Text(Labels.publication(item.publicationStatus)).foregroundStyle(.secondary) })) }
            ForEach(approved) { item in
                row(item, accessory: AnyView(HStack(spacing: 8) {
                    if let d = dryRuns[item.control] {
                        Image(systemName: d.status == "passed" ? "checkmark.circle.fill" : "xmark.octagon.fill")
                            .foregroundStyle(d.status == "passed" ? .green : .red)
                            .help(d.status == "passed" ? "推送前检查通过（未推送）" : "检查未通过：\(d.errorType ?? "") \(d.detail ?? "")")
                    }
                    Button { Task { await dryRun(item) } } label: {
                        if checking == item.control { ProgressView().controlSize(.small) } else { Text("检查") }
                    }
                    .help("按推送流程在本机构建并校验，不推送、不发邮件")
                    .disabled(checking != nil)
                    Button("推送…") { pushTarget = item }.buttonStyle(.borderedProminent)
                }))
            }
            ForEach(failed) { item in
                row(item, accessory: AnyView(HStack(spacing: 8) {
                    Label(item.publicationConflict == true ? "云端已有这堂课" : (item.publicationMessage ?? item.publicationError ?? "失败"),
                          systemImage: "exclamationmark.triangle.fill")
                        .foregroundStyle(item.publicationConflict == true ? .orange : .red)
                        .help("检查点与发布记录已保留")
                    if item.publicationRetryable == true {
                        Button(item.publicationConflict == true ? "选择版本…" : "重新推送…") { pushTarget = item }
                    } else { Text("需核查发布记录").font(.caption) }
                }))
            }
            ForEach(reviewing) { item in
                row(item, accessory: AnyView(Button("去审核") {
                    model.section = .notes
                    model.selectedNote = model.noteRows.first { $0.control == item.control }
                }))
            }
        }
    }

    private var historyBlock: some View {
        let done = local.filter { $0.publicationStatus == "completed" }.sorted { ($0.updated ?? 0) > ($1.updated ?? 0) }
        return Group {
            if !done.isEmpty {
                VStack(alignment: .leading, spacing: 10) {
                    Text("最近推送").font(.system(size: 19, weight: .semibold, design: .serif))
                    ForEach(done.prefix(showAllHistory ? 30 : 5)) { item in
                        HStack {
                            Image(systemName: "checkmark.circle.fill").foregroundStyle(.secondary)
                            Text("\(item.courseTitle) · \(shortDate(item.date ?? ""))")
                            Spacer()
                            if item.emailStatus == "sent" { Text("已发邮件").font(.caption).foregroundStyle(.secondary) }
                            if let c = item.notesCommit {
                                Link(String(c.prefix(7)), destination: URL(string: "https://github.com/Lucasuiii/iCourseNotes/commit/\(c)")!)
                                    .font(.caption.monospaced()).foregroundStyle(.secondary)
                                    .help("在 GitHub 查看这次提交")
                            }
                        }
                        .font(.callout)
                    }
                    if done.count > 5 {
                        Button(showAllHistory ? "收起" : "显示全部 \(min(done.count, 30)) 条") { showAllHistory.toggle() }
                            .buttonStyle(.link).font(.caption)
                    }
                }
            }
        }
    }

    private func row(_ item: LocalNoteIndex, accessory: AnyView) -> some View {
        HStack(spacing: 12) {
            if selectable.contains(where: { $0.control == item.control }) {
                Toggle("选择课次", isOn: Binding(get: { selection.contains(item.control) }, set: { value in
                    if value { selection.insert(item.control) } else { selection.remove(item.control) }
                })).labelsHidden().toggleStyle(.checkbox)
            }
            DateBadge(date: item.date ?? "", tint: .purple)
            VStack(alignment: .leading, spacing: 2) {
                Text(item.courseTitle).font(.body.weight(.medium))
                Text(item.approved == true ? "已审核 \(relative(item.approvedAt.map { Date(timeIntervalSince1970: $0) }))" : "等待审核")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            accessory
        }
        .padding(12)
        .background(AppTheme.cardBackground, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(AppTheme.cardBorder, lineWidth: 0.8))
    }

    private func pushSheet(_ item: LocalNoteIndex) -> some View {
        PushSheet(item: item) { pushTarget = nil }
    }

    private func dryRun(_ item: LocalNoteIndex) async {
        checking = item.control
        defer { checking = nil }
        if let r = await model.dryRun(control: item.control) { dryRuns[item.control] = r }
    }
}

/// Push dialog. It first compares with data; when the cloud already has this lecture the user
/// picks which version stays.
struct PushSheet: View {
    @Environment(AppModel.self) private var model
    let item: LocalNoteIndex
    let close: () -> Void
    @State private var result: CompareResult?
    @State private var failed = false
    @State private var email = false
    @State private var confirmOverwrite = false

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            VStack(alignment: .leading, spacing: 3) {
                Text(result?.conflict == true ? "云端已有这堂课" : "推送到 GitHub data").font(.title2.weight(.semibold))
                Text("\(item.courseTitle) · \(shortDate(item.date ?? ""))").foregroundStyle(.secondary)
            }
            if let r = result {
                if r.conflict { conflict(r) } else { plain }
            } else if failed {
                Label("无法读取云端 data，请稍后再试", systemImage: "wifi.exclamationmark").foregroundStyle(.secondary)
            } else {
                HStack(spacing: 8) { ProgressView().controlSize(.small); Text("正在与云端对比…").foregroundStyle(.secondary) }
                    .frame(maxWidth: .infinity, minHeight: 80)
            }
            HStack {
                Spacer()
                Button("取消") { close() }.keyboardShortcut(.cancelAction)
                if let r = result {
                    if r.conflict {
                        Button("保留云端") {
                            close(); Task { await model.keepRemote(control: item.control) }
                        }
                        Button("用本机覆盖云端") {
                            let sha = r.remote?.summarySha256, mail = email
                            close(); Task { await model.push(control: item.control, email: mail, overwrite: sha) }
                        }
                        .buttonStyle(.borderedProminent).tint(.orange)
                        .disabled(!confirmOverwrite || r.remote?.summarySha256 == nil || r.remote?.deleted == true)
                    } else {
                        Button(email ? "推送并发邮件" : "推送") {
                            let mail = email
                            close(); Task { await model.push(control: item.control, email: mail) }
                        }
                        .buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
                    }
                }
            }
        }
        .padding(24)
        .frame(width: 520)
        .task {
            result = await model.compare(control: item.control)
            failed = result == nil
        }
    }

    private var plain: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 6) {
                Label("先备份最新 data，再只替换这一堂并核对范围", systemImage: "externaldrive.badge.checkmark")
                Label("加密往返核验后普通推送，不强推；推送后从云端回读比对", systemImage: "arrow.up.circle")
                Label("成功后清理音频与中间文件，保留摘要、转录和精选图", systemImage: "trash.slash")
            }
            .font(.callout).foregroundStyle(.secondary)
            Divider()
            emailToggle
            Text("此操作只执行一次，不能撤销").font(.caption).foregroundStyle(.orange)
        }
    }

    private func conflict(_ r: CompareResult) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("云端 data 里这堂课已经有笔记（可能是云端每日任务识别的）。选择保留哪一份：")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack(alignment: .top, spacing: 12) {
                side("云端版本", tint: .blue, rows: [
                    ("摘要", "\(r.remote?.summaryChars ?? 0) 字"),
                    ("配图", "\(r.remote?.figures ?? 0) 张"),
                    ("转录", "\(r.remote?.transcriptChars ?? 0) 字"),
                    ("模型", r.remote?.summaryModel ?? "—"),
                    ("邮件", r.remote?.emailed == true ? "已发送" : "未发送"),
                ])
                side("本机版本", tint: .purple, rows: [
                    ("摘要", "\(r.local?.summaryChars ?? 0) 字"),
                    ("配图", "\(r.local?.figures ?? 0) 张"),
                    ("转录", "\(r.local?.transcriptChars ?? 0) 字"),
                    ("理论审核", r.local?.review == "passed" ? "通过" : r.local?.review == "revised" ? "修订一次" : (r.local?.review ?? "—")),
                    ("审核", "已由你审核"),
                ])
            }
            Button {
                close()
                model.section = .notes
                model.selectedNote = model.noteRows.first { !$0.isLocal && $0.subId == item.subId }
            } label: { Label("先在笔记里对照阅读两份", systemImage: "book.pages") }
            .buttonStyle(.link)
            Divider()
            if r.remote?.deleted == true {
                Label("这堂课在 data 中已删除并永久忽略，不能覆盖", systemImage: "nosign").foregroundStyle(.red)
            } else {
                Toggle(isOn: $confirmOverwrite) {
                    Text("我确认用本机版本替换云端笔记。被替换的云端版本会加密备份在本机，并另存一份可读副本。")
                        .font(.callout).fixedSize(horizontal: false, vertical: true)
                }
                .toggleStyle(.checkbox)
                emailToggle
            }
        }
    }

    private var emailToggle: some View {
        Toggle(isOn: $email) {
            VStack(alignment: .leading, spacing: 2) {
                Text("同时发送邮件")
                Text("只尝试一次；云端已发过邮件的不会重发").font(.caption).foregroundStyle(.secondary)
            }
        }
        .toggleStyle(.switch)
    }

    private func side(_ title: String, tint: Color, rows: [(String, String)]) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title).font(.headline).foregroundStyle(tint)
            ForEach(rows, id: \.0) { k, v in
                HStack { Text(k).foregroundStyle(.secondary); Spacer(); Text(v) }.font(.callout)
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(tint.opacity(0.06), in: RoundedRectangle(cornerRadius: 10))
    }
}
