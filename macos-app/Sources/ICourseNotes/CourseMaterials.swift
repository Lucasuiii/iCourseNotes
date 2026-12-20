import CryptoKit
import PDFKit
import Vision

struct CourseMaterial: Codable, Identifiable, Equatable, Sendable {
    var id = UUID()
    var name: String
    var kind: String
    var reference: URL?
    let digest: String
    let count: Int
    let text: Bool
    var offset = 0
    var preferred = false

    func numbers(_ input: String) throws -> [Int] {
        if text { return [1] }
        var result = Set<Int>()
        for part in input.replacingOccurrences(of: "，", with: ",")
            .replacingOccurrences(of: "、", with: ",").replacingOccurrences(of: "–", with: "-")
            .components(separatedBy: ",") {
            let ends = part.components(separatedBy: "-").map { Int($0.trimmingCharacters(in: .whitespaces)) }
            guard ends.count <= 2, let first = ends[0], let last = ends[ends.count - 1],
                  first > 0, first <= last, first > -offset, last <= count - offset else {
                throw BridgeError(message: "\(name) 页码无效，请按印刷页码填写，如 3–8, 12。")
            }
            guard last - first < 24 else { throw BridgeError(message: "每讲最多选择 24 页。") }
            result.formUnion(first...last)
        }
        return result.sorted()
    }
}

struct HandoutPage: Encodable, Sendable {
    let id: UUID
    let digest: String
    let number: Int
    let text: Bool
    let data: Data
}

struct HandoutSearch: Codable, Sendable {
    struct Source: Codable, Sendable {
        let id: UUID
        let digest: String
        let offset: Int
    }
    let scope: String
    let sources: [Source]
    var exhaustive: Bool?
}

struct HandoutAPI: Codable, Hashable, Sendable {
    let id: String
    let kind: String
    let base: String
    let model: String
    let name: String
    var effort: String?
}

struct HandoutRequest: Encodable, Sendable {
    let course: String
    let model: String
    let instructions: String
    let pages: [HandoutPage]
    var search: HandoutSearch?
    var api: HandoutAPI?
    var textOnly = false
}

struct HandoutCitation: Decodable {
    let id: UUID
    let digest: String
    let pages: [Int]
}

struct MaterialShelf: Sendable {
    let folder: URL
    let course: String
    private var catalog: URL { folder.appending(path: "index.json") }

    init(root: URL, scope: String, course: String) {
        self.init(root: root, scopeHash: Self.hash(Data(scope.utf8)), course: course)
    }

    init(root: URL, scopeHash: String, course: String) {
        self.course = course
        folder = root.appending(path: scopeHash)
            .appending(path: Self.hash(Data(course.utf8)))
    }

