import XCTest
@testable import ICourseNotes

final class PassageIndexTests: XCTestCase {
    func testMathPreviewRetainsDelimitersWithoutChangingAnchors() {
        let row = NoteRow(subId: "1", courseId: "1", courseTitle: "概率论", date: "2026-12-01",
                          title: "期望", source: .data, status: nil, figures: nil, emailed: false)
        let summary = #"由期望公式 $\frac{1}{n}\sum X_i$ 可知。"#
        let index = NoteSearchIndex(NoteSearchCorpus(ok: true, entries: [.init(id: row.id, summary: summary)], omitted: 0))
        let hit = index.related("期望公式", rows: [row]).first
        XCTAssertEqual(hit?.excerpt, summary)
        XCTAssertEqual(index.search("期望公式", rows: [row]).first?.excerpt, summary)
        XCTAssertFalse(hit?.anchor?.contains("$") ?? true)
    }

    func testSharedSpellingAndScopedSemanticRecall() {
        let row = NoteRow(subId: "1", courseId: "1", courseTitle: "数学分析", date: "2026-12-01",
                          title: "积分", source: .data, status: nil, figures: nil, emailed: false)
        let index = NoteSearchIndex(NoteSearchCorpus(ok: true, entries: [
            .init(id: row.id, summary: "## Riemann integral\n\n按区间分割求和。"),
            .init(id: "d2", summary: "其他课程内容。")
        ], omitted: 0))
        XCTAssertEqual(index.search("Rimaan积分", rows: [row]).first?.row.id, row.id)
        XCTAssertTrue(index.related("Rimaan积分", rows: []).isEmpty)
        XCTAssertEqual(index.related("Rimaan积分", rows: [row]).first?.anchor, "按区间分割求和。")
        XCTAssertTrue(index.related("完全无关", rows: [row], similarities: [0.6, 0.95]).isEmpty)
        XCTAssertTrue(index.related("完全无关", rows: [row], similarities: [0.96]).isEmpty)
        XCTAssertTrue(index.related("完全无关", rows: [row], similarities: [.nan, 0.95]).isEmpty)
        XCTAssertTrue(index.related("x^3", rows: [row], similarities: [0.9,0.1]).isEmpty)
        let result = index.related("用矩形面积估算", rows: [row], similarities: [0.8, 0.98])
        XCTAssertEqual(result.map { $0.row.id }, [row.id])
        let changed = NoteSearchIndex(NoteSearchCorpus(ok: true, entries: [
            .init(id: row.id, summary: "向量空间")], omitted: 0), previous: index)
        XCTAssertNotEqual(index.catalogID, changed.catalogID)
        XCTAssertTrue(changed.search("Rimaan积分", rows: [row]).isEmpty)
    }

    func testConceptSearchAcrossLanguagesAndDescriptions() {
        let rows = ["1", "2", "3"].map { id in
            NoteRow(subId: id, courseId: "1", courseTitle: "分析", date: "2026-12-01",
                    title: "积分", source: .data, status: nil, figures: nil, emailed: false)
        }
        let index = NoteSearchIndex(NoteSearchCorpus(ok: true, entries: [
            .init(id: "d1", summary: "## Lebesgue integral\n\n取非负简单函数积分的上确界。"),
            .init(id: "d2", summary: "勒贝格积分与可测函数。"),
            .init(id: "d3", summary: "欧拉积分。")
        ], omitted: 0))
        for query in ["勒贝格","拉贝格","lebeagues","Lebesgue","按函数值分层计算面积"] {
            XCTAssertEqual(index.search(query, rows: rows).map { $0.row.id }.sorted(), ["d1","d2"], query)
            XCTAssertEqual(index.related(query, rows: rows).map { $0.row.id }.sorted(), ["d1","d2"], query)
            XCTAssertTrue(index.related(query, rows: [rows[2]]).isEmpty)
        }
        XCTAssertTrue(index.related("低秩矩阵的奇异值分解", rows: rows, similarities: [0.66,0.65,0.64]).isEmpty)
    }

