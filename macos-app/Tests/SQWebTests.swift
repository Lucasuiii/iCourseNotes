import XCTest
import WebKit
@testable import ICourseNotes

final class SQWebTests: XCTestCase {
    @MainActor
    func testReaderAndTranscript() async throws {
        guard ProcessInfo.processInfo.environment["ICOURSE_TEST_WEBKIT"] == "1" else {
            throw XCTSkip("Requires a macOS window session")
        }
        final class Sink: NSObject, WKScriptMessageHandler {
            var events = [[String: Any]]()
            func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
                if let data = m.body as? [String: Any] { events.append(data) }
            }
        }
        _ = NSApplication.shared
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        let fm = FileManager.default
        let web = fm.temporaryDirectory.appending(path: UUID().uuidString)
        try fm.copyItem(at: root.deletingLastPathComponent().appending(path: "frontend/reader"), to: web)
        defer { try? fm.removeItem(at: web) }
        for name in ["chat.js", "chat.html"] {
            try fm.copyItem(at: root.appending(path: "web/" + name), to: web.appending(path: name))
        }
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        let sink = Sink()
        for name in ["ics", "chat"] { config.userContentController.add(sink, name: name) }
        let view = WKWebView(frame: CGRect(x: 0, y: 0, width: 390, height: 600), configuration: config)
        func load(_ name: String, _ ready: String) async throws {
            view.loadFileURL(web.appending(path: name), allowingReadAccessTo: web)
            for _ in 0..<100 {
                try await Task.sleep(for: .milliseconds(60))
                if try await view.evaluateJavaScript(ready) as? Bool == true { return }
            }
            XCTFail("Not ready: " + name)
        }
        try await load("reader.html", "!!window.ICSApp")
        _ = try await view.evaluateJavaScript(#"""
        ICSApp.load({summary:'## First\n\nExample $x^2$ here\n\n### Next\n\nLast paragraph',title:'Fixture'},
          {readerID:'d1',allAnnotations:[],sideQuestion:true,relatedLookup:true});
        window.copyFixture = () => {
          const sel = window.getSelection(), range = document.createRange();
          range.selectNodeContents(document.querySelector('#prose p'));
          sel.removeAllRanges(); sel.addRange(range);
          const event = new Event('copy',{bubbles:true,cancelable:true});
          let copied = '';
          Object.defineProperty(event,'clipboardData',{value:{setData:(_,s)=>{copied=s}}});
          document.dispatchEvent(event);
          return copied;
        };
        true
        """#)
        let closed = try await view.evaluateJavaScript("copyFixture()") as? String
        XCTAssertTrue(closed?.contains("$x^2$") == true)
        let opened = try await view.evaluateJavaScript("ICSApp.setQuestions(true,true); copyFixture()") as? String
        XCTAssertEqual(closed, opened)
        _ = try await view.evaluateJavaScript("ICSApp.setQuestions(true,false); copyFixture(); ICSApp.setQuestions(false,true); copyFixture()")
        let quotes = sink.events.filter { $0["type"] as? String == "questionQuote" }
        XCTAssertEqual(quotes.count, 1)
        XCTAssertEqual(quotes.first?["quote"] as? String, closed)
        let outline = sink.events.first { $0["type"] as? String == "questionOutline" }
        XCTAssertEqual((outline?["items"] as? [[String: Any]])?.count, 2)
        _ = try await view.evaluateJavaScript("document.querySelector('#prose p').dispatchEvent(new MouseEvent('mouseup',{bubbles:true})); true")
        for _ in 0..<25 {
            try await Task.sleep(for: .milliseconds(30))
            if try await view.evaluateJavaScript("!!document.querySelector('[data-act=ask]:not([hidden])')") as? Bool == true { break }
        }
        _ = try await view.evaluateJavaScript("document.querySelector('[data-act=ask]').click(); true")
        let asked = sink.events.last { $0["type"] as? String == "questionQuote" }
        XCTAssertEqual(asked?["copied"] as? Bool, false)
        XCTAssertTrue((asked?["quote"] as? String)?.contains("$x^2$") == true)
        let askAnchor = try XCTUnwrap(asked?["anchor"] as? String)
        let copyAnchor = try XCTUnwrap(quotes.first?["anchor"] as? String)
        XCTAssertEqual(askAnchor, copyAnchor)
        let location = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(askAnchor.utf8)) as? [String: Any])
        XCTAssertNil(location["id"])
        XCTAssertEqual(location["blockIndex"] as? Int, 0)
        // A selection spanning blocks cannot use the single-paragraph highlight contract.
        _ = try await view.evaluateJavaScript(#"""
        ICSApp.load({summary:'## Heading\n\nBEGIN $x^2$ '+ '中'.repeat(11000) +'\n\nLast paragraph END',title:'Fixture'},
          {readerID:'d1',allAnnotations:[],sideQuestion:true,relatedLookup:true});
        window.selectLong = () => {
          const paragraphs = document.querySelectorAll('#prose p');
          const first = paragraphs[0], last = paragraphs[paragraphs.length-1];
          const range = document.createRange();
          range.setStart(first, 0);
          range.setEnd(last, last.childNodes.length);
          const selection = window.getSelection();
          selection.removeAllRanges();
          selection.addRange(range);
          last.dispatchEvent(new MouseEvent('mouseup',{bubbles:true}));
        };
        selectLong(); true
        """#)
        for _ in 0..<25 {
            try await Task.sleep(for: .milliseconds(30))
            if try await view.evaluateJavaScript("document.querySelector('[data-act=ask]').getClientRects().length > 0") as? Bool == true { break }
        }
        let visible = try await view.evaluateJavaScript(#"""
        ['ask','note'].every(act => document.querySelector('[data-act='+act+']').getClientRects().length > 0)
        """#)
        XCTAssertEqual(visible as? Bool, true)
        let before = sink.events.count
        _ = try await view.evaluateJavaScript(#"""
        document.querySelector('[data-act=ask]').click();
        ICSApp.setQuestions(true,true);
        selectLong();
        const ev = new Event('copy',{bubbles:true,cancelable:true});
        Object.defineProperty(ev,'clipboardData',{value:{setData:(_,s)=>{window.longCopy=s}}});
        document.dispatchEvent(ev); true
        """#)
        let longQuotes = sink.events.dropFirst(before).filter { $0["type"] as? String == "questionQuote" }
        XCTAssertEqual(longQuotes.compactMap { $0["copied"] as? Bool }, [false,true])
        let text = try XCTUnwrap(longQuotes.first?["quote"] as? String)
        XCTAssertTrue(text.hasPrefix("BEGIN $x^2$") && text.hasSuffix("END") && text.count > 11000)
        XCTAssertTrue(text == longQuotes.last?["quote"] as? String)
        let clipboard = try await view.evaluateJavaScript("window.longCopy")
        XCTAssertTrue(text == clipboard as? String)
        let draft = try await view.evaluateJavaScript("ICSApp.draftAnswer('d1','Synthetic answer',null); document.querySelector('#ics-modal-input').value")
        XCTAssertEqual(draft as? String, "Synthetic answer")
        let repeated = try await view.evaluateJavaScript(#"""
        document.querySelector('.ics-ann-dialog').close();
        ICSApp.load({summary:'## Heading\n\nFirst target term earlier\n\nSecond target term later',title:'Fixture'},
          {readerID:'d2',allAnnotations:[],sideQuestion:true,relatedLookup:true});
        ICSApp.openLocation({query:'target term',heading:'Heading',questionAnchor:JSON.stringify(
          {kind:'highlight',quote:'target term',heading:'Heading',prefix:'Second ',suffix:' later',note_id:'d2'})});
        document.querySelector('.search-hit')?.textContent || ''
        """#) as? String
        XCTAssertEqual(repeated, "Second target term later")
        let restored = try await view.evaluateJavaScript(#"""
        const fixture = {title:"Repeated",summary:"## Formula\n\nLet $x^2$ be given.\n\nLet $x^2$ be given."};
        const options = {readerID:"g2",sideQuestion:true,allAnnotations:[],relatedLookup:true};
        ICSApp.load(fixture,options);
        const selected = document.querySelectorAll('#prose p')[1];
        const range = document.createRange(); range.selectNodeContents(selected);
        getSelection().removeAllRanges(); getSelection().addRange(range);
        const quote = ICSAnnotations.questionAnchor(ICS.annotationAnchors.extractSelectionAnchor(options));
        ICSApp.load({title:"Elsewhere",summary:"## Other\n\nOther lesson"},{...options,readerID:"d9"});
        ICSApp.load(fixture,{...options,request:{query:'Let x^2 be given.',questionAnchor:JSON.stringify(quote)}});
        document.querySelectorAll('#prose p')[1].classList.contains('search-hit')
        """#) as? Bool
        XCTAssertEqual(restored, true)
        try await load("chat.html", "!!window.update")
        let selected = try await view.evaluateJavaScript(#"""
        (() => {
        const select = node => {
          const r = document.createRange();
          r.selectNodeContents(node);
          const sel = window.getSelection();
          sel.removeAllRanges();
          sel.addRange(r);
          // Offscreen WKWebViews throttle animation frames. Flush the selection frame explicitly.
          const raf = window.requestAnimationFrame;
          let frame;
          window.requestAnimationFrame = callback => { frame = callback; return 1; };
          document.dispatchEvent(new Event('selectionchange'));
          window.requestAnimationFrame = raf;
          frame?.();
          return !document.getElementById('followup').hidden;
        };
        const t = {id:'follow',question:'问题',answer:'前文 $x^2$ 结尾\n\n前文 $x^2$ 结尾'};
        window.update([t], true);
        const answer = document.querySelector('.answer');
        if (select(answer)) return false;
        window.update([t], false);
        if (select(document.querySelector('.bubble'))) return false;
        if (!select(answer.querySelectorAll('p')[1])) return false;
        document.getElementById('followup').click();
        return document.getElementById('followup').hidden;
        })()
        """#)
        XCTAssertEqual(selected as? Bool, true)
        XCTAssertEqual(sink.events.last?["action"] as? String, "followUp")
        let payload = try XCTUnwrap(sink.events.last?["value"] as? String)
        let selection = try JSONSerialization.jsonObject(with: Data(payload.utf8)) as? [String: Any]
        XCTAssertEqual(selection?["quote"] as? String, "前文 $x^2$ 结尾")
        XCTAssertEqual(selection?["block"] as? Int, 1)
        let highlighted = try await view.evaluateJavaScript("""
        window.revealReply('follow', 1);
        document.querySelectorAll('.answer p')[1].getAnimations().length
        """)
        XCTAssertEqual(highlighted as? Int, 1)
        let completionMeta = try await view.evaluateJavaScript(#"""
        (() => {
          const hostile = '<img src=x onerror="window.BAD=1">讲义';
          const old = {id:'old', question:'Old', answer:'Old answer'};
          const cur = {
            id:'cur',
            question:'New',
            answer:'段落\n\n',
            contextNotes:[hostile],
            elapsedMS:37000
          };
          window.BAD = 0;
          window.update([old, cur], true);
          const streamDs = [...document.querySelectorAll('details.tools')];
          const streamAns = [...document.querySelectorAll('.answer')];
          if (streamDs.length !== 2 || streamAns.length !== 2) return false;
          const streamingBefore = streamDs[1].nextSibling === streamAns[1] &&
            !!(streamAns[1].compareDocumentPosition(streamDs[1]) & Node.DOCUMENT_POSITION_PRECEDING);
          const streamingPos = [...streamDs[1].parentElement.children].indexOf(streamDs[1]);
          cur.answer = '段落\n\n'.repeat(40) + '结尾';
          window.update([old, cur], false);
          const ds = [...document.querySelectorAll('details.tools')];
          const ans = [...document.querySelectorAll('.answer')];
          if (ds.length !== 2 || ans.length !== 2) return false;
          const [oldD, curD] = ds;
          const curAns = ans[1];
          const sum = curD.querySelector('summary')?.textContent || '';
          const oldText = oldD.parentElement?.textContent || oldD.textContent;
          const visible = oldD.hidden &&
            !/\d+\s*(?:s|ms|秒|分)/i.test(oldText) &&
            !curD.hidden && !curD.open &&
            curD.getClientRects().length > 0 &&
            streamingBefore &&
            curD === streamDs[1] &&
            curAns === streamAns[1] &&
            curD.nextSibling === curAns &&
            [...curD.parentElement.children].indexOf(curD) === streamingPos &&
            !!(curAns.compareDocumentPosition(curD) & Node.DOCUMENT_POSITION_PRECEDING) &&
            sum.includes('37') &&
            curD.textContent.includes(hostile) &&
            !curD.querySelector('img,script') &&
            !window.BAD;
          window.update([{id:'time',answer:'ok',elapsedMS:2600}],false);
          const timed = document.querySelector('details.tools');
          const timedAns = document.querySelector('.answer');
          if (timed.hidden || timed.nextSibling !== timedAns || timed.querySelector('summary').textContent !== '用时 3 秒') return false;
          window.update({id:'time',answer:'ok',elapsedMS:2600,reused:true,contextNotes:['讲义']},false);
          if (!timed.textContent.includes('已复用上下文') || !timed.textContent.includes('沿用笔记 · 讲义')) return false;
          window.update({id:'time',answer:'ok',elapsedMS:2600,cachedTokens:123},false);
          if (!timed.textContent.includes('缓存命中 123') || timed.textContent.includes('沿用笔记')) return false;
          return visible && !timed.hidden && timed.nextSibling === timedAns
            && timed.querySelector('summary').textContent === '用时 3 秒'
            && timed.querySelector('.reasoning').hidden;
        })()
        """#) as? Bool
        XCTAssertEqual(completionMeta, true)
        let activity = try await view.evaluateJavaScript(#"""
        (() => {
          const turn = {id:'activity',activity:'正在搜索网页'};
          window.update([turn],true);
          const d = document.querySelector('details.tools');
          const a = document.querySelector('.answer');
          const started = d.hidden && d.nextSibling === a && document.querySelector('.thinking').textContent === turn.activity;
          turn.tools = ['读取笔记'];
          window.update(turn,true);
          if (d.hidden || d.nextSibling !== a || d.querySelector('summary').textContent !== turn.activity) return false;
          d.open = true;
          turn.tools = ['搜索网页 · <script>bad()</script>', '查阅笔记'];
          turn.reasoning = '对照 <img src=x onerror=bad()> 与定义';
          window.update(turn,false);
          return started && d.open && d.nextSibling === a && d.querySelectorAll('li').length === 2 &&
            d.querySelector('.reasoning').textContent === turn.reasoning &&
            !d.querySelector('img,script') && !d.querySelector('summary').textContent.includes('正在');
        })()
        """#) as? Bool
        XCTAssertEqual(activity, true)
        let counts = try await view.evaluateJavaScript(#"""
        window.turn={id:'1',question:'Example',answer:'$x^2$\n\n|A|B|\n|-|-|\n|1|2|\n\n```js\nlet n=1\n```\n\n[来源](note:d1) [站点](https://example.org) <img src="https://invalid.invalid" onerror="window.BAD=1"><style>body{display:none}</style>',tools:['读取目录']};
        window.update([turn],true);
        document.querySelector('details').open=true;
        turn.answer+='\n\n更新';
        window.update([turn],false);
        document.querySelector('[data-action=copy]').click();
        ['.katex','table','pre code','[data-link="note:d1"]','[data-link^="https"]','details[open]','.answer img,.answer style,.answer [onclick]'].map(x=>document.querySelectorAll(x).length)
        """#) as? [Int]
        XCTAssertEqual(counts, [1,1,1,1,1,1,0])
        XCTAssertEqual(sink.events.last?["action"] as? String, "copy")
        _ = try await view.evaluateJavaScript(#"""
        window.update([{id:'cite',answer:'[条件概率](note:d2)',references:[{id:'rid',noteID:'d2',title:'课堂'}]}],false);
        document.querySelector('.answer [data-link]').click();
        document.querySelector('.refs [data-source]').click();
        true
        """#)
        let links = sink.events.suffix(2).compactMap { $0["value"] as? String }
        XCTAssertEqual(links, ["note:d2#条件概率", "note:d2#条件概率"])
        let ref = try XCTUnwrap(SQSource.reference(String(try XCTUnwrap(links.first).dropFirst(5)), titles: ["d2":"课堂"]))
        XCTAssertEqual(ref.heading, "条件概率")
        XCTAssertNil(SQSource.reference("d9#条件概率", titles: ["d2":"课堂"]))
        let count = try await view.evaluateJavaScript(#"""
        window.update([{id:'web', answer:'ok', webSources:['https://example.org/doc','javascript:alert(1)','https://user@example.org/']}],false);
        document.querySelector('.refs [data-link]').click();
        document.querySelectorAll('.refs [data-link]').length
        """#)
        XCTAssertEqual(count as? Int, 1)
        XCTAssertEqual(sink.events.last?["value"] as? String, "https://example.org/doc")
        try await load("reader.html", "!!window.ICSApp")
        _ = try await view.evaluateJavaScript(#"""
        ICSApp.load({summary:'## 第一章\n\n'+ '前文。\n\n'.repeat(50)+'### 2. 条件概率\n\n'+ '正文。\n\n'.repeat(30),title:'课堂'},
          {readerID:'d2',allAnnotations:[],sideQuestion:true,request:{heading:'条件概率'}});
        true
        """#)
        try await Task.sleep(for: .milliseconds(230))
        let hit = try await view.evaluateJavaScript("document.querySelector('h3.search-hit')?.textContent || ''") as? String
        XCTAssertTrue(hit?.contains("条件概率") == true)
        let moved = try await view.evaluateJavaScript("scrollY > 100") as? Bool
        XCTAssertEqual(moved, true)
        let ambiguous = try await view.evaluateJavaScript(#"""
        ICSApp.load({summary:'## 同名\n\nA\n\n## 同名\n\nB',title:'课堂'},
          {readerID:'d3',allAnnotations:[],sideQuestion:true,request:{heading:'同名'}});
        !!document.querySelector('.search-hit')
        """#) as? Bool
        XCTAssertEqual(ambiguous, false)
        try await load("chat.html", "!!window.update")
        let linkTest = try await view.evaluateJavaScript(#"""
        window.update([{id:'2',answer:'`[示例](note:d1)`\n\n```md\n[代码](note:d2)\n```\n\n[标题](note:d3 "出处") [讲义][ref]\n\n[ref]: note:g2\n\n[网页](https://example.org)'}],false);
        [...document.querySelectorAll('.answer code,.answer [data-link]')].map(el => el.dataset.link || el.textContent.trim())
        """#) as? [String]
        XCTAssertEqual(linkTest, ["[示例](note:d1)", "[代码](note:d2)", "note:d3", "note:g2", "https://example.org/"])
    }
}
