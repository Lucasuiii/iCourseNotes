import XCTest
@testable import ICourseNotes

final class PassageIndexTests: XCTestCase {
    func testRelatedPassagesKeepOriginalAnchorsAndScope() {
        var index = PassageIndex()
        let content = "一致可积加上依概率收敛，可以推出一阶矩收敛。"
        index.add(id: "a", headings: ["收敛"], text: content)
        index.add(id: "b", headings: ["不相关"], text: "矩阵范数")
        index.add(id: "c", headings: ["下一讲"], text: "一致可积与依概率收敛有何关系")
        let hits = index.retrieve("一致可积与依概率收敛有何关系", allowed: ["a","b"])
        XCTAssertEqual(hits.map(\.id), ["a"])
        XCTAssertEqual(hits.first?.heading, "收敛")
        XCTAssertTrue(content.contains(hits[0].anchor))
        XCTAssertTrue(index.retrieve("量子隧穿", allowed: ["a","b"]).isEmpty)
        XCTAssertTrue(index.retrieve("一致可积", allowed: []).isEmpty)
    }

    func testTitleOnlyMatchOpensFirstPassage() {
        var index = PassageIndex()
        index.add(id: "a", headings: ["一致可积性"], text: "设随机变量族满足以下条件。")
        index.add(id: "a", headings: ["一致可积性"], text: "下一个段落")
        let hits = index.retrieve("一致可积", allowed: ["a"])
        XCTAssertEqual(hits.map(\.excerpt), ["设随机变量族满足以下条件。"])
    }

    func testHeadingHierarchyAndSiblingIsolation() {
        let text = "概率收敛的判别条件"
        let corpus = NoteSearchCorpus(ok: true, entries: [.init(id: "d1", summary: """
        ### 随机变量
        #### 基本定义
        \(text)
        ### 概率收敛
        #### 例题
        \(text)
        #### 概率收敛的条件
        \(text)
        ### 附录
        \(text)
        """)], omitted: 0)
        let row = NoteRow(subId: "1", courseId: "1", courseTitle: "概率论", date: "2026-12-04",
                          title: "复习", source: .data, status: nil, figures: nil, emailed: false)
        let results = NoteSearchIndex(corpus).related("概率收敛", rows: [row])
        XCTAssertEqual(results.compactMap(\.heading), ["概率收敛的条件", "例题"])
    }

    func testChunkBoundaryAndDiversity() {
        var index = PassageIndex()
        let text = String(repeating: "甲", count: 318) + "中心极限定理" + String(repeating: "乙", count: 410)
        for _ in 0..<5 { index.add(id: "a", headings: [], text: text) }
        index.add(id: "b", headings: [], text: "中心极限定理的应用")
        let hits = index.retrieve("中心极限定理", allowed: ["a","b"])
        XCTAssertEqual(hits.filter { $0.id == "a" }.count, 2)
        XCTAssertTrue(hits.contains { $0.id == "b" })
        XCTAssertTrue(hits.allSatisfy { $0.excerpt.contains("中心极限定理") })
    }
}
