import SwiftUI

struct WorkbenchScreen: View {
    @Environment(AppModel.self) private var model

    private var recognizeTitle: String {
        let count = model.inventory?.ready?.filter { $0.selectable == true }.count ?? 0
        return count > 0 ? "识别 \(count)" : "识别"
    }

    private var syncTitle: String {
        let pending = model.notes?.local?.filter { $0.approved == true && $0.publicationStatus == nil }.count ?? 0
        return pending > 0 ? "同步 \(pending)" : "同步"
    }

    private func tab(_ value: WorkbenchTab, _ title: String, icon: String) -> some View {
        let selected = model.workbenchTab == value
        let accent = AppTheme.accent(for: model.accent)
        return Button { model.workbenchTab = value } label: {
            Label(title, systemImage: icon)
                .font(.body.weight(selected ? .semibold : .regular))
                .foregroundStyle(selected ? accent : .secondary)
                .padding(.horizontal, 4).frame(height: 42)
                .contentShape(Rectangle())
                .overlay(alignment: .bottom) {
                    if selected { Capsule().fill(accent).frame(height: 2) }
                }
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    var body: some View {
        VStack(spacing: 0) {
            if !model.personal {
                HStack(spacing: 24) {
                    tab(.recognize, recognizeTitle, icon: "waveform")
                    tab(.sync, syncTitle, icon: "arrow.triangle.2.circlepath")
                    Spacer()
                }
                .background(alignment: .bottom) { Divider() }
                .padding(.horizontal, 32).padding(.top, 8)
                .frame(maxWidth: model.currentQueue?.coordinatorAlive == true ? 880 : 720)
            }
            if !model.personal && model.workbenchTab == .sync {
                SyncScreen()
            } else {
                RecognizeScreen()
            }
        }
        .background(AppTheme.paperBackground)
        .navigationTitle("")
        .onAppear { model.refreshPollIfStale() }
    }
}