    func testOptionalSemanticWorker() async throws {
        guard let path = ProcessInfo.processInfo.environment["ICOURSE_TEST_SEMANTIC_PROJECT"], !path.isEmpty else {
            throw XCTSkip("Requires an offline CPU encoder and project Python")
        }
        let bridge = Bridge(projectRoot: URL(fileURLWithPath: path))
        let row = NoteRow(subId: "1", courseId: "1", courseTitle: "数学分析", date: "2026-12-01",
                          title: "积分", source: .data, status: nil, figures: nil, emailed: false)
        let corpus = NoteSearchCorpus(ok: true, entries: [
            .init(id: row.id, summary: "Riemann 积分是区间矩形面积之和的极限。\n\n矩阵的行列式。")
        ], omitted: 0)
        let index = NoteSearchIndex(corpus)
        let reader = SemanticReader()
        let cold = await reader.scores(for: "黎曼积分", index: index, rows: [row], bridge: bridge)
        XCTAssertTrue(cold.isEmpty)
        let refreshed = NoteSearchIndex(corpus, previous: index)
        XCTAssertEqual(index.catalogID, refreshed.catalogID)
        for _ in 0..<60 {
            try await Task.sleep(for: .milliseconds(100))
            let scores = await reader.scores(for: "黎曼积分", index: refreshed, rows: [row], bridge: bridge)
            if !scores.isEmpty {
                guard scores.count == 2 else { return XCTFail("Expected two paragraph scores") }
                XCTAssertTrue(scores.allSatisfy { $0.isFinite && abs($0) <= 1.001 })
                // A weak cross-language vector must not displace a known name.
                let hit = refreshed.related("黎曼积分", rows: [row], similarities: scores).first
                XCTAssertTrue(hit?.excerpt?.contains("Riemann") == true)
                return
            }
        }
        XCTFail("No scores returned from CPU worker")
    }

    func testDescriptionWithoutLiteralMatch() async throws {
        guard let path = ProcessInfo.processInfo.environment["ICOURSE_TEST_SEMANTIC_PROJECT"], !path.isEmpty else {
            throw XCTSkip("Requires the offline encoder")
        }
        let bridge = Bridge(projectRoot: URL(fileURLWithPath: path))
        let texts = ["反复抛掷一枚硬币，正面出现的频率逐渐接近二分之一。", "样本均值依概率收敛到总体期望。", "独立随机变量相加后经标准化趋于正态分布。"]
        let rows = texts.indices.map { i in
            NoteRow(subId: String(i), courseId: "1", courseTitle: "概率论", date: "2026-12-01",
                    title: "概率", source: .data, status: nil, figures: nil, emailed: false)
        }
        let index = NoteSearchIndex(NoteSearchCorpus(ok: true, entries: texts.indices.map { i in
            .init(id:rows[i].id, summary:texts[i])
        }, omitted: 0))
        let reader = SemanticReader()
        let q = "多次扔钱币为什么一半是正面"
        XCTAssertTrue(index.related(q, rows: rows).isEmpty)
        for _ in 0..<60 {
            let scores = await reader.scores(for:q, index:index, rows:rows, bridge:bridge)
            if !scores.isEmpty {
                let result = index.related(q, rows:rows, similarities:scores)
                XCTAssertEqual(result.first?.row.id, rows[0].id, "\(scores)")
                return
            }
            try await Task.sleep(for:.milliseconds(100))
        }
        XCTFail("No CPU scores")
    }

    func testReaderReferences() {
        XCTAssertEqual(NoteRow.readerID("data:42"), "d42")
        XCTAssertEqual(NoteRow.readerID("d42"), "d42")
        XCTAssertEqual(NoteRow.readerID("archive:archive-42"), "aarchive-42")
        XCTAssertEqual(NoteRow.readerID("local:42"), "local:42")
    }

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

