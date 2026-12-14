import Foundation

/// Splits lecture markdown into structure-aware, anchorable sub-passages while
/// preserving atomic math blocks, fenced code blocks, and exact source ranges.
struct MarkdownChunker: Sendable {
    enum Role: String, Sendable {
        case prose
        case listItem
        case formula
        case code
        case definition
        case theorem
        case proof
        case example
        case callout
    }

    struct Chunk: Sendable {
        let lectureID: String
        let sectionID: String
        let parentSectionID: String?
        let headingDepth: Int
        let headings: [String]
        let disambiguatedHeadingPath: String
        let role: Role
        let sourceRange: Range<String.Index>
        let text: String
        var preview: String? = nil
        let anchor: String
        let isCallout: Bool
    }

    private struct RawLine {
        let range: Range<String.Index>
        let raw: Substring
        let trimmed: Substring
    }

    private enum InlineSegment {
        case plain(String, Range<String.Index>)
        case math(String, Range<String.Index>)
    }

    private static let targetChunkChars = 320
    private static let minSplitChars = 140
    private static let hardSplitChars = 420

    private static let displayMathEnvs: Set<String> = [
        "aligned", "align", "align*", "gather", "gather*", "equation", "equation*",
        "cases", "dcases", "split", "multline", "multline*", "pmatrix", "bmatrix", "vmatrix"
    ]

    static func chunk(id: String, markdown: String) -> [Chunk] {
        guard !markdown.isEmpty else { return [] }
        let lines = splitLinesPreservingRanges(markdown)
        var chunks: [Chunk] = []

        var headingStack: [(depth: Int, title: String, sectionID: String)] = []
        var sectionCounter = 0
        var pathCounts: [String: Int] = [:]
        var currentSectionID = "\(id)#s0"
        var currentParentSectionID: String? = nil
        var currentHeadingDepth = 0
        var currentDisambiguatedPath = ""

        var pendingLines: [RawLine] = []
        var pendingIsList = false

        func currentHeadings() -> [String] { headingStack.map(\.title) }
        func currentIsCallout() -> Bool {
            headingStack.contains { h in
                h.title.contains("课程事项提醒") || h.title.contains("作业与课程事项") || h.title.contains("尚需确认")
            }
        }

        func emitChunk(role: Role, range: Range<String.Index>, text: String, preview: String? = nil) {
            let cleaned = collapseSpaces(text)
            guard !cleaned.isEmpty else { return }
            let anchor = String(cleaned.prefix(32))
            chunks.append(Chunk(
                lectureID: id,
                sectionID: currentSectionID,
                parentSectionID: currentParentSectionID,
                headingDepth: currentHeadingDepth,
                headings: currentHeadings(),
                disambiguatedHeadingPath: currentDisambiguatedPath,
                role: role,
                sourceRange: range,
                text: cleaned,
                preview: preview == cleaned ? nil : preview,
                anchor: anchor,
                isCallout: currentIsCallout()
            ))
        }

        func flushPending() {
            guard !pendingLines.isEmpty else { return }
            defer {
                pendingLines.removeAll(keepingCapacity: true)
                pendingIsList = false
            }
            let first = pendingLines[0]
            let last = pendingLines[pendingLines.count - 1]
            let fullRange = first.range.lowerBound..<last.range.upperBound
            let joinedRaw = pendingLines.map { String($0.trimmed) }.joined(separator: " ")
            let preview = cleanMarkdown(joinedRaw, keepMath: true)
            let cleanedFull = collapseSpaces(cleanMathDelimiters(preview))
            guard !cleanedFull.isEmpty else { return }

            let role = classifyRole(headings: currentHeadings(), text: cleanedFull, isList: pendingIsList, isCallout: currentIsCallout())
            if cleanedFull.count <= targetChunkChars {
                emitChunk(role: role, range: fullRange, text: cleanedFull, preview: preview)
                return
            }

            // Split long paragraphs / list items at sentence boundaries, keeping inline math intact.
            let segments = segmentInlineMath(joinedRaw, baseStart: first.range.lowerBound)
            let pieces = splitSegments(segments, fallbackRange: fullRange)
            if pieces.isEmpty {
                emitChunk(role: role, range: fullRange, text: cleanedFull, preview: preview)
            } else {
                for piece in pieces {
                    let text = cleanMarkdown(piece.raw)
                    if !text.isEmpty {
                        emitChunk(role: role, range: piece.range, text: text, preview: cleanMarkdown(piece.raw, keepMath: true))
                    }
                }
            }
        }

        var idx = 0
        while idx < lines.count {
            let line = lines[idx]
            let trimmed = line.trimmed

            if trimmed.isEmpty {
                flushPending()
                idx += 1
                continue
            }

            // Skip raw HTML tags or markdown image lines outside fenced blocks.
            if trimmed.hasPrefix("<") || trimmed.hasPrefix("![") {
                flushPending()
                idx += 1
                continue
            }

            // 1. Fenced code block (``` or ~~~)
            if let fence = fenceMarker(trimmed) {
                flushPending()
                var endIdx = idx
                var bodyLines: [Substring] = []
                var j = idx + 1
                while j < lines.count {
                    endIdx = j
                    if lines[j].trimmed.hasPrefix(fence) {
                        break
                    }
                    bodyLines.append(lines[j].raw)
                    j += 1
                }
                let range = line.range.lowerBound..<lines[endIdx].range.upperBound
                let codeBody = bodyLines.joined(separator: " ")
                let fallback = codeBody.trimmingCharacters(in: .whitespacesAndNewlines)
                emitChunk(role: .code, range: range, text: fallback.isEmpty ? String(trimmed) : fallback)
                idx = endIdx + 1
                continue
            }

            // 2. Display math block ($$...$$, \[...\], or \begin{aligned}...\end{aligned})
            if let displayEnd = matchDisplayMathBlock(lines: lines, startIndex: idx) {
                flushPending()
                let slice = lines[idx...displayEnd].map { String($0.trimmed) }.joined(separator: " ")
                let cleaned = cleanMathDelimiters(slice)
                let range = line.range.lowerBound..<lines[displayEnd].range.upperBound
                emitChunk(role: .formula, range: range, text: cleaned, preview: "$$" + cleaned + "$$")
                idx = displayEnd + 1
                continue
            }

            // 3. ATX Heading (# .. ######)
            let depth = trimmed.prefix { $0 == "#" }.count
            if (1...6).contains(depth), trimmed.dropFirst(depth).first?.isWhitespace == true {
                flushPending()
                let title = cleanMarkdown(String(trimmed.dropFirst(depth)))
                while let last = headingStack.last, last.depth >= depth {
                    headingStack.removeLast()
                }
                sectionCounter += 1
                let newSectionID = "\(id)#s\(sectionCounter)"
                currentParentSectionID = headingStack.last?.sectionID
                headingStack.append((depth, title, newSectionID))
                currentSectionID = newSectionID
                currentHeadingDepth = depth

                let rawPath = headingStack.map(\.title).joined(separator: " / ")
                let count = (pathCounts[rawPath] ?? 0) + 1
                pathCounts[rawPath] = count
                currentDisambiguatedPath = count > 1 ? "\(rawPath) (\(count))" : rawPath
                idx += 1
                continue
            }

            // 4. Blockquote / List item / Structural lead-in
            let isBulletOrQuote = isListOrQuoteStart(trimmed)
            let isLeadIn = isStructuralLeadIn(trimmed)
            if isBulletOrQuote {
                flushPending()
                pendingLines = [line]
                pendingIsList = !trimmed.hasPrefix(">")
            } else if isLeadIn && !pendingLines.isEmpty {
                flushPending()
                pendingLines = [line]
                pendingIsList = false
            } else {
                if pendingIsList && line.raw.first?.isWhitespace != true {
                    flushPending()
                }
                pendingLines.append(line)
            }
            idx += 1
        }
        flushPending()
        return chunks
    }

