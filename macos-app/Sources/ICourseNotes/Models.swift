import Foundation

struct BridgeError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

struct StatusResponse: Decodable {
    let ok: Bool
    let time: Double?
    let latestControl: String?
    let queues: [QueueInfo]?
    let workerActive: Bool?
    let cryptoError: String?
    let source: SourceInfo?
    let freeDiskGib: Double?
    let history: [PerfPoint]?
    let externalSummariesReady: [ExternalSummaryReady]?

    /// Compares everything that affects the UI (ignoring polling timestamp `time` and sub-0.1 GiB disk noise).
    func hasMeaningfulChange(from old: StatusResponse?) -> Bool {
        guard let old else { return true }
        if ok != old.ok || latestControl != old.latestControl || workerActive != old.workerActive ||
           cryptoError != old.cryptoError || source != old.source ||
           queues != old.queues || history != old.history ||
           externalSummariesReady != old.externalSummariesReady {
            return true
        }
        let a = freeDiskGib.map { Int(($0 * 10).rounded()) }
        let b = old.freeDiskGib.map { Int(($0 * 10).rounded()) }
        return a != b
    }
}

struct ExternalSummaryReady: Decodable, Equatable {
    let control: String
    let readyAt: Double
}

struct ExternalSummaryImport: Decodable {
    let ok: Bool
    let changed: Bool?
    let subId: String?
    let message: String?
    let errorType: String?
}

struct SourceInfo: Decodable, Equatable { let path: String?; let sha: String? }

struct QueueInfo: Decodable, Identifiable, Hashable {
    var id: String { control }
    let control: String
    let name: String
    let status: String
    let started: Double?
    let finished: Double?
    let currentSubId: String?
    let coordinatorAlive: Bool
    let pauseRequested: Bool
    let appManaged: Bool
    let errorType: String?
    let lectures: [LectureRun]

    var startedDate: Date? { started.map { Date(timeIntervalSince1970: $0) } }
    var isRunning: Bool { coordinatorAlive && status == "running" }
    var canResume: Bool {
        appManaged && !coordinatorAlive && (
            lectures.contains { $0.status == "paused" || $0.status == "interrupted" } ||
            (["not_started", "interrupted", "paused"].contains(status) && lectures.contains {
                $0.status == "pending" || ($0.agyModel != nil && $0.status == "transcript_ready")
            })
        )
    }
    var canRetryFailed: Bool {
        appManaged && !coordinatorAlive && lectures.contains { $0.status == "failed" }
    }
}

struct LectureRun: Decodable, Identifiable, Hashable {
    var id: String { subId }
    let courseId: String
    let subId: String
    let courseTitle: String?
    let date: String?
    let title: String?
    let control: String
    let output: String?
    let status: String
    let transcriptOnly: Bool?
    let agyModel: String?
    let summaryVersion: String?
    let summaryError: String?
    let handoutStatus: String?
    let phase: String?
    let errorType: String?
    let dataCommit: String?
    let emailStatus: String?
    let cleanupComplete: Bool?
    let savedBlocks: Double?
    let plannedBlocks: Double?
    let stage: String?
    let audioSeconds: Double?
    let missingSeconds: Double?
    let checkpointTime: Double?
    let runtimeErrorType: String?
    let failureReason: String?
    let supersededBy: String?
    let workerAlive: Bool?
    let safeToPause: Bool?
    let performance: PerfPoint?
    let publication: PublicationInfo?
    let remaining: Double?
    let attemptStarted: Double?
    let acquisitionProgress: AcquisitionProgress?

    var fraction: Double? {
        guard let s = savedBlocks, let p = plannedBlocks, p > 0 else { return nil }
        return min(1, s / p)
    }

