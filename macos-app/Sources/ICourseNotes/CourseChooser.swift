import SwiftUI

struct CampusCourse: Codable, Identifiable {
    let id: String
    let title: String
    let teacher: String
    let count: Int

    private static func semester(_ offset: Int, now: Date) -> Int {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "Asia/Shanghai")!
        let month = calendar.component(.month, from: now)
        let year = calendar.component(.year, from: now) - (month == 1 ? 1 : 0)
        return year * 2 + (month >= 8 || month == 1 ? 1 : 0) - offset
    }

    static func currentTermLabel(now: Date = Date(), offset: Int = 0) -> String {
        let term = semester(offset, now: now)
        let start = (term - 1) / 2
        return "\(start)–\(start + 1) " + (term % 2 == 1 ? "秋季学期" : "春季学期")
    }

    static func termLabel(_ offset: Int, now: Date = Date()) -> String {
        let term = semester(offset, now: now)
        return String(term / 2) + (term % 2 == 1 ? " 秋" : " 春")
    }
}

struct CourseChooser: View {
    let sequence: CourseSequence
    @Binding var ids: String
    @Binding var term: Int
    let courses: [CampusCourse]?
    let fetch: () -> Void
    let canFetch: Bool
    var project: Bridge?
    var onCourseEdit: () -> Void = {}
    var temporary = false
    @State private var cloud = ""
    @State private var confirming = false
    @State private var sending = false
    @State private var notice = ""
    @State private var query = ""

    private var selected: [String] {
        ((try? PersonalWorkspace.normalize(ids)) ?? "").split(separator: ",").map(String.init)
    }
    private var visible: [CampusCourse] {
        let label = CampusCourse.currentTermLabel(offset: term)
        return sequence.sorted(courses ?? []) { (label, $0.id, $0.title) }.filter { query.isEmpty || ($0.title + $0.teacher + $0.id).localizedCaseInsensitiveContains(query) }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                if temporary { Text("本学期 · " + CampusCourse.termLabel(0)) }
                else {
                    Picker("学期", selection: $term) {
                        ForEach(0..<6, id: \.self) { Text(CampusCourse.termLabel($0)).tag($0) }
                    }.frame(width: 165)
                }
                Spacer()
                Button(courses == nil ? "获取我的课程" : "刷新课表", action: fetch).disabled(!canFetch)
            }
            if let courses {
                HStack {
                    Text("本学期 \(courses.count) 门 · 本地已选 \(selected.count) 门").font(.callout).foregroundStyle(.secondary)
                    Spacer()
                    Button("本地全选") { ids = (selected + visible.map(\.id).filter { !selected.contains($0) }).joined(separator: ",") }
                    Button("本地取消本页") { ids = selected.filter { id in !visible.contains { $0.id == id } }.joined(separator: ",") }
                }.buttonStyle(.link)
                if courses.isEmpty { Text("该学期没有查到课程。").foregroundStyle(.secondary) }
                if courses.count > 6 { TextField("搜索课程、教师或 ID", text: $query) }
                ForEach(visible) { course in
                    Divider()
                    HStack {
                        VStack(alignment: .leading, spacing: 3) {
                            Text(course.title).fontWeight(.medium)
                            Text([course.teacher, "ID " + course.id].filter { !$0.isEmpty }.joined(separator: " · "))
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        if course.count > 0 { Text("\(course.count) 课次").font(.callout).foregroundStyle(.secondary) }
                        if project != nil { check("云端", course, $cloud) }
                        check("本地", course, $ids)
                    }
                }
            } else if !temporary {
                Text("使用校园账号读取个人课表。切换学期保留勾选。").foregroundStyle(.secondary)
            }
            if !temporary {
                Divider()
                DisclosureGroup("本地课程 ID（已选 \(selected.count) 门）") {
                    TextField("多个 ID 用逗号分隔", text: $ids, axis: .vertical).lineLimit(1...4)
                }
                if let project {
                    cloudPanel(project)
                } else {
                    Text("个人工作区仅支持本地识别。切换至项目工作区可设置云端课程。").foregroundStyle(.secondary)
                }
            }
        }.onChange(of: term) { _, _ in query = "" }
    }

    private func check(_ label: String, _ course: CampusCourse, _ value: Binding<String>) -> some View {
        let normalized = try? PersonalWorkspace.normalize(value.wrappedValue)
        let list = (normalized ?? "").split(separator: ",").map(String.init)
        return Toggle(label, isOn: Binding(get: { list.contains(course.id) }, set: { on in
            var next = list.filter { $0 != course.id }
            if on { next.append(course.id) }
            onCourseEdit()
            value.wrappedValue = next.joined(separator: ",")
        })).toggleStyle(.checkbox).disabled(normalized == nil || sending)
    }

    private func cloudPanel(_ bridge: Bridge) -> some View {
        let repo = RepositoryPicker.current(bridge)
        let key = "cloudCourses." + repo
        let list = (try? PersonalWorkspace.normalize(cloud)) ?? ""
        return VStack(alignment: .leading, spacing: 6) {
            Text("云端 · " + repo).font(.headline)
            Text("仅显示本机上次提交的清单，无法读回 GitHub 密钥。保存设置只影响本地。")
                .foregroundStyle(.secondary).font(.callout)
            TextField("云端完整课程 ID，逗号分隔", text: $cloud).disabled(sending)
            Button(sending ? "正在更新…" : "更新云端订阅…") { confirming = true }
                .disabled(list.isEmpty || sending || RepositoryPicker.slug(repo) != repo)
            if !notice.isEmpty { Text(notice).font(.callout) }
        }
        .onAppear { cloud = LocalAccount.current.defaults.string(forKey: key) ?? "" }
        .alert("替换云端全部课程？", isPresented: $confirming) {
            Button("取消", role: .cancel) {}
            Button("替换", role: .destructive) {
                sending = true
                Task {
                    defer { sending = false }
                    let ok = await Task.detached {
                        let p = Process(), input = Pipe()
                        p.executableURL = URL(fileURLWithPath: "/usr/bin/env")
                        p.environment = ["PATH": bridge.executablePath, "HOME": URL.homeDirectory.path, "GH_PROMPT_DISABLED": "1"]
                        p.arguments = ["gh", "secret", "set", "COURSE_IDS", "--repo", repo]
                        p.standardInput = input
                        p.standardOutput = FileHandle.nullDevice
                        p.standardError = FileHandle.nullDevice
                        do {
                            try p.run()
                            try input.fileHandleForWriting.write(contentsOf: Data(list.utf8))
                            try input.fileHandleForWriting.close()
                            p.waitUntilExit()
                            return p.terminationStatus == 0
                        } catch { return false }
                    }.value
                    if ok { LocalAccount.current.defaults.set(list, forKey: key) }
                    notice = ok ? "已更新云端，下次运行生效。" : "更新失败，请检查 GitHub CLI 登录和仓库密钥权限。"
                }
            }
        } message: {
            Text("\(repo) 的 COURSE_IDS 将替换为 \(list)。未列出的课程将停止自动识别，包括其他学期。")
        }
    }
}