    private static func hash(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    func url(_ item: CourseMaterial) -> URL {
        item.reference ?? folder.appending(path: item.id.uuidString + (item.text ? ".txt" : ".pdf"))
    }

    func load() throws -> [CourseMaterial] {
        guard FileManager.default.fileExists(atPath: catalog.path) else { return [] }
        return try JSONDecoder().decode([CourseMaterial].self, from: Data(contentsOf: catalog))
    }

    func save(_ items: [CourseMaterial]) throws {
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        try JSONEncoder().encode(items).write(to: catalog, options: .atomic)
    }

    private enum Duplicate: LocalizedError {
        case content
        var errorDescription: String? { "本课程已经有相同文件。" }
    }

    struct Batch: Sendable {
        var added: [CourseMaterial] = []
        var duplicates = 0
        var failures: [String] = []
    }

    func importSelection(_ urls: [URL], copy: Bool) -> Batch {
        var result = Batch()
        var files: [URL] = []
        let manager = FileManager.default
        for url in urls {
            guard url.isFileURL else { result.failures.append("仅支持本机文件"); continue }
            if (try? url.resourceValues(forKeys: [.isDirectoryKey]).isDirectory) != true {
                files.append(url)
                continue
            }
            guard let entries = manager.enumerator(at: url, includingPropertiesForKeys: [.isRegularFileKey, .isSymbolicLinkKey],
                options: [.skipsHiddenFiles, .skipsPackageDescendants], errorHandler: { path, error in
                    result.failures.append("\(path.lastPathComponent) \(error.localizedDescription)")
                    return true
                }) else { result.failures.append(url.lastPathComponent); continue }
            for case let file as URL in entries where ["pdf", "md", "txt"].contains(file.pathExtension.lowercased()) {
                do {
                    let info = try file.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey])
                    if info.isRegularFile == true && info.isSymbolicLink != true { files.append(file) }
                } catch { result.failures.append(file.lastPathComponent) }
            }
        }
        for file in files.sorted(by: { $0.path.localizedStandardCompare($1.path) == .orderedAscending }) {
            do { result.added.append(try autoreleasepool { try importFile(file, copy: copy) }) }
            catch Duplicate.content { result.duplicates += 1 }
            catch { result.failures.append("\(file.lastPathComponent) \(error.localizedDescription)") }
        }
        return result
    }

    func importFile(_ file: URL, copy: Bool) throws -> CourseMaterial {
        guard ["md", "txt", "pdf"].contains(file.pathExtension.lowercased()),
              try file.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile == true else {
            throw BridgeError(message: "仅支持 PDF、Markdown 和 TXT 文件。")
        }
        let data = try Data(contentsOf: file)
        let text = file.pathExtension.lowercased() != "pdf"
        let count: Int
        if text {
            guard data.count <= 100_000, String(data: data, encoding: .utf8) != nil else {
                throw BridgeError(message: "仅支持 100 KB 以内的 UTF-8 文本。")
            }
            count = 1
        } else {
            guard let doc = PDFDocument(data: data), !doc.isLocked, doc.pageCount > 0 else {
                throw BridgeError(message: "无法读取 PDF，请先解锁或检查文件。")
            }
            count = doc.pageCount
        }
        var items = try load()
        let item = CourseMaterial(name: file.deletingPathExtension().lastPathComponent, kind: "讲义",
                                  reference: copy ? nil : file, digest: Self.hash(data), count: count,
                                  text: text, preferred: items.isEmpty)
        guard !items.contains(where: { $0.digest == item.digest }) else {
            throw Duplicate.content
        }
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        if copy { try data.write(to: url(item), options: .atomic) }
        items.append(item)
        do { try save(items) }
        catch {
            if copy { try? FileManager.default.removeItem(at: url(item)) }
            throw error
        }
        return item
    }

    func relink(_ item: CourseMaterial, to url: URL) throws {
        var list = try load()
        guard item.reference != nil, let i = list.firstIndex(of: item), url.isFileURL else {
            throw BridgeError(message: "请选择原文件。")
        }
        list[i].reference = url
        _ = try verified(list[i])
        try save(list)
    }

    func remove(_ item: CourseMaterial) throws {
        let items = try load()
        guard items.contains(item) else { throw BridgeError(message: "资料已更新，请重新打开。") }
        try save(items.filter { $0.id != item.id })
        if item.reference == nil { try FileManager.default.removeItem(at: url(item)) }
    }

    func verified(_ item: CourseMaterial) throws -> Data {
        guard url(item).isFileURL else { throw BridgeError(message: "只能使用本机文件。") }
        let data = try Data(contentsOf: url(item))
        guard item.digest == Self.hash(data) else {
            throw BridgeError(message: "引用的文件已变化，请重新导入，避免引用错误页面。")
        }
        return data
    }

    static func pageText(_ page: PDFPage, forSearch: Bool = false) throws -> String {
        var text = page.string ?? ""
        if text.filter({ $0.isLetter }).count < (forSearch ? 80 : 15) {
            let image = page.thumbnail(of: CGSize(width: 1250, height: 1250), for: .cropBox)
            if let bitmap = image.cgImage(forProposedRect: nil, context: nil, hints: nil) {
                let request = VNRecognizeTextRequest()
                request.recognitionLanguages = ["zh-Hans", "en-US"]
                request.recognitionLevel = forSearch ? .accurate : .fast
                try VNImageRequestHandler(cgImage: bitmap).perform([request])
                let recognized = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
                if !text.contains(recognized) { text += " " + recognized }
            }
        }
        return String(text.split(whereSeparator: \.isWhitespace).joined(separator: " "))
    }

    func request(_ selection: [UUID: String], model: String, instructions: String, textOnly: Bool = false) throws -> HandoutRequest {
        let items = try load().filter { selection[$0.id] != nil }
        guard !items.isEmpty, items.count == selection.count, instructions.count <= 2000 else {
            throw BridgeError(message: "请选取有效的课程资料，附加要求限 2000 字。")
        }
        var pages = [HandoutPage]()
        for item in items {
            let numbers = try item.numbers(selection[item.id] ?? "")
            guard pages.count + numbers.count <= 24 else { throw BridgeError(message: "每讲最多选择 24 页。") }
            let data = try verified(item)
            let doc = item.text ? nil : PDFDocument(data: data)
            for number in numbers {
                let bytes = try autoreleasepool { () throws -> Data in
                    if item.text { return data }
                    guard let page = doc?.page(at: number + item.offset - 1) else {
                        throw BridgeError(message: "PDF 页面不存在。")
                    }
                    if textOnly {
                        let text = try Self.pageText(page)
                        guard !text.isEmpty else { throw BridgeError(message: "未识别到页面文字，请使用支持图片的模型。") }
                        return Data(text.utf8)
                    }
                    let image = page.thumbnail(of: CGSize(width: 1600, height: 1600), for: .cropBox)
                    guard let tiff = image.tiffRepresentation,
                          let jpg = NSBitmapImageRep(data: tiff)?.representation(using: .jpeg, properties: [.compressionFactor: 0.86])
                    else { throw BridgeError(message: "无法生成讲义页图片。") }
                    return jpg
                }
                pages.append(HandoutPage(id: item.id, digest: item.digest, number: number, text: item.text || textOnly, data: bytes))
            }
        }
        guard pages.reduce(0, { $0 + $1.data.count }) <= 32*1024*1024 else {
            throw BridgeError(message: "资料页超过 32 MB，请减少页数。")
        }
        return HandoutRequest(course: course, model: model, instructions: instructions, pages: pages)
    }
}
