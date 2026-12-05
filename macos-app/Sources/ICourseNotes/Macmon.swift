import Foundation
import Observation

struct HardwareSample: Identifiable, Hashable, Sendable {
    var id: Date { time }
    let time: Date
    let gpuPercent: Double
    let cpuPercent: Double
    let systemWatts: Double
    let gpuWatts: Double
    let cpuWatts: Double
    let aneWatts: Double
    let ramGib: Double
    let ramTotalGib: Double
    let swapGib: Double
    let gpuTemp: Double?
    let cpuTemp: Double?
    let gpuMHz: Double?
}

/// Parses `macmon pipe` NDJSON lines off the main actor.
private final class MacmonStreamParser: @unchecked Sendable {
    private let queue = DispatchQueue(label: "icoursenotes.macmon.parser", qos: .utility)
    private var buffer = Data()

    func ingest(_ data: Data, onBatch: @escaping @Sendable ([HardwareSample], String?) -> Void) {
        queue.async { [weak self] in
            guard let self else { return }
            self.buffer.append(data)
            var parsed: [HardwareSample] = []
            var detectedChip: String?
            while let nl = self.buffer.firstIndex(of: 0x0A) {
                let line = Data(self.buffer[self.buffer.startIndex..<nl])
                self.buffer.removeSubrange(self.buffer.startIndex...nl)
                if let (sample, chip) = Self.parse(line) {
                    parsed.append(sample)
                    if detectedChip == nil, let chip { detectedChip = chip }
                }
            }
            if !parsed.isEmpty || detectedChip != nil {
                onBatch(parsed, detectedChip)
            }
        }
    }

    func reset() {
        queue.async { [weak self] in self?.buffer.removeAll(keepingCapacity: false) }
    }

    private static func parse(_ data: Data) -> (HardwareSample, String?)? {
        guard let o = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        func d(_ k: String, _ src: [String: Any]? = nil) -> Double? { ((src ?? o)[k] as? NSNumber)?.doubleValue }
        let mem = o["memory"] as? [String: Any] ?? [:]
        let temp = o["temp"] as? [String: Any] ?? [:]
        var detectedChip: String?
        if let soc = o["soc"] as? [String: Any] {
            let name = soc["chip_name"] as? String ?? "Apple Silicon"
            let gb = (soc["memory_gb"] as? NSNumber)?.intValue
            detectedChip = gb.map { "\(name) · \($0) GB" } ?? name
        }
        let gib = 1_073_741_824.0
        let sample = HardwareSample(
            time: Date(),
            gpuPercent: (d("gpu_active_ratio") ?? 0) * 100,
            cpuPercent: (d("cpu_active_ratio") ?? ((d("pcpu_active_ratio") ?? 0))) * 100,
            systemWatts: d("sys_power") ?? 0,
            gpuWatts: d("gpu_power") ?? 0,
            cpuWatts: d("cpu_power") ?? 0,
            aneWatts: d("ane_power") ?? 0,
            ramGib: (d("ram_usage", mem) ?? 0) / gib,
            ramTotalGib: (d("ram_total", mem) ?? 0) / gib,
            swapGib: (d("swap_usage", mem) ?? 0) / gib,
            gpuTemp: d("gpu_temp_avg", temp),
            cpuTemp: d("cpu_temp_avg", temp),
            gpuMHz: d("gpu_freq_mhz"))
        return (sample, detectedChip)
    }
}

/// Streams `macmon pipe` (one JSON object per line) and keeps one hour of history.
@MainActor @Observable
final class Macmon {
    private(set) var samples: [HardwareSample] = []
    private(set) var latest: HardwareSample?
    private(set) var chip: String = ""
    private(set) var error: String?
    @ObservationIgnored private var history: [HardwareSample] = []
    @ObservationIgnored private var publishing = false
    @ObservationIgnored private var process: Process?
    @ObservationIgnored private let parser = MacmonStreamParser()

    static let path = "/opt/homebrew/bin/macmon"

    func setPublishing(_ active: Bool) {
        guard publishing != active else { return }
        publishing = active
        if active {
            latest = history.last
            samples = history
        }
    }

    func start() {
        guard process == nil else { return }
        if chip.isEmpty {
            var size = 0
            sysctlbyname("machdep.cpu.brand_string", nil, &size, nil, 0)
            var buf = [CChar](repeating: 0, count: max(size, 1))
            sysctlbyname("machdep.cpu.brand_string", &buf, &size, nil, 0)
            let gb = Int(ProcessInfo.processInfo.physicalMemory / 1_073_741_824)
            chip = "\(String(cString: buf)) · \(gb) GB"
        }
        guard FileManager.default.isExecutableFile(atPath: Self.path) else {
            error = "未找到 macmon（/opt/homebrew/bin/macmon）"
            return
        }
        parser.reset()
        let p = Process()
        p.executableURL = URL(fileURLWithPath: Self.path)
        p.arguments = ["pipe", "-i", "1000"]
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = FileHandle.nullDevice
        let streamParser = parser
        pipe.fileHandleForReading.readabilityHandler = { [weak self] h in
            let data = h.availableData
            guard !data.isEmpty else { return }
            let target = self
            streamParser.ingest(data) { batch, detectedChip in
                Task { @MainActor in
                    target?.append(batch, detectedChip: detectedChip)
                }
            }
        }
        p.terminationHandler = { [weak self] _ in
            Task { @MainActor in
                self?.process = nil
                self?.error = "macmon 已退出"
            }
        }
        do {
            try p.run()
            process = p
            error = nil
        } catch {
            self.error = "macmon 启动失败"
        }
    }

    func stop() {
        process?.terminate()
        process = nil
    }

    private func append(_ batch: [HardwareSample], detectedChip: String?) {
        if chip.isEmpty, let detectedChip { chip = detectedChip }
        guard !batch.isEmpty else { return }
        history.append(contentsOf: batch)
        let cutoff = Date().addingTimeInterval(-3600)
        if let first = history.first, first.time < cutoff {
            history.removeAll { $0.time < cutoff }
        }
        if publishing {
            latest = history.last
            samples = history
        }
    }
}