    private static func splitLinesPreservingRanges(_ text: String) -> [RawLine] {
        var result: [RawLine] = []
        var start = text.startIndex
        while start < text.endIndex {
            let lineEnd = text[start...].firstIndex(where: \.isNewline) ?? text.endIndex
            let raw = text[start..<lineEnd]
            let trimmedLeading = raw.drop(while: { $0 == " " || $0 == "\t" })
            var cleanEnd = trimmedLeading.endIndex
            while cleanEnd > trimmedLeading.startIndex {
                let prev = trimmedLeading.index(before: cleanEnd)
                let ch = trimmedLeading[prev]
                if ch == " " || ch == "\t" || ch == "\r" {
                    cleanEnd = prev
                } else {
                    break
                }
            }
            let trimmedSlice = trimmedLeading[trimmedLeading.startIndex..<cleanEnd]
            result.append(RawLine(range: start..<lineEnd, raw: raw, trimmed: trimmedSlice))
            if lineEnd == text.endIndex { break }
            start = text.index(after: lineEnd)
            if text[lineEnd] == "\r", start < text.endIndex, text[start] == "\n" {
                start = text.index(after: start)
            }
        }
        return result
    }

    private static func fenceMarker(_ trimmed: Substring) -> String? {
        if trimmed.hasPrefix("```") { return "```" }
        if trimmed.hasPrefix("~~~") { return "~~~" }
        return nil
    }

