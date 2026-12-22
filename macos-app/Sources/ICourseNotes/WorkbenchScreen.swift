import SwiftUI

struct WorkbenchScreen: View {
    @Environment(AppModel.self) private var model
    @AppStorage("notesSidebarWidth") private var sidebarWidth = 224.0
    @Binding var retainSettings: Bool
    let switchWorkspace: (Bool) -> Void
    let readerSession: ReaderScrollSession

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

    private var navigationLinks: some View {
        ScrollView {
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
                Text("设置").font(.callout.weight(.medium)).foregroundStyle(.secondary)
                    .padding(.leading, 10).padding(.top, 20).padding(.bottom, 4)
                link(.settings, "账号", "person.crop.circle")
                link(.campus, "校园账号", "graduationcap")
                if model.personal {
                    link(.resources, "本地识别", "waveform")
                    link(.ready, "就绪检查", "checkmark.seal")
                }
                link(.health, "存储与诊断", "internaldrive")
                link(.updates, "版本与实验功能", "arrow.triangle.2.circlepath")
            }
            .padding(.horizontal, 12).padding(.vertical, 18)
        }
    }

    private var navigation: some View {
        VStack(spacing: 0) {
            navigationLinks
            Button { model.showWorkbench(.settings) } label: {
                SidebarAccount(profile: nil)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .contentShape(Rectangle())
            }.buttonStyle(.plain).help("账号与工作区")
        }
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
                    AccountSettings(model: model, retainDraft: $retainSettings, switchWorkspace: switchWorkspace, readerSession: readerSession)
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

struct MaterialCourse: Identifiable {
    let id: String
    let title: String
    let term: String

    static func index(notes: [NoteRow], ready: [InventoryLecture]) -> [Self] {
        var seen = Set<String>()
        var entries: [Self] = []
        for row in notes where !row.courseId.isEmpty && seen.insert(row.courseId).inserted {
            entries.append(Self(id: row.courseId, title: row.courseTitle, term: row.termLabel))
        }
        for row in ready where !row.courseId.isEmpty && seen.insert(row.courseId).inserted {
            let date = try? Date(String(row.date.prefix(10)), strategy: .iso8601.year().month().day())
            entries.append(Self(id: row.courseId, title: row.courseTitle,
                                term: date.map { CampusCourse.currentTermLabel(now: $0) } ?? "其他"))
        }
        return entries.sorted {
            if $0.term == $1.term { return $0.title.localizedStandardCompare($1.title) == .orderedAscending }
            if $0.term == "其他" || $1.term == "其他" { return $1.term == "其他" }
            return $0.term > $1.term
        }
    }

    static func selected(in entries: [Self], target: String?, term: String = CampusCourse.currentTermLabel()) -> Self? {
        entries.first { $0.id == target } ?? entries.first { $0.term == term } ?? entries.first
    }
}

private struct MaterialsLibrary: View {
    @Environment(AppModel.self) private var model
    @State private var allTerms = false

    var body: some View {
        let index = MaterialCourse.index(notes: model.noteRows, ready: model.inventory?.ready ?? [])
        let entries = model.courseSequence.sorted(index) { ($0.term, $0.id, $0.title) }
        if let current = MaterialCourse.selected(in: entries, target: model.materialCourseID), let bridge = model.bridge {
            let terms = entries.reduce(into: [String]()) { if $0.last != $1.term { $0.append($1.term) } }
            let courses = allTerms ? entries : entries.filter { $0.term == current.term }
            VStack(spacing: 0) {
                HStack(spacing: 12) {
                    Text("课程资料").font(.system(size: 24, weight: .semibold)).fixedSize()
                    Spacer()
                    Picker("学期", selection: Binding(get: { allTerms ? "" : current.term }, set: { term in
                        allTerms = term.isEmpty
                        if !allTerms && current.term != term {
                            model.materialCourseID = entries.first { $0.term == term }?.id
                        }
                    })) {
                        Text("全部学期").tag("")
                        Divider()
                        ForEach(terms, id: \.self) { Text($0).tag($0) }
                    }.labelsHidden().fixedSize().help("选择学期")
                    Picker("课程", selection: Binding(get: { current.id }, set: { model.materialCourseID = $0 })) {
                        ForEach(courses) { entry in
                            Text(allTerms ? entry.term + " · " + entry.title : entry.title).tag(entry.id)
                        }
                    }.labelsHidden().frame(maxWidth: 290).help("选择课程")
                }.padding(.horizontal, 18).padding(.top, 24)
                MaterialPanel(bridge: bridge, course: current.id, title: current.title, embedded: true)
                    .id(current.id)
            }.padding(.horizontal, 14).padding(.bottom, 18).frame(maxWidth: 920)
        } else {
            ContentUnavailableView("暂无课程", systemImage: "folder", description: Text("已有笔记或新回放的课程会显示在这里。"))
        }
    }
}
