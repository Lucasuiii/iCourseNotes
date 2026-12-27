import Foundation

struct SQSource: Codable, Hashable, Identifiable {
    var id = UUID()
    var noteID: String
    var title: String
    var quote: String
    var heading: String = ""
    var anchor: String? = nil
    var replyID: UUID?
    var replyBlock: Int?

    static func reference(_ target: String, titles: [String: String]) -> SQSource? {
        let parts = target.split(separator: "#", maxSplits: 1, omittingEmptySubsequences: false)
        guard let first = parts.first, let title = titles[String(first)] else { return nil }
        let heading = parts.count == 2 ? String(parts[1].prefix(500)).trimmingCharacters(in: .whitespacesAndNewlines) : ""
        return SQSource(noteID: String(first), title: title, quote: "", heading: heading)
    }
}
struct SQTurn: Codable, Equatable, Identifiable {
    var id = UUID()
    var question: String
    var sources: [SQSource]
    var model: String
    var answer = ""
    var tools: [String] = []
    var activity: String?
    var reasoning: String?
    var references: [SQSource] = []
    var favorite = false
    var error: String?
    var origin: String?
    var elapsedMS: Int?
    var contextNotes: [String]?
    var reused: Bool?
    var webSources: [String]?
    var cachedTokens: Int?
}
struct SQThread: Codable, Identifiable {
    var id = UUID()
    var noteID: String
    var title = "新对话"
    var updated = Date()
    var archived = false
    var explicitlyCreated = false // Kept for vault readers that require this field.
    var draft = ""
    var sources: [SQSource] = []
    var turns: [SQTurn] = []
    var contextID: String?
    var contextNote: String { contextID ?? noteID }
    var scope = "library"
    var extras: [String] = []
    var transcript = false
    var annotations = false
    var figures = false
    var web = false
    var nativeSession: String? // Opaque checkpoint stored only in the encrypted vault.
    var suggestTitle: Bool? // Only set on the request copy.

    var hasContent: Bool {
        !turns.isEmpty || !sources.isEmpty || !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            || title != "新对话" || !extras.isEmpty || contextNote != noteID
            || scope != "library" || transcript || annotations || figures || web
    }
}

@MainActor @Observable
final class SQSession {
    var open = false
    var showHistory = false
    var headings: [SQHeading] = []
    var section = ""
    var current = SQThread(noteID: "")
    private(set) var others: [SQThread] = []
    private(set) var ready = false
    private(set) var busy = false
    private(set) var lastWindow: Int?
    private(set) var usage = 0
    var notice = ""
    var focus = 0
    private var records: [SQThread] { current.hasContent ? [current] + others : others }
    var threads: [SQThread] { records.filter { !$0.turns.isEmpty } }
    var savedDrafts: [SQThread] { others.filter { $0.turns.isEmpty } }
    @ObservationIgnored private var vault: SQVault?
    @ObservationIgnored private var pending: [SQSource] = []
    @ObservationIgnored private var previousAnswer: SQTurn?
    @ObservationIgnored private var generation: Task<Void, Never>?
    @ObservationIgnored private var saving: Task<Void, Never>?
    @ObservationIgnored private var agents: [(id: UUID, slot: SQAgentSlot)] = []
    @ObservationIgnored private let pressure = DispatchSource.makeMemoryPressureSource(
        eventMask: [.warning, .critical], queue: .main)

    init() {
        pressure.setEventHandler { [weak self] in
            Task { @MainActor in self?.agents.removeAll() }
        }
        pressure.resume()
    }

    func agentSlot(enabled: Bool, retry: Bool) -> SQAgentSlot? {
        let previous = agents.first { $0.id == current.id }?.slot
        agents.removeAll { $0.id == current.id }
        guard enabled else { return nil }
        let slot = retry ? SQAgentSlot() : previous ?? SQAgentSlot()
        agents.append((current.id, slot))
        if agents.count > 3 { agents.removeFirst() }
        return slot
    }

    @ObservationIgnored private var started: ContinuousClock.Instant?
    @ObservationIgnored private var target = ""

    func reset() {
        stop()
        persist()
        agents.removeAll()
        vault = nil
        showHistory = false
        ready = false
        target = ""
        pending = []
        others = []
        current = SQThread(noteID: "")
        lastWindow = nil
        usage = 0
        notice = ""
        headings = []
    }

    func resume(_ store: @autoclosure () -> SQVault, noteID: String) async {
        guard !noteID.isEmpty else { return }
        target = noteID
        if vault != nil {
            if ready && !busy && current.noteID != noteID { restore(noteID) }
            if ready { drain() }
            return
        }
        let store = store()
        vault = store
        do {
            let saved = try await store.load()
            guard vault === store else { return }
            others = saved.filter(\.hasContent)
            ready = true
            restore(target)
        } catch {
            guard vault === store else { return }
            vault = nil
            notice = "无法解密对话，请检查钥匙串。原文件已保留。"
        }
    }

