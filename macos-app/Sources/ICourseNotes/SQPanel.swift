import SwiftUI
import WebKit

struct SQPanel: View {
    @Environment(AppModel.self) private var app
    @Bindable var session: SQSession
    let bridge: Bridge
    let row: NoteRow
    let reader: ReaderScrollSession
    let jump: (SQSource) -> Void
    @AppStorage("questionProvider") private var provider = "agy"
    @AppStorage("questionAgy") private var variant = "gemini-helium-medium"
    @AppStorage("questionCodex") private var codex = "default"
    @AppStorage("questionClaude") private var claude = "default"
    @AppStorage("questionCodexEffort") private var codexEffort: String?
    @AppStorage("questionClaudeEffort") private var claudeEffort: String?
    @AppStorage("questionProfile") private var profileID = ""
    @AppStorage("questionCopy") private var copy = true
    @State private var profiles: [HandoutProfile] = []
    @State private var settings = false
    @State private var context = false
    @State private var reveal: SQSource?
    @State private var filter = ""
    @FocusState private var focused: Bool

    private var titles: [String: String] {
        Dictionary(app.noteRows.map { ($0.id, $0.courseTitle + " · " + $0.title) }, uniquingKeysWith: { a, _ in a })
    }

    private var profile: HandoutProfile? { profiles.first { $0.id == profileID } }
    private var modelName: String {
        switch provider {
        case "agy": return variant
        case "claude": return claude
        case "codex": return codex
        default: return profile?.model ?? ""
        }
    }

    private var displayName: String {
        switch provider {
        case "agy": return app.agy.label(variant)
        case "configured": return profile?.name ?? "选择服务"
        default: return modelName == "default" ? provider.capitalized : modelName
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            SQTranscript(turns: session.current.turns, busy: session.busy, reveal: reveal, action: handle)
            if !session.notice.isEmpty {
                Text(session.notice).font(.caption).foregroundStyle(.orange).padding(.horizontal)
            }
            composer.padding(12).disabled(!session.ready)
        }
        .background(AppTheme.paperBackground)
        .sheet(isPresented: $session.showHistory) {
            SQHistory(threads: session.threads, drafts: session.savedDrafts, active: session.current.id, titles: titles,
                      select: session.select, rename: session.rename, archive: session.archive, delete: session.delete)
        }
        .onChange(of: session.focus) { focused = true }
        .onChange(of: session.current.draft) { session.persist(debounce: true) }
        .onDisappear { session.persist() }
        .task {
            await session.resume(SQVault(root: bridge.projectRoot, account: bridge.account.id?.uuidString ?? "original"),
                                 noteID: row.id)
            focused = true
            if provider == "configured" { await loadProfiles() }
        }
    }

