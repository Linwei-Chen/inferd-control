import Foundation

enum UsagePeriod: String, CaseIterable, Sendable {
    case today, week, month, all

    var title: String {
        switch self {
        case .today: "今天"
        case .week: "近 7 天"
        case .month: "近 30 天"
        case .all: "全部历史"
        }
    }

    var days: Int? {
        switch self {
        case .today: 1
        case .week: 7
        case .month: 30
        case .all: nil
        }
    }
}

struct UsageTotals: Equatable, Sendable {
    var requests = 0
    var input = 0
    var cached = 0
    var output = 0

    var uncached: Int { input - cached }
    var tokens: Int { input + output }

    mutating func add(_ other: UsageTotals) {
        requests += other.requests
        input += other.input
        cached += other.cached
        output += other.output
    }
}

struct ModelUsage: Identifiable, Sendable {
    struct Key: Hashable, Sendable {
        let port: Int
        let model: String?
    }

    let id: Key
    let totals: UsageTotals
}

struct UsageSnapshot: Sendable {
    let totals: UsageTotals
    let models: [ModelUsage]
    let updatedAt: Date
}

actor TokenUsageStore {
    private struct Record: Decodable {
        let model: String?
        let status: String
        let input: Int
        let cached: Int
        let output: Int

        var completed: Bool {
            (status == "stop" || status == "length") && input >= 0 && output >= 0 && cached >= 0 && cached <= input
        }
    }

    private struct LogFile {
        let url: URL
        let port: Int
        let day: Date

        init?(_ url: URL, calendar: Calendar) {
            guard url.pathExtension == "jsonl" else { return nil }
            let fields = url.deletingPathExtension().lastPathComponent.split(separator: "-")
            guard fields.first == "prefill", fields.count == 4 || fields.count == 5,
                  let port = fields.count == 4 ? 8300 : Int(fields[1]), (1024...65535).contains(port),
                  let year = Int(fields[fields.count - 3]), let month = Int(fields[fields.count - 2]),
                  let day = Int(fields[fields.count - 1]),
                  let date = calendar.date(from: DateComponents(year: year, month: month, day: day)) else { return nil }
            self.url = url
            self.port = port
            self.day = date
        }
    }

    private struct FileUsage {
        let inode: UInt64?
        var modified: Date?
        var offset: UInt64 = 0
        var tail = Data()
        var totals: [ModelUsage.Key: UsageTotals] = [:]
    }

    private let directory: URL
    private let decoder = JSONDecoder()
    private var files: [URL: FileUsage] = [:]

    init(directory: URL = FileManager.default.homeDirectoryForCurrentUser.appending(path: "inference/logs")) {
        self.directory = directory
    }

    func snapshot(period: UsagePeriod, ports: Set<Int>, now: Date = .now) throws -> UsageSnapshot {
        let manager = FileManager.default
        let calendar = Calendar(identifier: .gregorian)
        let today = calendar.startOfDay(for: now)
        let cutoff = period.days.flatMap { calendar.date(byAdding: .day, value: 1 - $0, to: today) }
        let urls: [URL]
        do {
            urls = try manager.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil)
        } catch CocoaError.fileReadNoSuchFile {
            urls = []
        }
        let known = Set(urls)
        files = files.filter { known.contains($0.key) }
        var models: [ModelUsage.Key: UsageTotals] = [:]
        for url in urls {
            try Task.checkCancellation()
            guard let log = LogFile(url, calendar: calendar), ports.contains(log.port),
                  log.day <= today, cutoff.map({ log.day >= $0 }) ?? true else { continue }
            for (key, totals) in try read(log) {
                models[key, default: UsageTotals()].add(totals)
            }
        }
        var totals = UsageTotals()
        for usage in models.values { totals.add(usage) }
        let rows = models.map { ModelUsage(id: $0.key, totals: $0.value) }.sorted {
            if $0.totals.tokens != $1.totals.tokens { return $0.totals.tokens > $1.totals.tokens }
            if $0.id.port != $1.id.port { return $0.id.port < $1.id.port }
            return ($0.id.model ?? "") < ($1.id.model ?? "")
        }
        return UsageSnapshot(totals: totals, models: rows, updatedAt: now)
    }

    private func read(_ log: LogFile) throws -> [ModelUsage.Key: UsageTotals] {
        let attributes = try FileManager.default.attributesOfItem(atPath: log.url.path)
        guard let size = (attributes[.size] as? NSNumber)?.uint64Value, attributes[.type] as? FileAttributeType == .typeRegular else {
            return [:]
        }
        let inode = (attributes[.systemFileNumber] as? NSNumber)?.uint64Value
        let modified = attributes[.modificationDate] as? Date
        var usage = FileUsage(inode: inode, modified: modified)
        if let previous = files[log.url], previous.inode == inode {
            if size == previous.offset && previous.modified == modified { return previous.totals }
            if size > previous.offset { usage = previous; usage.modified = modified }
        }
        let file = try FileHandle(forReadingFrom: log.url)
        defer { try? file.close() }
        try file.seek(toOffset: usage.offset)
        while usage.offset < size {
            try Task.checkCancellation()
            guard let chunk = try file.read(upToCount: Int(min(65_536, size - usage.offset))), !chunk.isEmpty else { break }
            usage.offset += UInt64(chunk.count)
            usage.tail.append(chunk)
            var start = usage.tail.startIndex
            while let end = usage.tail[start...].firstIndex(of: 10) {
                if let row = try? decoder.decode(Record.self, from: usage.tail[start..<end]), row.completed {
                    let key = ModelUsage.Key(port: log.port, model: row.model)
                    usage.totals[key, default: UsageTotals()].add(
                        UsageTotals(requests: 1, input: row.input, cached: row.cached, output: row.output)
                    )
                }
                start = usage.tail.index(after: end)
            }
            // 未写完的一行，留到下一次刷新拼接。
            usage.tail = Data(usage.tail[start...])
        }
        files[log.url] = usage
        return usage.totals
    }
}