    func receive(_ body: [String: Any], row: NoteRow, copy: Bool) {
        guard body["readerID"] as? String == row.id else { return }
        switch body["type"] as? String {
        case "questionSection": section = body["id"] as? String ?? ""
        case "questionOutline":
            if let items = body["items"], let data = try? JSONSerialization.data(withJSONObject: items) {
                headings = (try? JSONDecoder().decode([SQHeading].self, from: data)) ?? []
            }
        case "questionQuote":
            if body["copied"] as? Bool == true && (!open || !copy) { return }
            guard let quote = body["quote"] as? String, !quote.isEmpty else { return }
            let source = SQSource(noteID: row.id, title: row.title, quote: quote,
                                  heading: body["heading"] as? String ?? "", anchor: body["anchor"] as? String)
            if open && ready { attach(source) } else { pending.append(source) }
            open = true
            if body["copied"] as? Bool != true { focus += 1 }
        default: break
        }
    }

    private func drain() {
        for source in pending { attach(source) }
        pending = []
    }

    func followUp(_ id: UUID, text: String, block: Int) {
        let quote = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard ready, !quote.isEmpty, let turn = current.turns.first(where: { $0.id == id }),
              !turn.answer.isEmpty, !(busy && current.turns.last?.id == id) else { return }
        attach(SQSource(noteID: "", title: "AI 回答", quote: quote, replyID: id, replyBlock: block))
        focus += 1
    }

    private func attach(_ source: SQSource) {
        guard !current.sources.contains(where: {
            $0.replyID == source.replyID && $0.replyBlock == source.replyBlock
                && $0.noteID == source.noteID && $0.heading == source.heading && $0.quote == source.quote && $0.anchor == source.anchor
        }) else { return }
        current.sources.append(source)
        persist()
    }

    private func restore(_ note: String) {
        let recent = others.filter { !$0.archived && $0.noteID == note }.max { $0.updated < $1.updated }
        activate(recent ?? SQThread(noteID: note))
    }

    private func activate(_ thread: SQThread) {
        guard !busy else { return }
        if current.id != thread.id && !current.noteID.isEmpty && current.hasContent {
            others.append(current)
        }
        others.removeAll { $0.id == thread.id }
        current = thread
        lastWindow = nil
        usage = 0
        drain()
        persist()
    }

    func create(_ note: String) { activate(SQThread(noteID: note)) }
    func select(_ id: UUID) {
        if let thread = others.first(where: { $0.id == id && !$0.archived }) { activate(thread) }
    }
    func rename(_ id: UUID, _ name: String) {
        if id == current.id { current.title = name }
        else if let i = others.firstIndex(where: { $0.id == id }) { others[i].title = name }
        persist()
    }
    func archive(_ id: UUID, _ archived: Bool) {
        guard !busy else { return }
        agents.removeAll { $0.id == id }
        if current.id == id {
            current.archived = true
            others.append(current)
            replaceActive()
        } else if let i = others.firstIndex(where: { $0.id == id }) {
            others[i].archived = archived
            persist()
        }
    }
    func delete(_ id: UUID) {
        guard !busy else { return }
        agents.removeAll { $0.id == id }
        if current.id == id { replaceActive() }
        else { others.removeAll { $0.id == id }; persist() }
    }
    private func replaceActive() {
        let note = current.noteID
        current = SQThread(noteID: "")
        restore(note)
    }

    func persist(debounce: Bool = false) {
        guard ready, let vault else { return }
        current.updated = Date()
        saving?.cancel()
        var snapshot = records
        // Draft changes may save mid-stream. Never commit a provisional replacement.
        if let previousAnswer {
            snapshot[0].turns[snapshot[0].turns.count - 1] = previousAnswer
        } else if busy {
            snapshot[0].turns[snapshot[0].turns.count - 1].activity = nil
            snapshot[0].turns[snapshot[0].turns.count - 1].error = "生成中断"
        }
        saving = Task {
            if debounce { try? await Task.sleep(for: .milliseconds(250)) }
            guard !Task.isCancelled else { return }
            do { try await vault.save(snapshot) }
            catch {
                guard self.vault === vault else { return }
                notice = (error as? BridgeError)?.message ?? "对话未能保存，请检查钥匙串和磁盘。"
            }
        }
    }

    func flush() async { await saving?.value }

    func stop() {
        guard busy else { return }
        agents.removeAll { $0.id == current.id }
        generation?.cancel()
        finish(error: "已停止生成")
    }

