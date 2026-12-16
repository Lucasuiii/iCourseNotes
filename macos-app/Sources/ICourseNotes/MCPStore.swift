import Foundation
import Observation

/// Read-only MCP agent integration status and installation state.
@MainActor @Observable
final class MCPStore {
    var mcpStatus: MCPStatusInfo?
    var mcpBusy = false

    func reset() {
        mcpStatus = nil
    }

    func refreshStatus(bridge: Bridge?) async {
        guard let bridge else { return }
        if let info = try? await bridge.run(["mcp-status"], as: MCPStatusInfo.self, timeout: 30) {
            mcpStatus = info
        }
    }

    func install(agent: String? = nil, label: String? = nil, bridge: Bridge?, showToast: (String, Bool) -> Void) async {
        guard let bridge, !mcpBusy else { return }
        mcpBusy = true
        defer { mcpBusy = false }
        do {
            var cmd = ["mcp-install"]
            if let agent { cmd += ["--agent", agent] }
            let info = try await bridge.run(cmd, as: MCPStatusInfo.self, timeout: 30)
            mcpStatus = info
            if let label {
                showToast("已为 \(label) 接入只读笔记 MCP", false)
            } else {
                showToast("已接入 \(info.connectedCount) 个本机 Agent（只读笔记 MCP）", false)
            }
        } catch { showToast(error.localizedDescription, true) }
    }

    func uninstall(agent: String? = nil, label: String? = nil, bridge: Bridge?, showToast: (String, Bool) -> Void) async {
        guard let bridge, !mcpBusy else { return }
        mcpBusy = true
        defer { mcpBusy = false }
        do {
            var cmd = ["mcp-uninstall"]
            if let agent { cmd += ["--agent", agent] }
            let info = try await bridge.run(cmd, as: MCPStatusInfo.self, timeout: 30)
            mcpStatus = info
            if let label {
                showToast("已从 \(label) 移除 iCourseNotes MCP", false)
            } else {
                showToast("已从本机 Agent 移除 iCourseNotes MCP", false)
            }
        } catch { showToast(error.localizedDescription, true) }
    }
}