    /// Plain-language reason for a stopped lecture, when the backend could classify it.
    var failureExplanation: String? {
        if status == "superseded" {
            return "这次失败的识别已由新任务用当前代码重新识别；原检查点和音频保留在原目录。"
        }
        if status == "interrupted" {
            return "识别进程已退出。点「继续」检查断点，可能已发出的云端请求不会自动重放。"
        }
        guard ["failed", "paused"].contains(status) else { return nil }
        if let summaryError { return summaryError }
        switch failureReason {
        case "no_speech_old_downmix": return "所有识别块都是空的：旧版本把双声道混成单声道时，反相录音会互相抵消。续跑只能沿用旧代码，请点“检查新回放”重新选择这堂课，用当前代码从头识别。"
        case "no_speech": return "所有识别块都是空的：录音里没有识别到语音。"
        default:
            guard status == "failed" else { return nil }
            switch stage ?? phase {
            case "authentication": return "请在设置中验证校园登录后重试。"
            case "acquisition", "source_selection": return "请确认回放可播放并检查网络，然后重试本课次。"
            case "asr", "vad", "gpu_wait": return "请检查模型、可用内存和剩余空间，再从检查点重试。"
            case "summary", "agy_summary": return "请检查 AI 服务与额度。转录已保留，重试前请核对上一次请求状态。"
            default: return "请先打开设置中的「存储与诊断」检查运行环境，再重试本课次。"
            }
        }
    }
}

struct AcquisitionProgress: Decodable, Hashable {
    let step: String
    let started: Double
    let updated: Double
    let decodedBytes: Double?

    var title: String {
        switch step {
        case "authentication": return "正在登录校园"
        case "source_selection": return "正在核对回放课次"
        case "waiting_slot": return "正在等待音频获取"
        case "playback_url": return "正在获取回放地址"
        case "aac_probe": return "正在检查 AAC 音轨"
        case "aac_decode": return "正在拉取并解码 AAC"
        case "mp4_prepare": return "正在准备从 MP4 获取音频"
        case "mp4_fallback": return "AAC 不适用，改从 MP4 获取音频"
        case "mp4_decode": return "正在从 MP4 解码音频"
        case "audio_validation": return "正在校验音频"
        default: return "正在解码音频"
        }
    }
}

struct PublicationInfo: Decodable, Hashable {
    let status: String?
    let errorType: String?
    let notesCommit: String?
    let dataCommit: String?
    let emailStatus: String?
    let cleanupComplete: Bool?
}

struct PerfPoint: Decodable, Hashable {
    let time: Double?
    let gpuActivePercent: Double?
    let systemWatts: Double?
    let gpuWatts: Double?
    let ramGib: Double?
    let swapGib: Double?
    let savedBlocks: Double?
    let plannedBlocks: Double?
}

// MARK: scan

enum SummaryProvider: String, CaseIterable, Identifiable {
    case deepSeek = "DeepSeek"
    case gemini = "Gemini"

    var id: Self { self }
}

enum GeminiModel: String, CaseIterable, Identifiable {
    case hydrogen, neon, carbon

    var id: Self { self }
    var title: String { rawValue.capitalized }
    var efforts: [GeminiEffort] {
        self == .carbon ? [.low, .medium, .high] : GeminiEffort.allCases
    }

    func variant(_ effort: GeminiEffort) -> String {
        let selected = efforts.contains(effort) ? effort : .medium
        return "gemini-4-\(rawValue)-\(selected.rawValue)"
    }
}

enum GeminiEffort: String, CaseIterable, Identifiable {
    case low, medium, high, xhigh

    var id: Self { self }
    var title: String { self == .xhigh ? "Extra" : rawValue.capitalized }
}

struct RecognitionOptions: Equatable {
    var lowMemory: Bool
    var gemini: GeminiModel
    var effort: GeminiEffort

    init(defaults: UserDefaults = .standard) {
        lowMemory = defaults.bool(forKey: "qwenLowMemory")
        gemini = defaults.string(forKey: "recognitionGeminiModel").flatMap(GeminiModel.init(rawValue:)) ?? .hydrogen
        effort = defaults.string(forKey: "recognitionGeminiEffort").flatMap(GeminiEffort.init(rawValue:)) ?? .medium
        normalize()
    }

    mutating func normalize() {
        if !gemini.efforts.contains(effort) { effort = .medium }
    }

    func save(defaults: UserDefaults = .standard) {
        defaults.set(lowMemory, forKey: "qwenLowMemory")
        defaults.set(gemini.rawValue, forKey: "recognitionGeminiModel")
        defaults.set(effort.rawValue, forKey: "recognitionGeminiEffort")
    }
}

