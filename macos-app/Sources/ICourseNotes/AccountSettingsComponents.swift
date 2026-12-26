import SwiftUI

struct AccountSettingsCard<Content: View>: View {
    private let content: Content

    init(@ViewBuilder _ content: () -> Content) {
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) { content }
            .frame(maxWidth: .infinity, alignment: .leading).padding(16)
            .background(Color(nsColor: .controlBackgroundColor).opacity(0.82), in: RoundedRectangle(cornerRadius: 15))
            .overlay(RoundedRectangle(cornerRadius: 13).stroke(.primary.opacity(0.08)))
    }
}

struct SettingsActionBar: View {
    let busy: Bool
    let status: String
    let failed: Bool
    let dirty: Bool
    let revertTitle: String
    let saveTitle: String
    let revert: () -> Void
    let save: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            if busy { ProgressView().controlSize(.small) }
            if !status.isEmpty {
                Text(status)
                    .font(.callout)
                    .foregroundStyle(failed ? Color.red : Color.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            } else if dirty {
                Text("有未保存的更改")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }
            Spacer()
            if dirty || !status.isEmpty {
                Button(revertTitle, action: revert).disabled(busy || !dirty)
                Button(saveTitle, action: save).buttonStyle(.borderedProminent).disabled(busy || !dirty)
            }
        }
        .padding(.top, 4)
    }
}