    private func finish(error: String?) {
        let last = current.turns.count - 1
        let elapsed = started.map { start -> Int in
            let parts = start.duration(to: .now).components
            return Int(max(0, parts.seconds * 1000 + parts.attoseconds / 1_000_000_000_000_000))
        }
        started = nil
        current.turns[last].activity = nil
        if let previousAnswer, let error {
            current.turns[last] = previousAnswer
            notice = error + "，已保留原回答。"
        } else {
            current.turns[last].elapsedMS = elapsed
            if let error {
                current.turns[last].error = error
            } else if let previousAnswer, previousAnswer.favorite {
                current.turns.insert(previousAnswer, at: last)
            }
        }
        previousAnswer = nil
        generation = nil
        busy = false
        persist()
    }

    func send(_ provider: any SQStreaming, titles: [String: String], retry: Bool = false) {
        guard ready && !busy else { return }
        var question = current.draft.trimmingCharacters(in: .whitespacesAndNewlines)
        var sources = current.sources
        if retry {
            guard let last = current.turns.last else { return }
            question = last.question
            sources = last.sources
        }
        guard !question.isEmpty else { return }
        guard question.unicodeScalars.count <= 4000 else {
            notice = "请将问题缩短到 4000 字以内。"
            return
        }
        notice = ""
        if retry { previousAnswer = current.turns.removeLast() }
        else { current.draft = ""; current.sources = [] }
        let suggest = !retry && current.turns.isEmpty && current.title == "新对话"
        if suggest {
            current.title = String(question.split(whereSeparator: \.isWhitespace).joined(separator: " ").prefix(24))
        }
        let label = provider.label
        var turn = SQTurn(question: question, sources: sources, model: label)
        turn.origin = current.contextNote
        current.turns.append(turn)
        let index = current.turns.count - 1
        busy = true
        started = ContinuousClock.now
        lastWindow = nil
        usage = 0
        var request = current
        if retry { request.nativeSession = nil }
        current.nativeSession = nil
        persist()
        request.suggestTitle = suggest
        request.noteID = request.contextNote
        request.turns = request.turns.suffix(65).map { turn in
            var input = turn
            input.reasoning = nil
            input.activity = nil
            input.elapsedMS = nil
            input.contextNotes = nil
            input.reused = nil
            input.cachedTokens = nil
            input.webSources = nil
            return input
        }
        request.draft = ""
        request.sources = []
        generation = Task {
            var suggestion: String?
            var checkpoint: String?
            guard !Task.isCancelled else { return }
            do {
                for try await event in provider.stream(request) {
                    guard !Task.isCancelled else { return }
                    switch event.kind {
                    case "checkpoint": checkpoint = event.text
                    case "title":
                        if suggest && !event.text.isEmpty && event.text.count <= 24 { suggestion = event.text }
                    case "window": lastWindow = Int(event.text)
                    case "usage": usage = Int(event.text) ?? 0
                    case "partial": turn.answer = event.text
                    case "answer":
                        guard !event.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                            finish(error: "服务未返回回答")
                            return
                        }
                        if let suggestion, current.title == request.title { current.title = suggestion }
                        current.nativeSession = checkpoint
                        current.turns[index].answer = event.text
                        finish(error: nil)
                        return
                    case "activity": turn.activity = event.text
                    case "summary":
                        let prefix = turn.reasoning.map { $0 + "\n\n" } ?? ""
                        turn.reasoning = String((prefix + event.text).prefix(8000))
                    case "tool":
                        turn.activity = nil
                        turn.tools.append(event.text)
                    case "reused": turn.reused = true
                    case "cache":
                        if let hits = Int(event.text), (0...100_000_000).contains(hits) {
                            turn.cachedTokens = (turn.cachedTokens ?? 0) + hits
                        }
                    case "context":
                        turn.contextNotes = (turn.contextNotes ?? []) + [event.text]
                    case "webSource":
                        if let url = URL(string: event.text), url.scheme == "https", url.host != nil, url.user == nil {
                            turn.webSources = (turn.webSources ?? []) + [event.text]
                        }
                    case "reference":
                        if let ref = SQSource.reference(event.text, titles: titles),
                           !turn.references.contains(where: { $0.noteID == ref.noteID && $0.heading == ref.heading }) {
                            turn.references.append(ref)
                        }
                    case "error": finish(error: event.text); return
                    default: continue
                    }
                    turn.favorite = current.turns[index].favorite
                    current.turns[index] = turn
                }
            } catch { /* Diagnose incomplete streams below, without disclosing process output. */ }
            guard !Task.isCancelled else { return }
            finish(error: "生成中断，请检查本机服务后重试")
        }
    }
}
