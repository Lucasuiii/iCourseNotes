import XCTest
@testable import ICourseNotes

final class PassageIndexTests: XCTestCase {
    func testRelatedPassagesKeepOriginalAnchorsAndScope() {
        var index = PassageIndex()
        let content = "一致可积加上依概率收敛，可以推出一阶矩收敛。"
        index.add(id: "a", heading: "收敛", text: content)
        index.add(id: "b", heading: "不相关", text: "矩阵范数")
        index.add(id: "c", heading: "下一讲", text: "一致可积与依概率收敛有何关系")
        let hits = index.retrieve("一致可积与依概率收敛有何关系", allowed: ["a","b"])
        XCTAssertEqual(hits.map(\.id), ["a"])
        XCTAssertEqual(hits.first?.heading, "收敛")
        XCTAssertTrue(content.contains(hits[0].anchor))
        XCTAssertTrue(index.retrieve("量子隧穿", allowed: ["a","b"]).isEmpty)
        XCTAssertTrue(index.retrieve("一致可积", allowed: []).isEmpty)
    }

    func testChunkBoundaryAndDiversity() {
        var index = PassageIndex()
        let text = String(repeating: "甲", count: 318) + "中心极限定理" + String(repeating: "乙", count: 410)
        for _ in 0..<5 { index.add(id: "a", heading: nil, text: text) }
        index.add(id: "b", heading: nil, text: "中心极限定理的应用")
        let hits = index.retrieve("中心极限定理", allowed: ["a","b"])
        XCTAssertEqual(hits.filter { $0.id == "a" }.count, 2)
        XCTAssertTrue(hits.contains { $0.id == "b" })
        XCTAssertTrue(hits.allSatisfy { $0.excerpt.contains("中心极限定理") })
    }
}