struct InventoryResponse: Decodable {
    let temporaryCourses: Bool?
    let supportsEightLanes: Bool?
    let ok: Bool
    let control: String?
    let today: String?
    let mode: String?
    let baselineRevision: String?
    let started: Bool?
    let scannedAt: Double?
    let ready: [InventoryLecture]?
    let deferred: [InventoryLecture]?
    let courses: [InventoryCourse]?
    let errorType: String?
    let message: String?
}

struct InventoryLecture: Decodable, Identifiable, Hashable {
    var id: String { subId }
    let courseId: String
    let courseTitle: String
    let subId: String
    let title: String?
    let date: String
    let selectable: Bool?
    let localRestart: Bool?
    let localExisting: Bool?
    let hasLocalTranscript: Bool?
    let resourceError: String?
    let localControls: [LocalControl]?
}

struct LocalControl: Decodable, Hashable { let control: String; let status: String }

struct InventoryCourse: Decodable, Identifiable, Hashable {
    var id: String { courseId }
    let courseId: String
    let courseTitle: String
    let lectures: [CourseLecture]
}

struct CourseLecture: Decodable, Hashable, Identifiable {
    var id: String { subId }
    let subId: String
    let title: String?
    let date: String?
    let available: Bool?
    let hasSummary: Bool?
    let deleted: Bool?
    let sessionSelected: Bool?
    let localNotNeeded: Bool?
    let localPending: Bool?
}

// MARK: notes

struct NotesList: Decodable, Equatable {
    let ok: Bool
    let revision: String?
    let syncedAt: Double?
    let lectures: [NoteIndex]?
    let local: [LocalNoteIndex]?
}

struct NoteIndex: Decodable, Hashable, Identifiable {
    var id: String { subId }
    let subId: String
    let courseId: String
    let courseTitle: String
    let date: String?
    let title: String?
    let emailed: Bool?
    let figures: Int?
    let transcriptChars: Int?
    let summaryChars: Int?
    let term: String?
    let termLabel: String?
    let source: String?
    let order: Int?
    let summaryVersion: String?
}

struct LocalNoteIndex: Decodable, Hashable, Identifiable {
    var id: String { control }
    let subId: String
    let courseId: String
    let courseTitle: String
    let date: String?
    let title: String?
    let control: String
    let status: String?
    let dataCommit: String?
    let approved: Bool?
    let approvedAt: Double?
    let appManaged: Bool?
    let publicationStatus: String?
    let publicationError: String?
    let publicationMessage: String?
    let publicationPhase: String?
    let publicationRetryable: Bool?
    let notesCommit: String?
    let emailStatus: String?
    let updated: Double?
    let term: String?
    let termLabel: String?
    let publicationConflict: Bool?
}

struct CompareSide: Decodable {
    let hasSummary: Bool?
    let deleted: Bool?
    let emailed: Bool?
    let summarySha256: String?
    let summaryChars: Int?
    let transcriptChars: Int?
    let summaryModel: String?
    let processedAt: String?
    let figures: Int?
    let review: String?
    let figuresStatus: String?
}

struct CompareResult: Decodable {
    let ok: Bool
    let revision: String?
    let conflict: Bool
    let remote: CompareSide?
    let local: CompareSide?
}

struct RemoteInfo: Decodable {
    let ok: Bool
    let repository: String?
    let remoteHead: String?
    let cachedRevision: String?
    let syncedAt: Double?
    let upToDate: Bool
    let checkedAt: Double?
    let local: [LocalNoteIndex]?
}

/// Unified row for the notes browser.
struct NoteRow: Hashable, Identifiable, Sendable {
    static func readerID(_ reference: String) -> String {
        let parts = reference.split(separator: ":", maxSplits: 1)
        guard parts.count == 2 else { return reference }
        switch parts[0] {
        case "data": return "d" + parts[1]
        case "archive": return "a" + parts[1]
        case "mac-local": return "l" + parts[1]
        case "external": return "g" + parts[1]
        default: return reference
        }
    }