struct TermCourseSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var rows: [CampusCourse]?
    @State private var ids = ""
    @State private var loading = false
    @State private var error = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("本次本地检查，不修改订阅").font(.headline)
            if loading { ProgressView("正在读取课表…") }
            if !error.isEmpty { Text(error).foregroundStyle(.secondary) }
            ScrollView {
                CourseChooser(sequence: model.courseSequence, ids: $ids, term: .constant(0), courses: rows,
                              fetch: { Task { await load() } }, canFetch: !loading, temporary: true)
            }
            HStack {
                Spacer()
                Button("取消") { dismiss() }
                Button("检查所选回放") {
                    let selected = ids
                    dismiss()
                    Task { await model.scan(courseIDs: selected) }
                }.disabled(ids.isEmpty || loading || model.scanning)
            }
        }.padding(20).frame(width: 490, height: 460).task { await load() }
    }

    private func load() async {
        guard let bridge = model.bridge, !loading else { return }
        loading = true
        rows = nil
        ids = ""
        error = ""
        defer { loading = false }
        do {
            let result = try await Task.detached {
                let store = bridge.credentials
                let saved = try store.read().filter { DesktopCredentials.campus.contains($0.key) }
                return try store.validated(saved, importing: !bridge.personal && saved["STUID"] == nil, check: "courses")
            }.value
            guard ["direct", "webvpn"].contains(result["status"] ?? ""), let data = result["courses"] else {
                error = "请在设置中验证校园账号与双重验证。"
                return
            }
            rows = try JSONDecoder().decode([CampusCourse].self, from: Data(data.utf8))
        } catch { self.error = "读取失败，请检查网络和校园登录后重试。" }
    }
}