    private static func matchDisplayMathBlock(lines: [RawLine], startIndex: Int) -> Int? {
        let first = lines[startIndex].trimmed
        if first.hasPrefix("$$") {
            let afterOpen = first.dropFirst(2)
            if afterOpen.contains("$$") { return startIndex }
            var j = startIndex + 1
            while j < lines.count {
                if lines[j].trimmed.contains("$$") { return j }
                j += 1
            }
            return lines.count - 1
        }
        if first.hasPrefix("\\[") {
            let afterOpen = first.dropFirst(2)
            if afterOpen.contains("\\]") { return startIndex }
            var j = startIndex + 1
            while j < lines.count {
                if lines[j].trimmed.contains("\\]") { return j }
                j += 1
            }
            return lines.count - 1
        }
        for env in displayMathEnvs {
            let beginTag = "\\begin{\(env)}"
            if first.hasPrefix(beginTag) {
                let endTag = "\\end{\(env)}"
                if first.contains(endTag) { return startIndex }
                var j = startIndex + 1
                while j < lines.count {
                    if lines[j].trimmed.contains(endTag) { return j }
                    j += 1
                }
                return lines.count - 1
            }
        }
        return nil
    }

    private static func isListOrQuoteStart(_ trimmed: Substring) -> Bool {
        if trimmed.hasPrefix("> ") || trimmed == ">" { return true }
        if trimmed.hasPrefix("- ") || trimmed.hasPrefix("* ") || trimmed.hasPrefix("+ ") { return true }
        let digits = trimmed.prefix(while: \.isNumber)
        if !digits.isEmpty {
            let rest = trimmed.dropFirst(digits.count)
            if rest.hasPrefix(". ") || rest.hasPrefix(") ") { return true }
        }
        return false
    }

    private static func isStructuralLeadIn(_ trimmed: Substring) -> Bool {
        let stripped = trimmed
            .replacingOccurrences(of: "**", with: "")
            .trimmingCharacters(in: .whitespaces)
        let prefixes = ["定义", "定理", "引理", "命题", "推论", "公理", "性质", "条件", "证明", "注：", "注:", "例题", "例 ", "反例"]
        return prefixes.contains { stripped.hasPrefix($0) }
    }

    private static func classifyRole(headings: [String], text: String, isList: Bool, isCallout: Bool) -> Role {
        if isCallout { return .callout }
        let headLast = headings.last ?? ""
        let prefix = String(text.prefix(18))
        if prefix.hasPrefix("证明") || prefix.hasPrefix("证法") || headLast.contains("证明") {
            return .proof
        }
        if prefix.hasPrefix("定义") || headLast.contains("定义") {
            return .definition
        }
        if ["定理", "引理", "命题", "推论", "条件", "性质", "准则"].contains(where: { prefix.hasPrefix($0) || headLast.contains($0) }) {
            return .theorem
        }
        if ["例题", "反例"].contains(where: { prefix.hasPrefix($0) || headLast.contains($0) }) || prefix.hasPrefix("例 ") {
            return .example
        }
        return isList ? .listItem : .prose
    }