    enum Source: Hashable, Sendable { case data, archive, external, local(control: String) }
    var id: String { (isExternal ? "g" : isArchive ? "a" : isLocal ? "l" : "d") + subId }
    let subId: String
    let courseId: String
    let courseTitle: String
    let date: String
    let title: String
    let source: Source
    let status: String?
    let figures: Int?
    let emailed: Bool
    var approved = false
    var term = ""
    var termLabel = "其他"
    var archiveOrder: Int?
    var summaryVersion: String?

    var isLocal: Bool { if case .local = source { return true } else { return false } }
    var isArchive: Bool { source == .archive }
    var isExternal: Bool { source == .external }
    var control: String? { if case .local(let c) = source { return c } else { return nil } }
}

struct SyncPartStatus: Decodable, Equatable {
    let ok: Bool
    let status: String
    let message: String?
    let errorType: String?
    let lectures: Int?
    let written: Int?
    let reused: Int?
    let count: Int?
    let added: Int?
    let updated: Int?
    let conflicts: [String]?
}

struct ActionResponse: Decodable {
    let ok: Bool
    let message: String?
    let errorType: String?
    let needsConfirmation: Bool?
    let afterCurrent: Bool?
    let stage: String?
    let started: Bool?
    let pid: Int?
    let revision: String?
    let lectures: AnyCount?
    let dryRun: Bool?
    let result: DryRunResult?
    let partialFailure: Bool?
    let failedItems: [String]?
    let notes: SyncPartStatus?
    let annotations: SyncPartStatus?
    let titles: SyncPartStatus?
}

/// `lectures` is a count for notes-sync and a list for start.
enum AnyCount: Decodable {
    case count(Int), other
    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if let n = try? c.decode(Int.self) { self = .count(n) } else { self = .other }
    }
}

struct DryRunResult: Decodable {
    let status: String?
    let base: String?
    let blocks: Int?
    let figures: Int?
    let summaryReviewStatus: String?
    let scopeVerified: Bool?
    let errorType: String?
    let detail: String?
}

// MARK: display helpers

enum Labels {
    static func status(_ s: String?) -> String {
        switch s ?? "" {
        case "pending": return "排队中"
        case "starting": return "启动中"
        case "running": return "识别中"
        case "paused": return "已暂停"
        case "failed": return "失败"
        case "no_content": return "无可整理内容"
        case "superseded": return "已重新识别"
        case "publication_failed": return "发布失败"
        case "awaiting_content_review", "awaiting_review": return "待审核"
        case "transcript_ready": return "转录已完成"
        case "agy_summary": return "Gemini 成稿"
        case "awaiting_publication": return "待发布"
        case "publishing": return "发布中"
        case "published", "delivered": return "已发布"
        case "completed", "completed_editorial", "complete": return "已完成"
        case "not_needed": return "无需处理"
        case "blocked_resource": return "资源不可用"
        case "finished_with_failures": return "部分失败"
        case "coordinator_failed": return "协调器失败"
        case "cancelled": return "已取消"
        case "interrupted": return "意外中断"
        case "awaiting_resources", "no_new_available_lectures": return "无可用回放"
        case "not_started": return "未启动"
        default: return s ?? "—"
        }
    }

    static func stage(_ s: String?) -> String {
        switch s ?? "" {
        case "starting": return "准备"
        case "authentication": return "校园登录"
        case "source_selection": return "选择媒体源"
        case "acquisition": return "获取音频"
        case "vad": return "语音切分"
        case "ppt": return "课件 OCR"
        case "gpu_wait": return "等待 GPU"
        case "asr": return "本机识别"
        case "asr_fallback": return "缺口补救"
        case "transcript_ready": return "转录已完成"
        case "summary": return "摘要与复核"
        case "candidate_validation": return "候选校验"
        case "content_validation": return "导出审核材料"
        case "independent_review": return "等待人工审核"
        case "complete": return "完成"
        case "publication": return "发布"
        case "editorial_delivery": return "交付"
        case "cleanup": return "清理"
        default: return s ?? "—"
        }
    }

    static func publication(_ s: String?) -> String {
        switch s ?? "" {
        case "queued": return "等待推送"
        case "validating": return "校验中"
        case "publishing": return "推送中"
        case "published": return "已推送，回读完成"
        case "mailing": return "发送邮件"
        case "cleaning": return "清理中间文件"
        case "completed": return "已完成"
        case "failed": return "失败"
        default: return s ?? "—"
        }
    }

