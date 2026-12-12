import SwiftUI

struct CampusCourse: Codable, Identifiable {
    let id: String
    let title: String
    let teacher: String
    let count: Int

    static func termLabel(_ offset: Int, now: Date = Date()) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "Asia/Shanghai")!
        let month = calendar.component(.month, from: now)
        let year = calendar.component(.year, from: now) - (month == 1 ? 1 : 0)
        let term = year * 2 + (month >= 8 || month == 1 ? 1 : 0) - offset
        return String(term / 2) + (term % 2 == 1 ? " 秋" : " 春")
    }
}

struct CourseChooser: View {
    @Binding var ids: String
    @Binding var term: Int
    let courses: [CampusCourse]?
    let fetch: () -> Void
    let canFetch: Bool
    @State private var query = ""

    private var selected: [String] {
        ((try? PersonalWorkspace.normalize(ids)) ?? "").split(separator: ",").map(String.init)
    }
    private var visible: [CampusCourse] {
        (courses ?? []).filter { query.isEmpty || ($0.title + $0.teacher + $0.id).localizedCaseInsensitiveContains(query) }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Picker("学期", selection: $term) {
                    ForEach(0..<6, id: \.self) { Text(CampusCourse.termLabel($0)).tag($0) }
                }.frame(width: 165)
                Spacer()
                Button(courses == nil ? "获取我的课程" : "刷新课表", action: fetch).disabled(!canFetch)
            }
            if let courses {
                HStack {
                    Text("本学期 \(courses.count) 门 · 共订阅 \(selected.count) 门").font(.callout).foregroundStyle(.secondary)
                    Spacer()
                    Button("全选") { ids = (selected + visible.map(\.id).filter { !selected.contains($0) }).joined(separator: ",") }
                    Button("取消本页") { ids = selected.filter { id in !visible.contains { $0.id == id } }.joined(separator: ",") }
                }.buttonStyle(.link)
                if courses.isEmpty { Text("该学期没有查到课程，可切换学期或手动添加。").foregroundStyle(.secondary) }
                if courses.count > 6 { TextField("搜索课程、教师或 ID", text: $query) }
                ForEach(visible) { course in
                    Divider()
                    Toggle(isOn: Binding(get: { selected.contains(course.id) }, set: { checked in
                        var next = selected.filter { $0 != course.id }
                        if checked { next.append(course.id) }
                        ids = next.joined(separator: ",")
                    })) {
                        HStack {
                            VStack(alignment: .leading, spacing: 3) {
                                Text(course.title).fontWeight(.medium)
                                Text([course.teacher, "ID " + course.id].filter { !$0.isEmpty }.joined(separator: " · "))
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                            if course.count > 0 { Text("\(course.count) 课次").font(.callout).foregroundStyle(.secondary) }
                        }
                    }.toggleStyle(.checkbox)
                }
            } else {
                Text(canFetch ? "使用当前校园账号读取所选学期的个人课表。切换学期保留已勾选的课程。" : "请先填写校园账号，也可以手动添加课程 ID。")
                    .font(.callout).foregroundStyle(.secondary)
            }
            Divider()
            DisclosureGroup("手动编辑课程 ID（已选 \(selected.count) 门）") {
                TextField("多个 ID 用逗号分隔", text: $ids, axis: .vertical).lineLimit(1...4).padding(.top, 6)
            }
        }.onChange(of: term) { _, _ in query = "" }
    }
}