    private var composer: some View {
        VStack(alignment: .leading, spacing: 9) {
            if session.current.scope == "selection" || row.id != session.current.contextNote || !session.current.extras.isEmpty {
                Button { context = true } label: {
                    Label(contextLabel, systemImage: "doc.text").font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
            }
            if !session.current.sources.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack {
                        ForEach(session.current.sources) { src in
                            HStack {
                                Button { showSource(src) } label: {
                                    if src.replyID != nil { Image(systemName: "quote.bubble") }
                                    Text(src.quote).lineLimit(1).frame(maxWidth: 150)
                                }.help(src.title + "\n" + String(src.quote.prefix(300)))
                                Button {
                                    session.current.sources.removeAll { $0.id == src.id }
                                    session.persist()
                                } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(.tertiary) }
                                .help("移除引用")
                            }.font(.caption).padding(7).background(.quaternary, in: RoundedRectangle(cornerRadius: 8))
                        }
                    }
                }
            }
            TextField("针对笔记提问…", text: $session.current.draft, axis: .vertical)
                .textFieldStyle(.plain).lineLimit(2...7).focused($focused)
                .onSubmit { send() }
            HStack(spacing: 9) {
                Button { context.toggle() } label: {
                    Image(systemName: "plus").font(.system(size: 16))
                        .frame(width: 24, height: 26).contentShape(Rectangle())
                }
                .help("参考其他笔记与工具权限")
                .accessibilityLabel("上下文与工具权限")
                .popover(isPresented: $context) { contextOptions }
                Spacer(minLength: 0)
                if session.usage > 0 {
                    Text("\(session.usage.formatted(.number.notation(.compactName))) 字")
                        .font(.caption).foregroundStyle(.secondary).fixedSize()
                        .help("上次发送 \(session.usage.formatted()) 字")
                }
                Button { settings.toggle() } label: {
                    HStack(spacing: 5) {
                        Text(displayName).lineLimit(1)
                        Image(systemName: "chevron.down").font(.caption2)
                    }.foregroundStyle(.secondary)
                }.popover(isPresented: $settings) { modelOptions }
                Button {
                    if session.busy { session.stop() } else { send() }
                } label: {
                    Image(systemName: session.busy ? "stop.circle.fill" : "arrow.up.circle.fill")
                        .font(.system(size: 28)).foregroundStyle(.primary)
                }
                .help(session.busy ? "停止生成" : "发送 ⌘↩")
                .keyboardShortcut(.return, modifiers: .command)
                .disabled(!session.busy && session.current.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .buttonStyle(.plain).padding(12)
        .background {
            RoundedRectangle(cornerRadius: 20)
                .fill(Color(nsColor: .textBackgroundColor).opacity(0.74))
                .shadow(color: .black.opacity(0.055), radius: 7, y: 2)
        }
        .overlay(RoundedRectangle(cornerRadius: 20).stroke(.primary.opacity(0.09)))
    }

    private func loadProfiles() async {
        let bridge = bridge
        profiles = await Task.detached {
            guard let (settings, key) = try? bridge.handoutSettings() else { return [HandoutProfile]() }
            return settings.handoutChoices(key: key).compactMap { try? $0.result.get() }.filter { $0.api != nil }
        }.value
    }

    private var modelOptions: some View {
        VStack(alignment: .leading, spacing: 12) {
            Picker("服务", selection: $provider) {
                Text("AGY").tag("agy")
                Text("Codex CLI").tag("codex")
                Text("Claude Code").tag("claude")
                Text("我的模型").tag("configured")
            }
            if provider == "agy" {
                AgyModelPicker(store: app.agy, bridge: bridge, variant: $variant)
            } else if provider == "configured" {
                Picker("模型", selection: $profileID) {
                    Text("选择已配置的模型").tag("")
                    ForEach(profiles, id: \.id) { Text($0.name + " · " + $0.model).tag($0.id) }
                }.task { await loadProfiles() }
                Text("使用「我的模型」中设置的推理强度。").font(.caption)
            } else {
                ModelChoiceField(bridge: bridge, value: provider == "codex" ? $codex : $claude,
                                 placeholder: "default", effort: provider == "codex" ? $codexEffort : $claudeEffort) {
                    AIService(id: "question-" + provider, kind: provider, base: "")
                }.id(provider)
            }
            Divider()
            Toggle("在笔记中复制时自动附加引用", isOn: $copy)
            Text("发送时会将所选上下文交给此服务。CLI 和服务商可能另存记录。")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }.padding().frame(width: 350)
    }

    private var contextLabel: String {
        if session.current.scope == "selection" { return "仅引用与对话" }
        let name = titles[session.current.contextNote] ?? "笔记不可用"
        let count = session.current.extras.count
        return count == 0 ? name : "\(name) + \(count) 篇"
    }

    private var contextOptions: some View {
        VStack(alignment: .leading, spacing: 10) {
            Label(contextLabel, systemImage: "doc.text").font(.headline).lineLimit(2)
            if row.id != session.current.contextNote {
                Button("切换到当前阅读的笔记") {
                    session.current.contextID = row.id
                    session.current.extras.removeAll { $0 == row.id }
                }
            }
            Picker("上下文", selection: $session.current.scope) {
                Text("仅引用与对话").tag("selection")
                Text("本篇与参考笔记").tag("note")
                Text("同课程").tag("course")
                Text("全库索引").tag("library")
            }
            if let window = session.lastWindow {
                Text("上次模型窗口 · \(window.formatted()) tokens")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if session.current.scope != "selection" {
                Text("优先发送本篇正文，长文会节选。其他讲次按范围提供目录或标题。")
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                Toggle("允许查阅转写", isOn: $session.current.transcript)
                Toggle("允许查阅板书图片", isOn: $session.current.figures)
                Toggle("允许查阅个人批注", isOn: $session.current.annotations)
                Divider()
                DisclosureGroup {
                    referenceNotes
                } label: {
                    Text("参考其他笔记")
                    if !session.current.extras.isEmpty {
                        Text("\(session.current.extras.count) 篇").foregroundStyle(.secondary)
                    }
                }
            }
            Toggle("允许联网搜索", isOn: $session.current.web)
            if session.current.web {
                Text("仅搜索本轮问题中的关键词。优先用已配置的 Tavily，否则使用本机 Codex，会消耗相应额度。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Text("历史问答会随请求发送。更改权限只影响后续查阅。").font(.caption).foregroundStyle(.secondary)
        }.padding().frame(width: 330).disabled(session.busy).onDisappear { filter = ""; session.persist() }
    }

    private var referenceNotes: some View {
        let selected = Set(session.current.extras)
        let query = filter.trimmingCharacters(in: .whitespacesAndNewlines)
        let rows = app.noteRows.filter { $0.id != session.current.contextNote &&
            (query.isEmpty || ($0.courseTitle + $0.title).localizedCaseInsensitiveContains(query)) }
        return VStack(alignment: .leading, spacing: 6) {
            Text("勾选后，每次提问都会附上这些笔记的正文或节选。取消勾选即可停止附带。")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            TextField("搜索课程或笔记标题", text: $filter)
            ScrollView {
                LazyVStack(alignment: .leading) {
                    ForEach(rows.filter { selected.contains($0.id) } + rows.filter { !selected.contains($0.id) }) { note in
                        Toggle(note.courseTitle + " · " + note.title, isOn: Binding(
                            get: { session.current.extras.contains(note.id) },
                            set: { on in
                                if !on { session.current.extras.removeAll { $0 == note.id } }
                                else if !session.current.extras.contains(note.id) { session.current.extras.append(note.id) }
                            })).lineLimit(1)
                    }
                    if rows.isEmpty { Text("没有匹配的笔记").foregroundStyle(.secondary) }
                }
            }.frame(height: 145)
        }.padding(.top, 6)
    }

    private func send(retry: Bool = false) {
        guard !modelName.isEmpty else { settings = true; return }
        let effort = provider == "codex" ? codexEffort : claudeEffort
        let usesNativeSession = provider == "agy" || (provider == "codex" && bridge.personal)
        let client = SQProvider(bridge: bridge, kind: provider, model: modelName,
                                effort: provider == "agy" ? nil : effort,
                                profile: provider == "configured" ? profile : nil,
                                slot: session.agentSlot(enabled: usesNativeSession, retry: retry))
        session.send(client, titles: titles, retry: retry)
    }

    private func showSource(_ source: SQSource) {
        guard let reply = source.replyID else { jump(source); return }
        guard session.current.turns.contains(where: { $0.id == reply }) else {
            session.notice = "原回答已重新生成，引用文本仍保留。"
            return
        }
        var target = source
        target.id = UUID()
        reveal = target
    }

    private func handle(_ action: String, _ id: UUID, _ value: String) {
        guard let i = session.current.turns.firstIndex(where: { $0.id == id }) else { return }
        let turn = session.current.turns[i]
        switch action {
        case "followUp":
            struct Selection: Decodable { let quote: String; let block: Int }
            guard let selection = try? JSONDecoder().decode(Selection.self, from: Data(value.utf8)) else { return }
            session.followUp(id, text: selection.quote, block: selection.block)
        case "copy":
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(turn.answer, forType: .string)
        case "favorite":
            session.current.turns[i].favorite.toggle()
            session.persist()
        case "retry": if i == session.current.turns.count - 1 { send(retry: true) }
        case "source":
            if let src = (turn.sources + turn.references).first(where: { $0.id.uuidString == value }) { showSource(src) }
        case "link":
            if value.hasPrefix("note:") {
                if let ref = SQSource.reference(String(value.dropFirst(5)), titles: titles) { jump(ref) }
            } else if let url = URL(string: value), url.scheme == "https", url.host != nil, url.user == nil {
                NSWorkspace.shared.open(url)
            }
        case "save":
            guard !turn.answer.isEmpty, turn.answer.unicodeScalars.count <= 8000 else {
                session.notice = "批注需要 1 至 8000 字的回答。"
                return
            }
            let source = turn.sources.first { $0.replyID == nil }
            let note = source?.noteID ?? turn.origin ?? session.current.contextNote
            guard note == row.id, let web = reader.reader?.web else {
                if let title = titles[note] { jump(source ?? SQSource(noteID: note, title: title, quote: "")) }
                session.notice = "请在原文加载后再次点击保存批注。"
                return
            }
            let anchor = source?.anchor ?? ""
            web.callAsyncJavaScript(
                "return ICSApp.draftAnswer(note, text, anchor ? JSON.parse(anchor) : null)",
                arguments: ["note": note, "text": turn.answer, "anchor": anchor], in: nil, in: .page
            ) { result in
                session.notice = (try? result.get() as? Bool) == true ? "" : "请先打开原文中要关联的段落。"
            }
        default: break
        }
    }
}
