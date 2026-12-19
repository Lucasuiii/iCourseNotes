import SwiftUI

struct WorkbenchScreen: View {
    @Environment(AppModel.self) private var model

    @Binding var retainSettings: Bool
    let switchWorkspace: (Bool) -> Void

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
        return Button { model.showWorkbench(value) } label: {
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
            HStack(spacing: 24) {
                tab(.recognize, recognizeTitle, icon: "waveform")
                if !model.personal {
                    tab(.sync, syncTitle, icon: "arrow.triangle.2.circlepath")
                }
                tab(.settings, "设置", icon: "gearshape")
                Spacer()
            }
            .background(alignment: .bottom) { Divider() }
            .padding(.horizontal, 32).padding(.top, 8)
            .frame(maxWidth: 880)

            ZStack {
                if model.section == .workbench {
                    switch model.workbenchTab {
                    case .recognize: RecognizeScreen()
                    case .sync: SyncScreen()
                    case .settings: EmptyView()
                    }
                }
                // Preserve edits across navigation, without loading credentials on reader startup.
                let visible = model.section == .workbench && model.workbenchTab == .settings
                if visible || retainSettings {
                    AccountSettings(model: model, retainDraft: $retainSettings, switchWorkspace: switchWorkspace)
                        .opacity(visible ? 1 : 0)
                        .disabled(!visible)
                        .allowsHitTesting(visible)
                        .accessibilityHidden(!visible)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(AppTheme.paperBackground)
        .navigationTitle("")
        .onChange(of: model.section, initial: true) { _, section in
            if section == .workbench { model.refreshPollIfStale() }
        }
    }
}