    private static let headingStripRegex = try! NSRegularExpression(pattern: #"^(?:#{1,6}|>|[-+*]|\d+[.)])\s+"#)
    private static let linkTextRegex = try! NSRegularExpression(pattern: #"\[([^\]]+)\]\([^)]*\)"#)
    private static let whitespaceRegex = try! NSRegularExpression(pattern: #"\s+"#)

    static func cleanMarkdown(_ raw: String, keepMath: Bool = false) -> String {
        var s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        let fullRange1 = NSRange(s.startIndex..<s.endIndex, in: s)
        s = headingStripRegex.stringByReplacingMatches(in: s, range: fullRange1, withTemplate: "")
        let fullRange2 = NSRange(s.startIndex..<s.endIndex, in: s)
        s = linkTextRegex.stringByReplacingMatches(in: s, range: fullRange2, withTemplate: "$1")
        if !keepMath { s = cleanMathDelimiters(s) }
        s = s.replacingOccurrences(of: "**", with: "")
        s = s.replacingOccurrences(of: "`", with: "")
        return collapseSpaces(s)
    }

    private static func cleanMathDelimiters(_ raw: String) -> String {
        raw.replacingOccurrences(of: "$$", with: "")
            .replacingOccurrences(of: "$", with: "")
            .replacingOccurrences(of: "\\[", with: "")
            .replacingOccurrences(of: "\\]", with: "")
            .replacingOccurrences(of: "\\(", with: "")
            .replacingOccurrences(of: "\\)", with: "")
    }

    private static func collapseSpaces(_ raw: String) -> String {
        let range = NSRange(raw.startIndex..<raw.endIndex, in: raw)
        return whitespaceRegex.stringByReplacingMatches(in: raw, range: range, withTemplate: " ")
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private static func segmentInlineMath(_ raw: String, baseStart: String.Index) -> [InlineSegment] {
        var segments: [InlineSegment] = []
        var idx = raw.startIndex
        var plainStart = idx

        func flushPlain(upTo end: String.Index) {
            if plainStart < end {
                let sub = String(raw[plainStart..<end])
                segments.append(.plain(sub, baseStart..<baseStart))
            }
        }

        while idx < raw.endIndex {
            if raw[idx] == "\\" {
                let next = raw.index(after: idx)
                if next < raw.endIndex && raw[next] == "(" {
                    if let close = raw[raw.index(after: next)...].range(of: "\\)") {
                        flushPlain(upTo: idx)
                        let mathEnd = close.upperBound
                        segments.append(.math(String(raw[idx..<mathEnd]), baseStart..<baseStart))
                        idx = mathEnd
                        plainStart = idx
                        continue
                    }
                }
            } else if raw[idx] == "$" {
                let next = raw.index(after: idx)
                let isDouble = next < raw.endIndex && raw[next] == "$"
                let searchFrom = isDouble ? raw.index(after: next) : next
                let delim = isDouble ? "$$" : "$"
                if searchFrom < raw.endIndex, let close = raw[searchFrom...].range(of: delim) {
                    flushPlain(upTo: idx)
                    let mathEnd = close.upperBound
                    segments.append(.math(String(raw[idx..<mathEnd]), baseStart..<baseStart))
                    idx = mathEnd
                    plainStart = idx
                    continue
                }
            }
            idx = raw.index(after: idx)
        }
        flushPlain(upTo: raw.endIndex)
        return segments
    }

    private static func splitSegments(_ segments: [InlineSegment], fallbackRange: Range<String.Index>) -> [(raw: String, range: Range<String.Index>)] {
        // Flatten into indivisible atomic tokens (inline math stays whole; plain text splits at sentence boundaries).
        var units: [String] = []
        let sentenceClosers: Set<Character> = ["。", "！", "？", "；", ".", "!", "?", ";"]

        for seg in segments {
            switch seg {
            case .math(let tex, _):
                units.append(tex)
            case .plain(let str, _):
                var buf = ""
                var i = str.startIndex
                while i < str.endIndex {
                    let ch = str[i]
                    buf.append(ch)
                    let next = str.index(after: i)
                    let isAsciiPunct = (ch == "." || ch == "!" || ch == "?" || ch == ";")
                    let nextIsBoundary = next == str.endIndex || str[next].isWhitespace
                    if sentenceClosers.contains(ch) && (!isAsciiPunct || nextIsBoundary) {
                        units.append(buf)
                        buf = ""
                    }
                    i = next
                }
                if !buf.isEmpty { units.append(buf) }
            }
        }

        // Group atomic units into ~320-char chunks without breaking inside inline math.
        var results: [(raw: String, range: Range<String.Index>)] = []
        var current = ""
        var currentVisibleLen = 0

        func flushCurrent() {
            let trimmed = current.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty {
                results.append((trimmed, fallbackRange))
            }
            current = ""
            currentVisibleLen = 0
        }

        for unit in units {
            let unitVisibleLen = cleanMarkdown(unit).count
            let isMathUnit = unit.hasPrefix("$") || unit.hasPrefix("\\(")
            if !current.isEmpty && currentVisibleLen >= minSplitChars && currentVisibleLen + unitVisibleLen > targetChunkChars {
                flushCurrent()
            }
            if !isMathUnit && unitVisibleLen > hardSplitChars {
                // Only hard-split an overly long plain sentence with no math.
                if !current.isEmpty { flushCurrent() }
                for part in splitOverlongPlain(unit) {
                    results.append((part, fallbackRange))
                }
                continue
            }
            current += unit
            currentVisibleLen += unitVisibleLen
        }
        flushCurrent()
        return results
    }

    private static func splitOverlongPlain(_ text: String) -> [String] {
        var parts: [String] = []
        var start = text.startIndex
        while start < text.endIndex {
            let maxEnd = text.index(start, offsetBy: targetChunkChars, limitedBy: text.endIndex) ?? text.endIndex
            if maxEnd == text.endIndex {
                parts.append(String(text[start..<maxEnd]))
                break
            }
            let window = text[start..<maxEnd]
            let breakIdx = window.lastIndex(where: { $0 == "，" || $0 == "," || $0 == "、" || $0 == " " })
                .map { text.index(after: $0) }
                ?? maxEnd
            let safeEnd = breakIdx > start ? breakIdx : maxEnd
            parts.append(String(text[start..<safeEnd]))
            start = safeEnd
        }
        return parts
    }
}
