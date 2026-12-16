import Foundation
import Observation

/// Review/approval, publication queue, GitHub remote diff, and cloud health polling state.
@MainActor @Observable
final class SyncCloudStore {
    var remote: RemoteInfo?
    var remoteError: String?
    var publication: PublicationState?
    var publicationError: String?
    var reprocessing: String?
    var reviewRevision = 0
    var startingPush = false

    var cloud: CloudStatus?
    var cloudError: String?
    var cloudChecking = false

    private var cloudTask: Task<Void, Never>?

    var publicationBusy: Bool {
        publication?.batch?.status == "running" || (publication?.local ?? []).contains {
            ["queued", "validating", "publishing", "mailing", "cleaning", "published"].contains($0.publicationStatus ?? "")
        }
    }

    func stopPolling() {
        cloudTask?.cancel()
        cloudTask = nil
    }

    /// Cloud runs change at most a few times a day: launch, every 15 minutes, and on reactivation.
    func startCloudPolling(bridge: @escaping () -> Bridge?, personal: @escaping () -> Bool) {
        cloudTask?.cancel()
        cloudTask = Task { [weak self] in
            while !Task.isCancelled {
                guard let self else { return }
                await self.refreshCloud(bridge: bridge(), personal: personal())
                await self.checkRemote(bridge: bridge(), personal: personal())
                try? await Task.sleep(for: .seconds(15 * 60))
            }
        }
    }

    func refreshCloudIfStale(after seconds: Double = 300, bridge: Bridge?, personal: Bool) {
        guard !personal else { return }
        let age = cloud.map { Date().timeIntervalSince1970 - $0.checkedAt } ?? .infinity
        if age > seconds {
            Task {
                await refreshCloud(bridge: bridge, personal: personal)
                await checkRemote(bridge: bridge, personal: personal)
            }
        }
    }

    func refreshCloud(bridge: Bridge?, personal: Bool) async {
        guard !personal, let bridge, !cloudChecking else { return }
        cloudChecking = true
        defer { cloudChecking = false }
        do {
            cloud = try await bridge.run(["cloud"], as: CloudStatus.self, timeout: 75)
            cloudError = nil
        } catch {
            cloudError = error.localizedDescription
        }
    }

    func checkRemote(bridge: Bridge?, personal: Bool) async {
        guard !personal, let bridge else { return }
        do {
            remote = try await bridge.run(["remote"], as: RemoteInfo.self, timeout: 90)
            remoteError = nil
        } catch {
            remoteError = error.localizedDescription
        }
    }

    func approve(
        control: String,
        summarySha: String,
        version: String?,
        notes: String,
        bridge: Bridge?,
        showToast: (String, Bool) -> Void,
        refreshPub: () async -> Void
    ) async -> Bool {
        guard let bridge else { return false }
        do {
            let args = ["approve", "--control", control, "--summary-sha256", summarySha, "--confirm", "--notes", notes]
                + (version.map { ["--version", $0] } ?? [])
            let r = try await bridge.run(args, as: ActionResponse.self)
            if r.ok { showToast("已审核通过，可在“同步”页推送", false) }
            else { showToast(r.message ?? r.errorType ?? "审核未保存", true) }
            await refreshPub()
            return r.ok
        } catch {
            showToast(error.localizedDescription, true)
            return false
        }
    }

    func unapprove(_ control: String, bridge: Bridge?, showToast: (String, Bool) -> Void, loadNotes: () async -> Void) async {
        guard let bridge else { return }
        if let r = try? await bridge.run(["unapprove", "--control", control], as: ActionResponse.self), !r.ok {
            showToast(r.message ?? "无法撤回", true)
        }
        await loadNotes()
    }

    func reprocess(
        _ control: String,
        version: String,
        variant: String?,
        stage: String,
        bridge: Bridge?,
        isCurrentProject: (URL) -> Bool,
        clearNoteCache: () -> Void,
        loadNotes: () async -> Void,
        refreshPub: () async -> Void,
        showToast: (String, Bool) -> Void
    ) async {
        guard let bridge, reprocessing == nil else { return }
        reprocessing = control
        defer { reprocessing = nil }
        let args = ["reprocess", "--control", control, "--version", version, "--stage", stage]
            + (variant.map { ["--agy-model", $0] } ?? ["--deepseek"])
        do {
            let result = try await bridge.run(args, as: ActionResponse.self, timeout: 5400)
            guard isCurrentProject(bridge.projectRoot) else { return }
            if !result.ok {
                showToast(result.message ?? "处理未完成，请核对模型调用记录。", true)
                return
            }
            clearNoteCache()
            reviewRevision += 1
            await loadNotes()
            await refreshPub()
            showToast("本机笔记已更新，请重新审核", false)
        } catch {
            showToast(error.localizedDescription, true)
        }
    }