    func testMultilineAndAlignedFormulasStayIntact() {
        let md = """
        ### Vitali 证明

        先利用三角不等式拆分：

        $$
        \\begin{aligned}
        \\mathbb{E}[|X_n - X|] &\\le \\mathbb{E}[|X_n^{(M)} - X^{(M)}|] \\\\
        &+ \\mathbb{E}[|X_n| \\mathbf{1}_{\\{|X_n| > M\\}}]
        \\end{aligned}
        $$

        然后再取极限即可。
        """
        let chunks = MarkdownChunker.chunk(id: "d1", markdown: md)
        let formulaChunks = chunks.filter { $0.role == .formula }
        XCTAssertEqual(formulaChunks.count, 1)
        let formula = formulaChunks[0].text
        XCTAssertTrue(formula.contains("\\begin{aligned}"))
        XCTAssertTrue(formula.contains("\\end{aligned}"))
        XCTAssertTrue(formula.contains("\\mathbf{1}_{\\{|X_n| > M\\}}"))
        XCTAssertFalse(String(md[formulaChunks[0].sourceRange]).isEmpty)
    }

    func testChinesePunctuationSentenceSplittingAndInlineMathIntact() {
        let s1 = String(repeating: "这里讨论随机变量族的一致可积性质与尾部控制方法，", count: 6) + "设 $\\sup_n \\mathbb{E}[|X_n| \\mathbf{1}_{\\{|X_n|>M\\}}] \\to 0$ 成立。"
        let s2 = String(repeating: "进一步利用截断函数和三角不等式可以得到一阶矩收敛结果！", count: 5)
        let chunks = MarkdownChunker.chunk(id: "d2", markdown: s1 + s2)
        XCTAssertGreaterThanOrEqual(chunks.count, 2)
        // Inline math expression must stay intact in a single chunk rather than being cut across chunks.
        XCTAssertTrue(chunks.contains { $0.text.contains("\\sup_n \\mathbb{E}[|X_n| \\mathbf{1}_{\\{|X_n|>M\\}}] \\to 0") })
    }

    func testDuplicateHeadingsAreDistinguishable() {
        let md = """
        ## 概率论

        ### 例题

        第一道例题关于古典概型错排。

        ### 例题

        第二道例题关于样本协方差矩阵。
        """
        let chunks = MarkdownChunker.chunk(id: "d3", markdown: md)
        XCTAssertEqual(chunks.count, 2)
        XCTAssertNotEqual(chunks[0].sectionID, chunks[1].sectionID)
        XCTAssertEqual(chunks[0].disambiguatedHeadingPath, "概率论 / 例题")
        XCTAssertEqual(chunks[1].disambiguatedHeadingPath, "概率论 / 例题 (2)")

        let corpus = NoteSearchCorpus(ok: true, entries: [.init(id: "d3", summary: md)], omitted: 0)
        let row = NoteRow(subId: "3", courseId: "1", courseTitle: "概率论", date: "2026-10-01",
                          title: "习题", source: .data, status: nil, figures: nil, emailed: false)
        let hits = NoteSearchIndex(corpus).related("样本协方差矩阵", rows: [row])
        XCTAssertEqual(hits.first?.headingPath, "概率论 / 例题 (2)")
    }