    static func duration(_ seconds: Double?) -> String {
        guard let s = seconds, s.isFinite else { return "—" }
        let m = Int(s) / 60
        return m >= 60 ? "\(m / 60) 小时 \(m % 60) 分" : "\(m) 分钟"
    }
}

struct BatchPushItem: Encodable {
    let control: String
    let summarySha256: String
    let overwriteRemoteSha256: String?
}

struct PushBatchItem: Decodable, Identifiable, Equatable {
    var id: String { control }
    let control: String
    let courseTitle: String
    let date: String
    let status: String
    let errorType: String?
    let message: String?
}

struct PushBatchState: Decodable, Equatable {
    let status: String
    let items: [PushBatchItem]
}

struct PublicationState: Decodable, Equatable {
    let ok: Bool
    let batch: PushBatchState?
    let local: [LocalNoteIndex]
}

// MARK: cloud daily check

struct CloudRun: Decodable, Hashable, Identifiable {
    let id: Int
    let status: String?
    let conclusion: String?
    let event: String?
    let created: Double?
    let updated: Double?
    let url: String?
    let failedJobs: [String]?
    /// Planning and finalization succeeded, but some lecture failed; the rest were published.
    let partial: Bool?
}

struct CloudStatus: Decodable {
    let ok: Bool
    let checkedAt: Double
    /// running · ok · partial · failing · stale (no working run for over 26 h)
    let health: String
    let consecutiveFailures: Int
    let lastSuccessAt: Double?
    let latest: CloudRun?
    let runs: [CloudRun]
}

// MARK: MCP agent access

struct MCPAgentStatus: Decodable, Identifiable, Equatable {
    let id: String
    let name: String
    let format: String
    let detected: Bool
    let configured: Bool
    let upToDate: Bool
    let configError: String?
    let configPath: String
    let shortPath: String
}

struct MCPStatusInfo: Decodable, Equatable {
    let ok: Bool
    let serverAvailable: Bool
    let pythonAvailable: Bool
    let configured: Bool
    let upToDate: Bool
    let configError: String?
    let configPath: String
    let serverPath: String
    let notesCount: Int
    let connectedCount: Int
    let upToDateCount: Int
    let detectedCount: Int
    let snippetJson: String
    let snippetToml: String
    let agents: [MCPAgentStatus]
}

// MARK: personal annotations

struct NoteAnnotation: Codable, Hashable, Identifiable, Sendable {
    let id: String
    let lectureKey: String
    let noteId: String?
    let courseId: String?
    let courseTitle: String?
    let lectureTitle: String?
    let date: String?
    let termLabel: String?
    let kind: String
    let heading: String?
    let quote: String
    let prefix: String?
    let suffix: String?
    let formulaTex: String?
    let tag: String?
    let priority: Int?
    let labels: [String]?
    let links: [String]?
    struct PassageReference: Codable, Hashable, Sendable {
        let noteId, heading, anchor, caption, excerpt: String
    }
    let passages: [PassageReference]?
    var level: Int { priority ?? (tag == "考试重点" ? 1 : 0) }
    var pending: Bool { ["待复习", "没看懂", "需要重做"].contains(tag ?? "") }
    var displayTag: String {
        let importance = level == 2 ? "★★ 核心" : (level == 1 ? "★ 重点" : "")
        let status = pending ? "待复习" : (tag == "已掌握" ? "已掌握" : "")
        return ([importance, status] + (labels ?? []).map { "#" + $0 })
            .filter { !$0.isEmpty }.joined(separator: " · ")
    }
    let note: String?
    let createdAt: Double?
    let updatedAt: Double?

    static func encodeSnakeCase(_ items: [NoteAnnotation]) -> String {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        guard let data = try? encoder.encode(items), let json = String(data: data, encoding: .utf8) else {
            return "[]"
        }
        return json
    }
}

struct AnnotationsListResponse: Decodable {
    let ok: Bool
    let annotations: [NoteAnnotation]?
}

struct AnnotationUpsertResponse: Decodable {
    let ok: Bool
    let annotation: NoteAnnotation?
    let message: String?
    let errorType: String?
}
