import PDFKit
import Vision

// The queue may outlive the app. Resolve only the materials approved at setup.
@main
struct HandoutPages {
    struct Input: Decodable {
        let course: String
        let search: HandoutSearch
        let picks: [Pick]?
    }
    struct Pick: Decodable {
        let id: UUID
        let number: Int
    }
    struct Candidate: Encodable {
        let id: UUID
        let number: Int
        let text: String
    }

    static func excerpt(_ page: PDFPage) throws -> String {
        var text = page.string ?? ""
        if text.filter({ $0.isLetter }).count < 15 {
            let image = page.thumbnail(of: CGSize(width: 1250, height: 1250), for: .cropBox)
            if let bitmap = image.cgImage(forProposedRect: nil, context: nil, hints: nil) {
                let request = VNRecognizeTextRequest()
                request.recognitionLanguages = ["zh-Hans", "en-US"]
                request.recognitionLevel = .fast
                try VNImageRequestHandler(cgImage: bitmap).perform([request])
                text += " " + (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
            }
        }
        return String(text.split(whereSeparator: \.isWhitespace).joined(separator: " ").prefix(320))
    }

    static func run(_ input: Input, root: URL) throws -> Data {
        let search = input.search
        guard search.scope.range(of: "^[a-f0-9]{64}$", options: .regularExpression) != nil else {
            throw BridgeError(message: "资料库标识无效。")
        }
        let shelf = MaterialShelf(root: root, scopeHash: search.scope, course: input.course)
        let items = try shelf.load()
        let selected = try search.sources.map { source in
            guard let item = items.first(where: { $0.id == source.id }), item.digest == source.digest,
                  source.offset == item.offset, !item.text else {
                throw BridgeError(message: "讲义或页码设置有变化，请重新选择。")
            }
            return item
        }
        if let picks = input.picks {
            var ranges = [UUID: [String]]()
            for pick in picks {
                guard selected.contains(where: { $0.id == pick.id }) else {
                    throw BridgeError(message: "所选页面超出授权范围。")
                }
                ranges[pick.id, default: []].append(String(pick.number))
            }
            let result = try shelf.request(ranges.mapValues { $0.joined(separator: ",") }, model: "", instructions: "")
            return try JSONEncoder().encode(result.pages)
        }
        var pages = [Candidate]()
        for item in selected {
            guard let document = PDFDocument(data: try shelf.verified(item)) else {
                throw BridgeError(message: "无法读取讲义。")
            }
            for i in 0..<document.pageCount where i >= item.offset {
                try autoreleasepool {
                    guard let page = document.page(at: i) else { return }
                    let text = try excerpt(page)
                    if !text.isEmpty { pages.append(Candidate(id: item.id, number: i + 1 - item.offset, text: text)) }
                }
                if pages.count > 2000 { throw BridgeError(message: "超过 2000 页，请缩小讲义范围。") }
            }
        }
        return try JSONEncoder().encode(pages)
    }

    static func main() {
        do {
            let input = try JSONDecoder().decode(Input.self, from: FileHandle.standardInput.readDataToEndOfFile())
            let root = URL.applicationSupportDirectory.appending(path: "iCourseNotes/CourseMaterials")
            FileHandle.standardOutput.write(try run(input, root: root))
        } catch {
            let message = (error as? BridgeError)?.message ?? "无法读取讲义，请检查文件或改用手动选页。"
            FileHandle.standardError.write(Data(message.utf8))
            exit(1)
        }
    }
}