    func testSameDayMultipleLecturesAndScopeFilters() {
        let corpus = NoteSearchCorpus(ok: true, entries: [
            .init(id: "d1", summary: "### 错排公式\n\n至少有一对配对成功的概率为 $1-e^{-1}$。"),
            .init(id: "d2", summary: "### 一致收敛\n\nWeierstrass 判别法与一致可积对比。"),
            .init(id: "d3", summary: "### 强大数定律\n\n样本均值几乎必然收敛。"),
        ], omitted: 0)
        let rows = [
            NoteRow(subId: "1", courseId: "c1", courseTitle: "概率论", date: "2026-10-16",
                    title: "第1-2节", source: .data, status: nil, figures: nil, emailed: false, term: "2026-fall"),
            NoteRow(subId: "2", courseId: "c2", courseTitle: "数学分析", date: "2026-10-16",
                    title: "第5-6节", source: .data, status: nil, figures: nil, emailed: false, term: "2026-fall"),
            NoteRow(subId: "3", courseId: "c1", courseTitle: "概率论", date: "2026-12-11",
                    title: "第1-2节", source: .data, status: nil, figures: nil, emailed: false, term: "2026-fall"),
        ]
        let idx = NoteSearchIndex(corpus)
        let probOnly = idx.related("一致收敛", rows: rows.filter { $0.courseId == "c1" })
        XCTAssertTrue(probOnly.isEmpty)
        let mathOnly = idx.related("一致收敛", rows: rows.filter { $0.courseId == "c2" })
        XCTAssertEqual(mathOnly.map(\.row.id), ["d2"])
        // Strict historical filter (< 2026-12-11) excludes current and future lectures.
        let before1211 = idx.related("强大数定律", rows: rows.filter { $0.date < "2026-12-11" })
        XCTAssertTrue(before1211.isEmpty)
    }

    func testMissingHeadingsOverlongAtomicFormulaAndEmptyCorpus() {
        let longFormula = "$$" + (1...30).map { "a_{\($0)} x^{\($0)}" }.joined(separator: " + ") + "$$"
        XCTAssertGreaterThan(longFormula.count, 350)
        let noHeadings = "没有标题的一段引言文字。\n\n" + longFormula + "\n\n```python\n" + String(repeating: "x = x + 1\n", count: 40) + "```"
        let chunks = MarkdownChunker.chunk(id: "d_nh", markdown: noHeadings)
        XCTAssertEqual(chunks.count, 3)
        XCTAssertEqual(chunks[1].role, .formula)
        XCTAssertGreaterThan(chunks[1].text.count, 320)
        XCTAssertEqual(chunks[2].role, .code)
        XCTAssertGreaterThan(chunks[2].text.count, 320)

        let emptyIndex = NoteSearchIndex(NoteSearchCorpus(ok: true, entries: [], omitted: 0))
        XCTAssertTrue(emptyIndex.related("一致可积", rows: []).isEmpty)
        let blankCorpus = NoteSearchIndex(NoteSearchCorpus(ok: true, entries: [.init(id: "e1", summary: "   \n\n  ")], omitted: 0))
        let row = NoteRow(subId: "e1", courseId: "1", courseTitle: "空", date: "2026-10-01",
                          title: "空", source: .data, status: nil, figures: nil, emailed: false)
        XCTAssertTrue(blankCorpus.related("一致可积", rows: [row]).isEmpty)
    }

    func testDuplicateHitsAndSectionExpansionWithoutNextSectionLeak() {
        let md = """
        ### Chebyshev 不等式

        **定理**：设方差 $\\operatorname{Var}(X) < \\infty$，均值 $\\mu = \\mathbb{E}[X]$。

        #### 证明

        利用 $(X-\\mu)^2 \\ge \\varepsilon^2 \\mathbf{1}_{\\{|X-\\mu|\\ge\\varepsilon\\}}$ 两边取期望即得证。

        ### 下一节不相干定理

        这里讨论特征函数与反演公式，不应混入上一节。
        """
        let corpus = NoteSearchCorpus(ok: true, entries: [.init(id: "d4", summary: md)], omitted: 0)
        let row = NoteRow(subId: "4", courseId: "1", courseTitle: "概率论", date: "2026-10-30",
                          title: "矩不等式", source: .data, status: nil, figures: nil, emailed: false)
        let index = NoteSearchIndex(corpus)
        let hits = index.related("Chebyshev 不等式证明", rows: [row])
        XCTAssertFalse(hits.isEmpty)
        let top = hits[0]
        XCTAssertLessThanOrEqual(top.excerpt?.count ?? 0, 120)
        XCTAssertLessThanOrEqual(top.anchor?.count ?? 0, 32)
        let expanded = top.expandedText ?? ""
        XCTAssertEqual(index.dumpPassages().first { $0.ordinal == top.ordinal }?.expandedText, expanded)
        XCTAssertTrue(expanded.contains("\\operatorname{Var}(X)"))
        XCTAssertTrue(expanded.contains("两边取期望即得证"))
        XCTAssertFalse(expanded.contains("特征函数与反演公式"))
    }

