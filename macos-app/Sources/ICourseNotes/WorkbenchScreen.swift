import SwiftUI

struct WorkbenchScreen: View {
    @Environment(AppModel.self) private var model
    @AppStorage("notesSidebarWidth") private var sidebarWidth = 224.0
    @Binding var retainSettings: Bool
    let switchWorkspace: (Bool) -> Void

    private func link(_ tab: WorkbenchTab, _ title: String, _ icon: String, count: Int = 0) -> some View {
        let selected = model.workbenchTab == tab
        let accent = AppTheme.accent(for: model.accent)
        return Button { model.showWorkbench(tab) } label: {
            HStack(spacing: 10) {
                Image(systemName: icon).font(.system(size: 15)).frame(width: 21).foregroundStyle(accent)
                Text(title).font(.system(size: 14, weight: selected ? .semibold : .regular))
                Spacer()
                if count > 0 {
                    Text(String(count)).monospacedDigit().font(.caption.weight(.medium))
                        .padding(.horizontal, 7).padding(.vertical, 2).background(.quaternary, in: Capsule())
                }
            }
            .padding(.horizontal, 10).frame(height: 36)
            .background(selected ? accent.opacity(0.15) : .clear, in: RoundedRectangle(cornerRadius: 8))
            .contentShape(Rectangle())
        }.buttonStyle(.plain).accessibilityAddTraits(selected ? .isSelected : [])
    }

    private var navigation: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text("工作台").font(.system(size: 18, weight: .bold)).padding(.leading, 10).padding(.bottom, 16)
            link(.recognize, "识别", "waveform", count: model.inventory?.ready?.filter { $0.selectable == true }.count ?? 0)
            if !model.personal {
                link(.sync, "同步", "arrow.triangle.2.circlepath",
                     count: model.notes?.local?.filter { $0.approved == true && $0.publicationStatus == nil }.count ?? 0)
            }
            link(.materials, "课程资料", "folder")
            Text("配置").font(.callout.weight(.medium)).foregroundStyle(.secondary)
                .padding(.leading, 10).padding(.top, 24).padding(.bottom, 4)
            link(.api, "AI 服务", "sparkles")
            link(.courses, "课程订阅", "books.vertical")
            link(.prompts, "摘要风格", "text.alignleft")
            Spacer()
            link(.settings, "设置", "gearshape")
            Divider().padding(.vertical, 8)
            Label(model.personal ? "个人工作区" : "项目工作区", systemImage: model.personal ? "internaldrive" : "folder.badge.gearshape")
                .foregroundStyle(.secondary).padding(.leading, 10)
        }
        .padding(.horizontal, 12).padding(.vertical, 18)
        .frame(width: min(280, max(200, sidebarWidth)))
        .background(AppTheme.sidebarBackground)
    }

    var body: some View {
        HStack(spacing: 0) {
            navigation
            Divider()
            ZStack {
                if model.section == .workbench {
                    switch model.workbenchTab {
                    case .recognize: RecognizeScreen()
                    case .sync: SyncScreen()
                    case .materials: MaterialsLibrary()
                    default: EmptyView()
                    }
                }
                let visible = model.section == .workbench && model.workbenchTab.isConfiguration
                if visible || retainSettings {
                    AccountSettings(model: model, retainDraft: $retainSettings, switchWorkspace: switchWorkspace)
                        .opacity(visible ? 1 : 0)
                        .disabled(!visible)
                        .allowsHitTesting(visible)
                        .accessibilityHidden(!visible)
                }
            }.frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(AppTheme.paperBackground)
        .navigationTitle("")
        .onChange(of: model.section, initial: true) { _, section in
            if section == .workbench { model.refreshPollIfStale() }
        }
    }
}

private struct MaterialsLibrary: View {
    @Environment(AppModel.self) private var model

    private struct Course: Identifiable {
        let id: String
        let title: String
        let term: String
    }

    private var courses: [Course] {
        var seen = Set<String>()
        var result: [Course] = []
        for row in model.noteRows where !row.courseId.isEmpty && seen.insert(row.courseId).inserted {
            result.append(Course(id: row.courseId, title: row.courseTitle, term: row.termLabel))
        }
        for row in model.inventory?.ready ?? [] where !row.courseId.isEmpty && seen.insert(row.courseId).inserted {
            result.append(Course(id: row.courseId, title: row.courseTitle, term: "新回放"))
        }
        return result
    }

    var body: some View {
        let entries = courses
        let target = model.materialCourseID ?? model.selectedNote?.courseId
        if let current = entries.first(where: { $0.id == target }) ?? entries.first, let bridge = model.bridge {
            VStack(spacing: 0) {
                HStack {
                    Text("课程资料").font(.system(size: 24, weight: .semibold))
                    Spacer()
                    Picker("课程", selection: Binding(get: { current.id }, set: { model.materialCourseID = $0 })) {
                        ForEach(entries) { entry in
                            Text(entry.term + " · " + entry.title).tag(entry.id)
                        }
                    }.labelsHidden().frame(maxWidth: 340)
                }.padding(.horizontal, 18).padding(.top, 24)
                MaterialPanel(bridge: bridge, course: current.id, title: current.title, embedded: true)
                    .id(current.id)
            }.padding(.horizontal, 14).padding(.bottom, 18).frame(maxWidth: 920)
        } else {
            ContentUnavailableView("暂无课程", systemImage: "folder", description: Text("已有笔记或新回放的课程会显示在这里。"))
        }
    }
}