    func dryRun(control: String, bridge: Bridge?, showToast: (String, Bool) -> Void) async -> DryRunResult? {
        guard let bridge else { return nil }
        do {
            let r = try await bridge.run(["push", "--control", control, "--dry-run"], as: ActionResponse.self, timeout: 900)
            if let res = r.result { return res }
            showToast(r.message ?? r.errorType ?? "检查失败", true)
        } catch { showToast(error.localizedDescription, true) }
        return nil
    }

    func compare(control: String, bridge: Bridge?, showToast: (String, Bool) -> Void) async -> CompareResult? {
        guard let bridge else { return nil }
        do { return try await bridge.run(["compare", "--control", control], as: CompareResult.self, timeout: 120) }
        catch {
            showToast(error.localizedDescription, true)
            return nil
        }
    }

    func keepRemote(
        control: String,
        bridge: Bridge?,
        personal: Bool,
        showToast: (String, Bool) -> Void,
        loadNotes: () async -> Void
    ) async {
        guard let bridge else { return }
        do {
            let r = try await bridge.run(["keep-remote", "--control", control], as: ActionResponse.self, timeout: 120)
            r.ok ? showToast("已保留云端版本，本机结果不会写入 data", false)
                 : showToast(r.message ?? r.errorType ?? "操作失败", true)
        } catch { showToast(error.localizedDescription, true) }
        await loadNotes()
        await checkRemote(bridge: bridge, personal: personal)
    }

    func refreshPublication(
        bridge: Bridge?,
        personal: Bool,
        isCurrentProject: (URL) -> Bool,
        syncNotes: () async -> Void,
        showToast: (String, Bool) -> Void
    ) async {
        guard !personal, let bridge else { return }
        do {
            let previous = publication
            let fresh = try await bridge.run(["push-batch-status"], as: PublicationState.self)
            guard !Task.isCancelled, isCurrentProject(bridge.projectRoot) else { return }
            if publication != fresh {
                publication = fresh
            }
            if publicationError != nil { publicationError = nil }
            let batchFinished = previous?.batch?.status == "running" && fresh.batch?.status != "running"
            let newlyCompleted = fresh.local.contains { row in
                row.publicationStatus == "completed" && previous?.local.first { $0.control == row.control }?.publicationStatus != "completed"
            }
            if batchFinished {
                let done = fresh.batch?.items.filter { $0.status == "completed" }.count ?? 0
                showToast("批量推送已结束，成功 \(done)/\(fresh.batch?.items.count ?? 0) 堂", fresh.batch?.status != "completed")
            }
            if previous != nil && newlyCompleted {
                await syncNotes()
                await checkRemote(bridge: bridge, personal: personal)
            }
        } catch {
            guard !Task.isCancelled, isCurrentProject(bridge.projectRoot) else { return }
            // Keep the last safe snapshot, but say that it is old.
            publicationError = error.localizedDescription
        }
    }

    func pushMany(
        _ items: [BatchPushItem],
        email: Bool,
        bridge: Bridge?,
        showToast: (String, Bool) -> Void,
        refreshPub: () async -> Void
    ) async -> Bool {
        guard let bridge, !startingPush else { return false }
        startingPush = true
        defer { startingPush = false }
        do {
            let encoder = JSONEncoder()
            encoder.keyEncodingStrategy = .convertToSnakeCase
            let encoded = String(data: try encoder.encode(items), encoding: .utf8)!
            var args = ["push-many", "--items", encoded]
            if email { args.append("--email") }
            let result = try await bridge.run(args, as: ActionResponse.self)
            guard result.ok else {
                showToast(result.message ?? result.errorType ?? "批量推送未开始", true)
                return false
            }
            showToast("已加入推送队列，共 \(items.count) 堂", false)
            await refreshPub()
            return true
        } catch {
            showToast(error.localizedDescription, true)
            return false
        }
    }

    func push(
        control: String,
        email: Bool,
        overwrite: String? = nil,
        bridge: Bridge?,
        showToast: (String, Bool) -> Void,
        refreshPub: () async -> Void
    ) async {
        guard let bridge else { return }
        var args = ["push", "--control", control]
        if email { args.append("--email") }
        if let overwrite { args += ["--overwrite-remote", overwrite] }
        do {
            let r = try await bridge.run(args, as: ActionResponse.self)
            guard r.ok else {
                showToast(r.message ?? r.errorType ?? "推送未开始", true)
                return
            }
            showToast("开始推送", false)
            await refreshPub()
        } catch { showToast(error.localizedDescription, true) }
    }
}