    func testSynonymsPreserveOriginalPriorityAndL1L2Isolation() {
        let corpus = NoteSearchCorpus(ok: true, entries: [
            .init(id: "d_exact", summary: "### 收敛性\n\n若序列 $X_n \\to X$ 几乎必然收敛，则依概率收敛。"),
            .init(id: "d_alias", summary: "### 强收敛\n\n若序列 $X_n \\to X$ a.s. 成立，则分布亦收敛。"),
            .init(id: "d_l1", summary: "### 一阶矩\n\nVitali 定理给出 $L^1$ 收敛与一致可积的等价性。"),
            .init(id: "d_l2", summary: "### 均方\n\n均方收敛对应 $L^2$ 空间中的 Hilbert 投影。"),
        ], omitted: 0)
        let rows = [
            NoteRow(subId: "1", courseId: "1", courseTitle: "概率论", date: "2026-11-27", title: "1", source: .data, status: nil, figures: nil, emailed: false),
            NoteRow(subId: "2", courseId: "1", courseTitle: "概率论", date: "2026-11-28", title: "2", source: .data, status: nil, figures: nil, emailed: false),
            NoteRow(subId: "3", courseId: "1", courseTitle: "概率论", date: "2026-12-04", title: "3", source: .data, status: nil, figures: nil, emailed: false),
            NoteRow(subId: "4", courseId: "1", courseTitle: "概率论", date: "2026-12-05", title: "4", source: .data, status: nil, figures: nil, emailed: false),
        ].enumerated().map { idx, r in
            // NoteRow.id uses "d" + subId; align IDs via subId mapping below.
            r
        }
        _ = rows
        var idx = PassageIndex(mode: .structuredSynonymsBM25)
        for chunk in MarkdownChunker.chunk(id: "d_exact", markdown: "### 收敛性\n\n若序列 $X_n \\to X$ 几乎必然收敛，则依概率收敛。") { idx.add(chunk: chunk) }
        for chunk in MarkdownChunker.chunk(id: "d_alias", markdown: "### 强收敛\n\n若序列 $X_n \\to X$ a.s. 成立，则分布亦收敛。") { idx.add(chunk: chunk) }
        for chunk in MarkdownChunker.chunk(id: "d_l1", markdown: "### 一阶矩\n\nVitali 定理给出 $L^1$ 收敛与一致可积的等价性。") { idx.add(chunk: chunk) }
        for chunk in MarkdownChunker.chunk(id: "d_l2", markdown: "### 均方\n\n均方收敛对应 $L^2$ 空间中的 Hilbert 投影。") { idx.add(chunk: chunk) }

        let asHits = idx.retrieve("几乎必然收敛", allowed: ["d_exact", "d_alias"])
        XCTAssertEqual(asHits.first?.id, "d_exact")
        XCTAssertTrue(asHits.contains { $0.id == "d_alias" })

        let l1Hits = idx.retrieve("L¹ 收敛", allowed: ["d_l1", "d_l2"])
        XCTAssertEqual(l1Hits.map(\.id), ["d_l1"])
        let l2Hits = idx.retrieve("L² 空间", allowed: ["d_l1", "d_l2"])
        XCTAssertEqual(l2Hits.map(\.id), ["d_l2"])
        _ = corpus
    }

    func testExactSearchBehaviorUnchanged() {
        let corpus = NoteSearchCorpus(ok: true, entries: [
            .init(id: "d1", summary: "### 一致可积\n\nVitali 收敛定理需要 $L^1$ 一致可积条件。")
        ], omitted: 0)
        let row = NoteRow(subId: "1", courseId: "1", courseTitle: "概率论", date: "2026-12-04",
                          title: "第9讲", source: .data, status: nil, figures: nil, emailed: false)
        let idx = NoteSearchIndex(corpus)
        let exactBody = idx.search("vitali", rows: [row])
        XCTAssertEqual(exactBody.count, 1)
        XCTAssertEqual(exactBody[0].heading, "一致可积")
        let exactMeta = idx.search("2026-12-04", rows: [row])
        XCTAssertEqual(exactMeta.count, 1)
        XCTAssertNil(exactMeta[0].excerpt)
    }

    func testRelatedLookupExcludesSelfHitAndDistinguishesSameLectureOtherSections() {
        let md1 = """
        ### 一致可积性

        随机变量族满足尾部一致趋于零，即一致可积定义。

        ### 推论与应用

        结合一致可积与依概率收敛可得一阶矩收敛结果。
        """
        let md2 = """
        ### 控制收敛与一致可积

        控制收敛定理给出比一致可积更强的控制条件。
        """
        let corpus = NoteSearchCorpus(ok: true, entries: [
            .init(id: "d1", summary: md1),
            .init(id: "d2", summary: md2),
        ], omitted: 0)
        let rows = [
            NoteRow(subId: "1", courseId: "c1", courseTitle: "概率论", date: "2026-12-04",
                    title: "第9讲", source: .data, status: nil, figures: nil, emailed: false, term: "2026-fall"),
            NoteRow(subId: "2", courseId: "c1", courseTitle: "概率论", date: "2026-11-27",
                    title: "第8讲", source: .data, status: nil, figures: nil, emailed: false, term: "2026-fall"),
        ]
        let idx = NoteSearchIndex(corpus)
        let req = RelatedLookupRequest(
            requestId: "r1",
            query: "一致可积",
            sourceNoteId: "d1",
            sourceLectureKey: "1",
            sourceHeading: "一致可积性",
            sourceQuote: "随机变量族满足尾部一致趋于零，即一致可积定义。",
            scope: "course",
            beforeOnly: false
        )
        let items = idx.lookupRelated(req, rows: rows, sourceRow: rows[0])
        XCTAssertFalse(items.contains { $0.noteId == "d1" && $0.heading == "一致可积性" })
        XCTAssertTrue(items.contains { $0.noteId == "d1" && $0.heading == "推论与应用" && $0.sameLecture })
        XCTAssertTrue(items.contains { $0.noteId == "d2" && !$0.sameLecture })
    }

    func testRelatedLookupRespectsCourseAndBeforeOnlyScope() {
        let corpus = NoteSearchCorpus(ok: true, entries: [
            .init(id: "d1", summary: "### 定义\n\n一致可积基本概念。"),
            .init(id: "d2", summary: "### 复习\n\n第9讲之前的一致可积预备性质。"),
            .init(id: "d3", summary: "### 后续\n\n第10讲关于一致可积的后续推广。"),
            .init(id: "d4", summary: "### 实分析\n\n其他课程中的一致可积定理。"),
        ], omitted: 0)
        let rows = [
            NoteRow(subId: "1", courseId: "c1", courseTitle: "概率论", date: "2026-12-04",
                    title: "第9讲", source: .data, status: nil, figures: nil, emailed: false, term: "2026-fall"),
            NoteRow(subId: "2", courseId: "c1", courseTitle: "概率论", date: "2026-11-27",
                    title: "第8讲", source: .data, status: nil, figures: nil, emailed: false, term: "2026-fall"),
            NoteRow(subId: "3", courseId: "c1", courseTitle: "概率论", date: "2026-12-11",
                    title: "第10讲", source: .data, status: nil, figures: nil, emailed: false, term: "2026-fall"),
            NoteRow(subId: "4", courseId: "c2", courseTitle: "实分析", date: "2026-11-20",
                    title: "第7讲", source: .data, status: nil, figures: nil, emailed: false, term: "2026-fall"),
        ]
        let idx = NoteSearchIndex(corpus)

        let beforeCourseReq = RelatedLookupRequest(
            requestId: "r2", query: "一致可积", sourceNoteId: "d1", sourceLectureKey: "1",
            sourceHeading: "定义", sourceQuote: "一致可积基本概念。", scope: "course", beforeOnly: true
        )
        let beforeItems = idx.lookupRelated(beforeCourseReq, rows: rows, sourceRow: rows[0])
        XCTAssertEqual(beforeItems.map(\.noteId), ["d2"])

        let allReq = RelatedLookupRequest(
            requestId: "r3", query: "一致可积", sourceNoteId: "d1", sourceLectureKey: "1",
            sourceHeading: "定义", sourceQuote: "一致可积基本概念。", scope: "all", beforeOnly: false
        )
        let allItems = idx.lookupRelated(allReq, rows: rows, sourceRow: rows[0])
        XCTAssertTrue(allItems.contains { $0.noteId == "d4" })
        XCTAssertTrue(allItems.contains { $0.noteId == "d3" })
    }

    func testRerankingOnlyPermutesThreeAndRejectsInvalidReplies() {
        let items = [1, 2, 3, 4]
        XCTAssertEqual(RelatedReranker.reordered(items, by: [2, 0, 1]), [3, 1, 2, 4])
        XCTAssertEqual(RelatedReranker.reordered([1, 2], by: [1, 0]), [2, 1])
        for order in [[0,0,1], [3,1,0], [0,1], []] {
            XCTAssertEqual(RelatedReranker.reordered(items, by: order), items)
        }
    }

    func testIncrementalCorpusMatchesFreshAfterSameLengthEditAndRemoval() {
        func corpus(_ pairs: [(String, String)]) -> NoteSearchCorpus {
            .init(ok: true, entries: pairs.map { .init(id: $0.0, summary: "### 定义\n\n" + $0.1) }, omitted: 0)
        }
        let original = corpus([("d1","旧的定理"),("d2","中心极限定理")])
        let first = NoteSearchIndex(original)
        let same = NoteSearchIndex(original, previous: first)
        XCTAssertTrue(same.reindexedIDs.isEmpty)
        let next = corpus([("d1","新的定理"),("d2","中心极限定理"),("d3","强大数定律")])
        let updated = NoteSearchIndex(next, previous: same)
        XCTAssertEqual(updated.reindexedIDs, ["d1", "d3"])
        let rows = (1...3).map { NoteRow(subId: String($0), courseId: "1", courseTitle: "测试", date: "",
            title: "", source: .data, status: nil, figures: nil, emailed: false) }
        XCTAssertTrue(updated.search("旧的定理", rows: rows).isEmpty)
        XCTAssertFalse(updated.search("新的定理", rows: rows).isEmpty)
        let fresh = NoteSearchIndex(next)
        for q in ["强大数定律", "中心极限定理", "新的定理", "CLT"] {
            XCTAssertEqual(updated.related(q, rows: rows).map(\.expandedText), fresh.related(q, rows: rows).map(\.expandedText))
        }
        let removed = NoteSearchIndex(corpus([("d3","强大数定律")]), previous: updated)
        XCTAssertTrue(removed.reindexedIDs.isEmpty)
        XCTAssertEqual(removed.passageCount, 1)
        XCTAssertTrue(removed.related("中心极限定理", rows: rows).isEmpty)
    }
}
