import AppKit
import Combine
import Metal
import SwiftUI

struct Settings: Codable, Sendable {
    var model = "27b"
    var draftMode = "auto"
    var draftPath = ""
    var mtpDrafts: Int?
    var agents = 4
    var context = 32768
    var kv = 4
    var elasticKV: Bool?
    var kvShared: Int?
    var kvMinimum: Int?
    var kvMaximum: Int?
    var kvPrecision = "8-bit"
    var snapshots = 8
    var step = 2048
    var preset: String?
    var prefillStep: Int?
    var prefillPrio: Int?
    var qsaBudget: Int?
    var qa8 = "auto"
    var pf8 = "auto"
    var spillPath = ""
    var spillGiB = 64
    var persist = true
    var temperature = ""
    var topP = ""
    var topK = ""
    var thinking = "auto"
    var imageMaxCount = 16
    var visionCacheMiB = 256
    var visionCachePolicy = "lru"
}

struct InstanceProfile: Decodable, Identifiable {
    let port: Int
    let model: String
    var appliedModel: String? = nil
    var id: Int { port }
    func displayName(online: Bool) -> String {
        ((online ? appliedModel ?? model : model) as NSString).lastPathComponent
    }
}

struct Saved: Decodable {
    let settings: Settings
    let applied: Settings?
    let instances: [InstanceProfile]
    let qsaEngineAvailable: Bool?
    let qsaBudgetLimit: Int?
    let presetAvailable: Bool?
    let elasticKVAvailable: Bool?
}
struct Reply: Decodable { let message: String?; let error: String?; let busy: Bool? }
struct Models: Decodable { let data: [ModelCard] }
struct Health: Decodable { let ok: Bool }
struct ModelCard: Decodable, Equatable {
    let id: String
    let root: String
    let ownedBy: String?
    let maxModelLen: Int?
}
struct Live: Decodable {
    let online: Bool?
    let engineVersion: String?
    let engineKind: String?
    let decode: Double
    let nativePrefill: Bool?
    let prefillRate: Double?
    let prefillAverage: Double?
    let decodeAverage: Double?
    let prefillActive: Bool?
    let decodeActive: Bool?
    let activeHttp: Int
    let draining: Bool
    let kvSample: KVSample?
    let visionCache: VisionCache?
    let visionActivity: VisionActivity?
    let requests: [LiveRequest]
    let history: [Finished]
}
struct VisionCache: Decodable {
    let capacityBytes: Int
    let policy: String
    let retainedBytes: Int
    let entries: Int
    let images: Int
    let hits: Int
    let encoded: Int
    let evictions: Int
}
struct VisionActivity: Decodable {
    let current: VisionBatch?
    let recent: [VisionBatch]
}
struct VisionBatch: Decodable, Identifiable {
    let id: Int
    let phase: String
    let images: Int
    let hits: Int?
    let encoded: Int?
    let seconds: Double

    var title: String {
        switch phase {
        case "preparing": return "正在准备图片"
        case "encoding": return "图片编码中"
        case "finalizing", "complete":
            if images > 0 && hits == images { return "命中图片缓存" }
            return phase == "finalizing" ? "正在整理图片结果" : "图片处理完成"
        case "failed": return "图片处理失败"
        default: return "图片处理"
        }
    }
}
struct LiveRequest: Decodable, Identifiable {
    let id: String
    let input: Int
    let output: Int
    let seconds: Double
    let phase: String
    let decode: Double
    let prefillRate: Double?
    let prefillPos: Int?
    let prefillCached: Int?
    let decodeGap: Double?
}
struct Finished: Decodable, Identifiable {
    let id: String
    let input: Int
    let output: Int
    let cached: Int
    let seconds: Double
    let ttft: Double?
    let prefill: Double?
    let modelPrefill: Double?
    let requestDecode: Double?
    let prefillMixed: Bool?
    let maxDecodeGap: Double?
    let status: String
}
struct Cache: Decodable {
    let running: Int
    let waiting: Int
    let kvBlocks: Int
    let kvRunning: Int
    let kvCachedOnly: Int
    let kvPinned: Int
    let preempted: Int
    let blockTokens: Int
    let snapshots: Int
    let qsaIndexerBudget: Int?
    let elastic: ElasticLease?
}

struct ElasticLease: Decodable {
    let minGib: Double
    let committedGib: Double
    let shared: SharedBudget
}

struct SharedBudget: Decodable {
    struct Participant: Decodable { let committedGib: Double }
    let kvBudgetGib: Double
    let instances: [String: Participant]
}

struct KVSample: Decodable {
    let capturedAtMs: Double
    let stats: Cache

    var capturedAt: Date { Date(timeIntervalSince1970: capturedAtMs / 1000) }
    func isFresh(at now: Date = .now) -> Bool { now.timeIntervalSince(capturedAt) <= 6 }
}

struct CacheReading {
    private(set) var value: Cache?
    private(set) var updatedAt: Date?
    private(set) var delayed = false

    func stale(after seconds: TimeInterval) -> Bool {
        delayed || (updatedAt.map { Date().timeIntervalSince($0) > seconds } ?? false)
    }

    mutating func record(_ next: Cache?, at time: Date = .now) {
        delayed = next == nil
        if let next {
            value = next
            updatedAt = time
        }
    }
}

enum SpeedPhase: String, CaseIterable {
    case prefill = "Prefill"
    case decode = "Decode"
}

enum MenuStyle: String, CaseIterable, Codable {
    case numbers, compact, detailed, singleLine, prefillOnly, decodeOnly, icon

    var title: String {
        switch self {
        case .numbers: "纯数字双行"
        case .compact: "P / D 双行"
        case .detailed: "详细双行"
        case .singleLine: "P / D 单行"
        case .prefillOnly: "仅 Prefill"
        case .decodeOnly: "仅 Decode"
        case .icon: "仅图标"
        }
    }

    var phases: [SpeedPhase] {
        switch self {
        case .prefillOnly: [.prefill]
        case .decodeOnly: [.decode]
        case .icon: []
        default: [.prefill, .decode]
        }
    }
}

struct MenuAppearance: Codable, Equatable {
    private static let storageKey = "inferd.menuAppearance.v1"
    static let inset: CGFloat = 2
    static let spacing: CGFloat = 2
    static let unitsWidth: CGFloat = 22
    var style = MenuStyle.numbers
    var decodeFirst = false
    var showUnits = false
    var showMode = false
    var decimal = false
    var showAverage = true

    static func load(from defaults: UserDefaults = .standard) -> Self {
        guard let data = defaults.data(forKey: storageKey),
              let appearance = try? JSONDecoder().decode(Self.self, from: data) else { return Self() }
        return appearance
    }

    func save(to defaults: UserDefaults = .standard) {
        if let data = try? JSONEncoder().encode(self) { defaults.set(data, forKey: Self.storageKey) }
    }

    mutating func select(_ style: MenuStyle) {
        guard self.style != style else { return }
        self.style = style
        showUnits = style == .detailed
        showMode = style == .detailed
        decimal = style == .detailed
    }

    var phases: [SpeedPhase] { decodeFirst ? Array(style.phases.reversed()) : style.phases }

    var phaseWidth: CGFloat {
        switch style {
        case .numbers: 0
        case .detailed: 37
        default: 9
        }
    }

    var speedWidth: CGFloat { decimal ? 33 : 26 }
    var modeWidth: CGFloat { showMode ? (style == .detailed ? 20 : 9) : 0 }

    var width: CGFloat {
        guard style != .icon else { return 26 }
        let columns = [phaseWidth, speedWidth, showUnits ? Self.unitsWidth : 0, modeWidth].filter { $0 > 0 }
        let row = columns.reduce(0, +) + CGFloat(columns.count - 1) * Self.spacing
        return (style == .singleLine ? row * 2 + Self.spacing : row) + Self.inset * 2
    }

    func visibleMode(_ mode: String) -> String {
        guard style != .detailed else { return mode }
        return mode == "平均" ? "均" : String(mode.prefix(1))
    }

    func speedText(_ value: Double?) -> String {
        guard let value, value.isFinite, value >= 0 else { return "—" }
        return value.formatted(.number.grouping(.never).precision(.fractionLength(decimal ? 1 : 0)))
    }
}

struct SpeedReading {
    let active: Bool
    let live: Double?
    let average: Double?

    func shown(allowAverage: Bool) -> (value: Double?, label: String) {
        if active, let live { return (live, "实时") }
        if allowAverage, let average { return (average, "平均") }
        return (nil, "")
    }
}

enum ControlConfirmation {
    case restart
    case stop
    case remove
}

struct ControlOperation {
    let action: String
    let port: Int
    let startedAt = Date()

    var changesInstances: Bool { action == "add" || action == "remove" }
    var appliesSettings: Bool { action == "apply" || action == "force-apply" || action == "wait-and-apply" }
    var status: String? {
        if appliesSettings { return "加载中" }
        if action == "stop" || action == "force-stop" { return "卸载中" }
        return nil
    }

    var message: String {
        switch action {
        case "force-apply": "正在重启端口 \(port) 并中断该实例的请求"
        case "apply": "正在加载端口 \(port) 的模型"
        case "stop": "正在卸载端口 \(port) 的模型"
        case "force-stop": "正在强制卸载端口 \(port)"
        default: "正在处理端口 \(port)"
        }
    }
}

@MainActor final class Console: ObservableObject {
    static let primaryPort = 8300
    @Published private(set) var selectedPort = primaryPort
    @Published private(set) var instances = [InstanceProfile(port: primaryPort, model: Settings().model)]
    @Published private(set) var onlinePorts: Set<Int> = []
    @Published var settings = Settings()
    @Published var applied: Settings?
    @Published var model: ModelCard?
    @Published var live: Live?
    @Published private(set) var cacheReading = CacheReading()
    @Published private(set) var selecting = true
    @Published private(set) var operation: ControlOperation?
    @Published private(set) var waitingForIdle = false
    @Published var message = ""
    @Published var isError = false
    @Published private(set) var qsaBudgetLimit = 0
    @Published private(set) var presetAvailable = false
    @Published private(set) var elasticKVAvailable = false
    @Published private(set) var wiredLimitMiB = Console.readGPUOverride()
    @Published var tab = "监控"
    @Published var panelVisible = false
    @Published var confirmation: ControlConfirmation?
    @Published var addingInstance = false
    @Published var newPort = ""
    @Published var appearance = MenuAppearance.load() {
        didSet { appearance.save() }
    }
    private var loop: Task<Void, Never>?
    private var cacheLoop: Task<Void, Never>?
    private var idleWait: Task<Void, Error>?
    private var selectionVersion = 0
    private var settingsReadVersion = 0
    private var drafts: [Int: Settings] = [:]
    private let helperScript: URL
    private let preferences: UserDefaults
    private let portPreference = "inferd.selectedPort"
    private let metalDevice = MTLCreateSystemDefaultDevice()
    private let idleRetryInterval: Duration
    var busy: Bool { selecting || operation != nil }
    var canSelectPort: Bool { !selecting && operation?.changesInstances != true }
    var settingsDisabled: Bool { selecting || operation?.port == selectedPort }
    var apiAddress: String { "http://127.0.0.1:\(selectedPort)/v1" }
    var metalBudgetGiB: Double? {
        metalDevice.map { Double($0.recommendedMaxWorkingSetSize) / 1_073_741_824 }
    }
    var supportsGPU240: Bool { ProcessInfo.processInfo.physicalMemory == 256 * 1_073_741_824 }

    nonisolated private static func readGPUOverride() -> Int? {
        var value: Int32 = 0
        var size = MemoryLayout<Int32>.size
        guard sysctlbyname("iogpu.wired_limit_mb", &value, &size, nil, 0) == 0 else { return nil }
        return Int(value)
    }
    var suggestedPort: Int {
        (Self.primaryPort + 1...65535).first { candidate in !instances.contains { $0.port == candidate } } ?? 1024
    }

    private func base(_ port: Int) -> URL { URL(string: "http://127.0.0.1:\(port)")! }
    private let client: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 2
        configuration.timeoutIntervalForResource = 3
        return URLSession(configuration: configuration)
    }()
    private let cacheClient: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 30
        configuration.timeoutIntervalForResource = 32
        return URLSession(configuration: configuration)
    }()

    init(helperScript: URL? = nil, preferences: UserDefaults = .standard, idleRetryInterval: Duration = .seconds(5)) {
        self.helperScript = helperScript ?? FileManager.default.homeDirectoryForCurrentUser
            .appending(path: "Library/Application Support/InferdMenu/bin/manage.py")
        self.preferences = preferences
        self.idleRetryInterval = idleRetryInterval
        loop = Task { [weak self] in
            guard let self else { return }
            do {
                try await loadSettings(Self.primaryPort)
                let last = self.preferences.integer(forKey: portPreference)
                if last != Self.primaryPort && instances.contains(where: { $0.port == last }) {
                    changePort(last)
                    try await loadSettings(last)
                }
            } catch {
                message = error.localizedDescription
                isError = true
            }
            if cacheLoop == nil { restartCachePolling() }
            await refresh(full: true)
            selecting = false
            var count = 0
            while !Task.isCancelled {
                await self.refresh(full: count % (panelVisible ? 3 : 15) == 0)
                count += 1
                try? await Task.sleep(for: .seconds(1))
            }
        }
    }

    private func fetch<T: Decodable>(_ path: String, port: Int, as: T.Type, using session: URLSession? = nil) async -> T? {
        let url = base(port).appending(path: path)
        guard let (data, response) = try? await (session ?? client).data(from: url),
              (response as? HTTPURLResponse)?.statusCode == 200 else { return nil }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try? decoder.decode(T.self, from: data)
    }

    private func restartCachePolling() {
        cacheLoop?.cancel()
        cacheReading = CacheReading()
        let port = selectedPort
        cacheLoop = Task { [weak self] in
            while !Task.isCancelled {
                guard let self else { return }
                var delay: Duration = .seconds(3)
                if live?.kvSample?.isFresh() != true && live?.engineKind != "glm5f" {
                    let cache = await fetch("/v1/cache", port: port, as: Cache.self, using: cacheClient)
                    guard !Task.isCancelled else { return }
                    if live?.kvSample?.isFresh() != true { cacheReading.record(cache) }
                    if cache == nil { delay = .seconds(10) }
                }
                try? await Task.sleep(for: delay)
            }
        }
    }

    private func otherOnlinePorts(_ ports: [Int]) async -> Set<Int> {
        await withTaskGroup(of: Int?.self) { group in
            for port in ports {
                group.addTask { [self] in
                    async let health = fetch("/health", port: port, as: Health.self)
                    async let models = fetch("/v1/models", port: port, as: Models.self)
                    let (result, cards) = await (health, models)
                    return result?.ok == true && cards?.data.first?.ownedBy == "inferd" ? port : nil
                }
            }
            var online: Set<Int> = []
            for await port in group {
                if let port { online.insert(port) }
            }
            return online
        }
    }

    func refresh(full: Bool) async {
        let port = selectedPort
        let version = selectionVersion
        async let current = fetch("/_inferd_panel/live", port: port, as: Live.self)
        if full {
            let limit = Self.readGPUOverride()
            if limit != wiredLimitMiB { wiredLimitMiB = limit }
            async let models = fetch("/v1/models", port: port, as: Models.self)
            async let health = fetch("/health", port: port, as: Health.self)
            async let others = otherOnlinePorts(instances.map(\.port).filter { $0 != port })
            let (modelList, isHealthy, siblingPorts) = await (models, health, others)
            guard version == selectionVersion else { return }
            let nextModel = isHealthy?.ok == true ? modelList?.data.first(where: { $0.ownedBy == "inferd" }) : nil
            if model != nextModel { model = nextModel }
            let nextOnline = nextModel == nil ? siblingPorts : siblingPorts.union([port])
            if onlinePorts != nextOnline { onlinePorts = nextOnline }
        }
        let value = await current
        if version == selectionVersion {
            live = value
            if let sample = value?.kvSample, sample.isFresh(),
               cacheReading.updatedAt.map({ $0 < sample.capturedAt }) ?? true {
                cacheReading.record(sample.stats, at: sample.capturedAt)
            }
        }
    }

    var cacheStatsStale: Bool {
        cacheReading.stale(after: live?.kvSample?.isFresh() == true ? 6 : 12)
    }

    private func helper(_ action: String, port: Int, input: Settings? = nil) async throws -> Data {
        let script = helperScript
        let request = try input.map { try JSONEncoder().encode($0) }
        let metalBudget = metalDevice?.recommendedMaxWorkingSetSize
        return try await withCheckedThrowingContinuation { continuation in
            DispatchQueue.global(qos: .userInitiated).async {
                continuation.resume(with: Result {
                    let process = Process()
                    process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
                    process.arguments = [script.path, action, String(port)]
                    if let metalBudget {
                        process.environment = ProcessInfo.processInfo.environment.merging(
                            ["INFERD_CONTROL_METAL_BYTES": String(metalBudget)], uniquingKeysWith: { _, value in value })
                    }
                    let result = Pipe()
                    process.standardOutput = result
                    process.standardError = result
                    let pipe = Pipe()
                    process.standardInput = pipe
                    try process.run()
                    if let request { try pipe.fileHandleForWriting.write(contentsOf: request) }
                    try pipe.fileHandleForWriting.close()
                    let data = result.fileHandleForReading.readDataToEndOfFile()
                    process.waitUntilExit()
                    return data
                })
            }
        }
    }

    private func loadSettings(_ port: Int, updateForm: Bool = true) async throws {
        let selection = selectionVersion
        if updateForm { settingsReadVersion += 1 }
        let readVersion = settingsReadVersion
        let data = try await helper("state", port: port)
        let saved = try JSONDecoder().decode(Saved.self, from: data)
        guard selection == selectionVersion, port == selectedPort, readVersion == settingsReadVersion else { return }
        instances = saved.instances
        qsaBudgetLimit = saved.qsaBudgetLimit ?? (saved.qsaEngineAvailable == true ? 4096 : 0)
        presetAvailable = saved.presetAvailable ?? false
        elasticKVAvailable = saved.elasticKVAvailable ?? false
        if updateForm {
            var form = drafts[port] ?? saved.settings
            form.kvShared = saved.settings.kvShared
            settings = form
            applied = saved.applied
        }
    }

    private func changePort(_ port: Int) {
        selectionVersion += 1
        selectedPort = port
        preferences.set(port, forKey: portPreference)
        model = nil
        live = nil
        restartCachePolling()
        applied = nil
    }

    func selectPort(_ port: Int) {
        guard canSelectPort, port != selectedPort else { return }
        let previousPort = selectedPort
        drafts[previousPort] = settings
        selecting = true
        isError = false
        message = ""
        changePort(port)
        Task {
            defer { selecting = false }
            do {
                try await loadSettings(port)
                await refresh(full: true)
            } catch {
                changePort(previousPort)
                try? await loadSettings(previousPort)
                await refresh(full: true)
                message = error.localizedDescription
                isError = true
            }
        }
    }

    func command(_ action: String, at portOverride: Int? = nil) {
        guard !busy else { return }
        let port = portOverride ?? selectedPort
        let pending = ControlOperation(action: action, port: port)
        let applying = pending.appliesSettings
        let uploadsSettings = applying || action == "preview" || action == "save"
        let input = uploadsSettings ? settings : nil
        operation = pending
        message = ""
        isError = false
        Task {
            defer { operation = nil }
            do {
                let result = try await commandReply(action, port: port, input: input)
                message = result.error ?? result.message ?? "已完成"
                isError = result.error != nil
                if action == "gpu-240" || action == "gpu-auto" { wiredLimitMiB = Self.readGPUOverride() }
                guard !isError else { return }
                if port == selectedPort && (applying || action == "stop" || action == "force-stop") {
                    restartCachePolling()
                }
                if action == "add" {
                    drafts[selectedPort] = settings
                    changePort(port)
                    try await loadSettings(port)
                    tab = "模型与设置"
                } else if action == "remove" {
                    drafts.removeValue(forKey: port)
                    changePort(Self.primaryPort)
                    try await loadSettings(Self.primaryPort)
                } else if applying || action == "save" {
                    drafts.removeValue(forKey: port)
                    try await loadSettings(selectedPort, updateForm: port == selectedPort)
                }
                await refresh(full: true)
            } catch is CancellationError {
                message = "已取消等待重启"
            } catch {
                message = error.localizedDescription
                isError = true
            }
        }
    }

    private func commandReply(_ action: String, port: Int, input: Settings?) async throws -> Reply {
        let wait = action == "wait-and-apply"
        let deadline = ContinuousClock.now + .seconds(3600)
        while true {
            let data = try await helper(wait ? "apply" : action, port: port, input: input)
            let result = try JSONDecoder().decode(Reply.self, from: data)
            guard wait, result.busy == true, ContinuousClock.now < deadline else { return result }
            waitingForIdle = true
            let sleep = Task { try await Task.sleep(for: idleRetryInterval) }
            idleWait = sleep
            defer {
                idleWait = nil
                waitingForIdle = false
            }
            try await sleep.value
        }
    }

    func cancelIdleWait() { idleWait?.cancel() }

    func pickFolder(into path: Binding<String>) {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.prompt = "使用此目录"
        NSApp.activate(ignoringOtherApps: true)
        if panel.runModal() == .OK, let url = panel.url { path.wrappedValue = url.path }
    }

    func reveal(_ destination: String) {
        let home = FileManager.default.homeDirectoryForCurrentUser
        NSWorkspace.shared.open(home.appending(path: destination))
    }

    func open(_ path: String) { NSWorkspace.shared.open(base(selectedPort).appending(path: path)) }

    func showLogs() {
        let folder = FileManager.default.homeDirectoryForCurrentUser.appending(path: "inference/logs")
        let files = ["inferd-\(selectedPort).log", "serve-\(selectedPort).log"]
            .map { folder.appending(path: $0) }
            .filter { FileManager.default.fileExists(atPath: $0.path) }
        if files.isEmpty { NSWorkspace.shared.open(folder) }
        else { NSWorkspace.shared.activateFileViewerSelecting(files) }
    }
}

struct Panel: View {
    @ObservedObject var console: Console
    @State private var checkpoint: (model: String, budget: Int?, glm: Bool)?
    @AppStorage("inferd.usagePeriod") private var usagePeriod = UsagePeriod.today
    @AppStorage("inferd.usageAllPorts") private var usageAllPorts = false
    @State private var usageStore = TokenUsageStore()
    @State private var usage: UsageSnapshot?
    @State private var usageReadFailed = false
    private static let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "未知"
    let tabs = ["监控", "用量", "模型与设置", "缓存与日志", "菜单栏"]

    private struct UsageQuery: Equatable {
        let period: UsagePeriod
        let ports: Set<Int>
        let visible: Bool
    }

    private func number(_ n: Double?) -> String {
        n.map { $0.formatted(.number.precision(.fractionLength(1))) } ?? "—"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            header
            instancePicker
            Picker("视图", selection: $console.tab) { ForEach(tabs, id: \.self) { Text($0) } }
                .labelsHidden().pickerStyle(.segmented)
                .disabled(console.confirmation != nil)
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    switch console.tab {
                    case "用量": usageView
                    case "模型与设置":
                        settingsView.disabled(console.settingsDisabled)
                        settingsActions
                    case "缓存与日志": cacheView
                    case "菜单栏": menuBarView
                    default: monitor
                    }
                }.frame(maxWidth: .infinity, alignment: .leading)
            }.defaultScrollAnchor(.top).disabled(console.confirmation != nil)
            if let confirmation = console.confirmation {
                confirmationView(confirmation)
            }
            if let operation = console.operation {
                TimelineView(.periodic(from: operation.startedAt, by: 1)) { clock in
                    let seconds = max(0, Int(clock.date.timeIntervalSince(operation.startedAt)))
                    HStack {
                        let activity = console.waitingForIdle ? "等待端口 \(operation.port) 空闲" : operation.message
                        Text("\(activity) · \(seconds) 秒")
                            .font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                            .lineLimit(2)
                        if console.waitingForIdle {
                            Button("取消等待") { console.cancelIdleWait() }.controlSize(.small)
                        }
                    }
                }
            } else if !console.message.isEmpty {
                Text(console.message).font(.caption).textSelection(.enabled)
                    .foregroundStyle(console.isError ? Color.red : Color.secondary)
                    .lineLimit(5)
            }
            Divider()
            HStack {
                Button("复制 API 地址") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(console.apiAddress, forType: .string)
                }
                Button("同步 Zcode") { console.command("sync") }
                    .disabled(console.busy || console.model == nil)
                Spacer()
                Button("退出控制台") { NSApp.terminate(nil) }
                    .buttonStyle(.borderless).help("只退出菜单栏，inferd 服务继续运行")
            }.controlSize(.small).disabled(console.confirmation != nil)
        }
        .padding(16).frame(width: 480, height: 600)
    }

    private var usageView: some View {
        let ports = usageAllPorts ? Set(console.instances.map(\.port)) : [console.selectedPort]
        let query = UsageQuery(period: usagePeriod, ports: ports,
                               visible: console.panelVisible)
        return VStack(alignment: .leading, spacing: 12) {
            Picker("统计范围", selection: $usagePeriod) {
                ForEach(UsagePeriod.allCases, id: \.self) { Text($0.title).tag($0) }
            }.pickerStyle(.segmented).labelsHidden()
            Picker("实例范围", selection: $usageAllPorts) {
                Text("当前实例").tag(false)
                Text("全部实例").tag(true)
            }.pickerStyle(.segmented).labelsHidden()
            if let usage, !usage.models.isEmpty {
                box("Token 用量") {
                    Text(usage.totals.tokens.formatted())
                        .font(.title2.weight(.semibold).monospacedDigit())
                    usageRows(usage.totals)
                }
                ForEach(usage.models) { model in
                    box(model.id.model ?? "未记录模型") {
                        Text("端口 \(String(model.id.port))")
                            .font(.caption).foregroundStyle(.secondary)
                        usageRows(model.totals)
                    }
                }
                Text("统计已完成请求。缓存输入已计入输入总量。更新于 \(usage.updatedAt.formatted(date: .omitted, time: .standard))")
                    .font(.caption).foregroundStyle(.secondary)
            } else if usageReadFailed {
                Text("暂时无法读取用量日志。")
                    .font(.caption).foregroundStyle(.secondary)
            } else if usage != nil {
                Text("这个时间范围内暂无已完成请求。")
                    .font(.caption).foregroundStyle(.secondary)
            } else {
                ProgressView("正在读取用量").controlSize(.small)
            }
        }.task(id: query) {
            guard query.visible else { return }
            usage = nil
            usageReadFailed = false
            while !Task.isCancelled {
                do {
                    let next = try await usageStore.snapshot(period: query.period, ports: query.ports)
                    guard !Task.isCancelled else { return }
                    usage = next
                    usageReadFailed = false
                } catch {
                    guard !Task.isCancelled else { return }
                    usage = nil
                    usageReadFailed = true
                }
                try? await Task.sleep(for: .seconds(15))
            }
        }
    }

    private func usageRows(_ totals: UsageTotals) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            LabeledContent("请求次数", value: totals.requests.formatted())
            LabeledContent("输入总量", value: totals.input.formatted())
            LabeledContent("缓存输入", value: totals.cached.formatted())
            LabeledContent("未命中输入", value: totals.uncached.formatted())
            LabeledContent("输出", value: totals.output.formatted())
        }.font(.caption.monospacedDigit())
    }

    private var instancePicker: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Picker("实例", selection: Binding(get: { console.selectedPort }, set: console.selectPort)) {
                    ForEach(console.instances) { instance in
                        let online = console.onlinePorts.contains(instance.port)
                        let phase = console.operation?.port == instance.port ? console.operation?.status : nil
                        let suffix = phase.map { " · \($0)" } ?? (online ? " · 运行中" : "")
                        Text("\(instance.port) · \(instance.displayName(online: online))\(suffix)")
                            .tag(instance.port)
                    }
                }.disabled(!console.canSelectPort)
                Button {
                    console.newPort = String(console.suggestedPort)
                    console.addingInstance.toggle()
                } label: {
                    Image(systemName: "plus").accessibilityLabel("添加实例")
                }.help("添加一个使用独立端口的模型服务").disabled(console.busy)
            }
            if console.addingInstance {
                HStack(spacing: 8) {
                    Text("本机端口")
                    TextField("8301", text: $console.newPort).textFieldStyle(.roundedBorder)
                        .frame(width: 90)
                    Button("添加") {
                        guard let port = Int(console.newPort) else { return }
                        console.addingInstance = false
                        console.command("add", at: port)
                    }.keyboardShortcut(.defaultAction)
                        .disabled(console.busy || (Int(console.newPort).map { !(1024...65535).contains($0) } ?? true))
                    Button("取消") { console.addingInstance = false }
                }.padding(.horizontal, 5)
            }
        }.controlSize(.small).disabled(console.confirmation != nil)
    }

    private func confirmationView(_ confirmation: ControlConfirmation) -> some View {
        let port = console.selectedPort
        let title: String
        let detail: String
        switch confirmation {
        case .stop:
            title = "停止端口 \(port) 并卸载模型？"
            detail = "卸载会清空该实例的内存缓存。强制卸载还会中断正在运行和排队的请求。"
        case .restart:
            title = "应用设置并重启端口 \(port)？"
            detail = "该实例的内存会话缓存将清空。强制重启还会中断该实例正在运行和排队的请求。"
        case .remove:
            title = "移除端口 \(port) 的设置？"
            detail = "该端口的模型设置会删除。Zcode 供应商和磁盘缓存会保留。"
        }
        return box(title) {
            Text(detail).font(.caption).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            HStack {
                Button("取消") { console.confirmation = nil }.keyboardShortcut(.cancelAction)
                Spacer()
                switch confirmation {
                case .stop:
                    Button("空闲卸载") { confirm("stop") }
                    Button("强制卸载", role: .destructive) { confirm("force-stop") }
                case .restart:
                    Button("空闲时重启") { confirm("wait-and-apply") }
                    Button("强制重启", role: .destructive) { confirm("force-apply") }
                case .remove:
                    Button("移除设置", role: .destructive) { confirm("remove") }
                }
            }
        }
    }

    private func confirm(_ action: String) {
        console.confirmation = nil
        console.command(action)
    }

    var header: some View {
        let phase = console.operation?.port == console.selectedPort ? console.operation?.status : nil
        let model = console.model?.root
            ?? (phase == "加载中" ? (console.settings.model as NSString).lastPathComponent : "当前未加载模型")
        let backend = console.live?.engineVersion.map { "后端 inferd \($0)" }
            ?? (console.model == nil ? "后端离线" : "后端版本未上报")
        let color: Color = phase != nil ? .blue : (console.model == nil ? .secondary : .green)
        return HStack(alignment: .top, spacing: 12) {
            Image(systemName: "gauge.with.dots.needle.50percent")
                .font(.system(size: 23, weight: .medium)).foregroundStyle(.blue)
                .frame(width: 39, height: 39).background(.blue.opacity(0.10), in: RoundedRectangle(cornerRadius: 11))
            VStack(alignment: .leading, spacing: 4) {
                Text("inferd 控制台").font(.headline)
                Text(model).font(.callout).foregroundStyle(.secondary)
                    .lineLimit(2).textSelection(.enabled)
                Text("控制台 \(Self.version) · \(backend)")
                    .font(.caption.monospacedDigit()).foregroundStyle(.secondary)
            }
            Spacer(minLength: 3)
            if console.busy { ProgressView().controlSize(.small) }
            Text(phase ?? (console.model == nil ? "离线" : "运行中"))
                .font(.caption.weight(.semibold))
                .foregroundStyle(color)
        }.accessibilityElement(children: .contain)
    }

    func box<V: View>(_ title: String, @ViewBuilder content: () -> V) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title).font(.subheadline.weight(.semibold))
            content()
        }.padding(11).frame(maxWidth: .infinity, alignment: .leading)
            .background(.primary.opacity(0.045), in: RoundedRectangle(cornerRadius: 10))
    }

    var monitor: some View {
        Group {
            HStack(alignment: .top, spacing: 8) {
                box("合计 Decode") {
                    Text(number(console.live?.decode) + " tok/s").font(.title3.weight(.semibold)).monospacedDigit()
                    Text("平均 \(number(console.live?.decodeAverage)) tok/s").font(.caption2).foregroundStyle(.secondary)
                }
                box("合计 Prefill") {
                    Text(number(console.live?.prefillRate) + " tok/s").font(.title3.weight(.semibold)).monospacedDigit()
                    Text("平均 \(number(console.live?.prefillAverage)) tok/s").font(.caption2).foregroundStyle(.secondary)
                }
            }
            let cache = console.cacheStatsStale ? nil : console.cacheReading.value
            let requestCount = if let cache {
                "\(cache.running) 运行 · \(cache.waiting) 排队"
            } else if let count = console.live?.activeHttp {
                "\(count) 个请求处理中"
            } else {
                "暂无请求统计"
            }
            LabeledContent(requestCount,
                           value: "\(console.model?.maxModelLen?.formatted() ?? "—") token / 路")
                .font(.caption.monospacedDigit())
            if console.model != nil && console.live == nil {
                Text("当前服务由原版终端脚本启动。通过控制台加载后可显示逐路速度。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            visionMonitor
            box("进行中的请求") {
                if let requests = console.live?.requests, !requests.isEmpty {
                    ForEach(requests) { r in
                        if r.phase == "decode" {
                            LabeledContent("#\(r.id) 出字", value: "\(r.output.formatted()) 输出 · \(number(r.decode)) tok/s · 间隔 \(number(r.decodeGap)) 秒")
                                .font(.caption.monospacedDigit())
                        } else if let pos = r.prefillPos, pos > 0 {
                            LabeledContent("#\(r.id) 读入", value: "\(pos.formatted()) / \(r.input.formatted()) · \(number(r.prefillRate)) tok/s")
                                .font(.caption.monospacedDigit())
                        } else {
                            LabeledContent("#\(r.id) 等待读入", value: "\(r.input.formatted()) 输入 · 已等 \(number(r.seconds)) 秒")
                                .font(.caption.monospacedDigit())
                        }
                    }
                } else { Text("暂无可跟踪的请求").font(.caption).foregroundStyle(.secondary) }
            }
            box("最近完成") {
                if let history = console.live?.history, !history.isEmpty {
                    ForEach(history.prefix(6)) { row in
                        VStack(alignment: .leading, spacing: 4) {
                            LabeledContent("#\(row.id)  \(row.status == "error" ? "失败" : "完成")",
                                           value: "首字 \(number(row.ttft)) 秒 · 总计 \(number(row.seconds)) 秒")
                            Text("\(row.cached == 0 ? "冷读入" : "缓存 \(row.cached.formatted())") · 输入 \(row.input.formatted()) · 有效 Prefill \(number(row.prefill)) tok/s")
                                .foregroundStyle(.secondary)
                            if let speed = row.modelPrefill {
                                Text("\(row.prefillMixed == true ? "混跑" : "单独读入") · 模型步 \(number(speed)) tok/s · 最长出字间隔 \(number(row.maxDecodeGap)) 秒")
                                    .foregroundStyle(.secondary)
                            }
                            if let speed = row.requestDecode {
                                Text("本次平均 Decode \(number(speed)) tok/s").foregroundStyle(.secondary)
                            }
                        }.font(.caption.monospacedDigit())
                    }
                    Text("有效 Prefill 计入首字前排队。模型步速度按实际计算批次计时，混跑时含同批 Decode。")
                        .font(.caption2).foregroundStyle(.secondary)
                } else { Text("完成一条请求后显示首字、缓存和读入速度").font(.caption).foregroundStyle(.secondary) }
            }
        }
    }

    var visionMonitor: some View {
        box("图片处理") {
            if let activity = console.live?.visionActivity {
                if let current = activity.current {
                    visionRow(current)
                } else {
                    Text("当前无图片在处理").font(.caption).foregroundStyle(.secondary)
                }
                if !activity.recent.isEmpty {
                    Divider()
                    ForEach(activity.recent) { batch in
                        visionRow(batch)
                    }
                }
            } else if let cache = console.live?.visionCache {
                LabeledContent("累计图片缓存命中", value: "\(cache.hits.formatted()) / \(cache.images.formatted()) 张")
                    .font(.caption.monospacedDigit())
                Text("下次启动 inferd 后显示逐批图片状态").font(.caption).foregroundStyle(.secondary)
            } else {
                Text("视觉服务就绪后显示编码和缓存命中").font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    func visionRow(_ batch: VisionBatch) -> some View {
        let counts: String
        if let hits = batch.hits, let encoded = batch.encoded {
            counts = "命中 \(hits)/\(batch.images) 张 · 编码 \(encoded) 张"
        } else {
            counts = "\(batch.images) 张"
        }
        return LabeledContent(batch.title, value: "\(counts) · \(number(batch.seconds)) 秒")
            .font(.caption.monospacedDigit())
    }

    func integer(_ title: String, _ value: Binding<Int>) -> some View {
        LabeledContent(title) {
            TextField(title, value: value, format: .number.grouping(.never))
                .labelsHidden().frame(width: 110).multilineTextAlignment(.trailing)
        }
    }

    var kvPoolOptions: some View {
        let enabled = Binding(get: { console.settings.elasticKV == true },
                              set: { console.settings.elasticKV = $0 })
        return Group {
            Toggle("加入共享 KV", isOn: enabled)
                .disabled(!console.elasticKVAvailable && !enabled.wrappedValue)
            if enabled.wrappedValue {
                let shared = Binding(get: { console.settings.kvShared ?? console.settings.kv },
                                     set: { console.settings.kvShared = $0 })
                let minimum = Binding(get: { console.settings.kvMinimum ?? min(2, shared.wrappedValue) },
                                      set: { console.settings.kvMinimum = $0 })
                let maximum = Binding(get: { console.settings.kvMaximum ?? 0 },
                                      set: { console.settings.kvMaximum = $0 == 0 ? nil : $0 })
                integer("整机共享总额（GiB）", shared)
                integer("本实例最低保留（GiB）", minimum)
                integer("本实例上限（0 = 共享总额）", maximum)
                Text("共享总额只设一次。最低保留默认 2 GiB，填 0 时引擎只保留一个分配块。")
                    .font(.caption).foregroundStyle(.secondary)
            } else {
                integer("独立 KV 缓存池（GiB）", $console.settings.kv)
            }
            if !console.elasticKVAvailable {
                Text("共享 KV 需要 inferd 0.5.6 配套引擎。")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    func pathField(_ hint: String, _ path: Binding<String>) -> some View {
        HStack {
            TextField(hint, text: path).textFieldStyle(.roundedBorder)
            Button("选择…") { console.pickFolder(into: path) }
        }
    }

    var menuBarView: some View {
        let selection = Binding(get: { console.appearance.style }, set: { console.appearance.select($0) })
        return Group {
            box("菜单栏样式") {
                Picker("模板", selection: selection) {
                    ForEach(MenuStyle.allCases, id: \.self) { Text($0.title).tag($0) }
                }
                HStack {
                    Text("当前预览").foregroundStyle(.secondary)
                    Spacer()
                    StatusReadout(console.appearance, live: console.live)
                        .frame(width: console.appearance.width, height: 24)
                        .background(.primary.opacity(0.08), in: RoundedRectangle(cornerRadius: 5))
                }.font(.caption)
                Text("P 是读入速度，D 是出字速度。各模板宽度固定，调整后立即生效。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if console.appearance.style != .icon {
                box("自定义") {
                    if console.appearance.phases.count == 2 {
                        Picker("排列顺序", selection: $console.appearance.decodeFirst) {
                            Text("P 在前，D 在后").tag(false)
                            Text("D 在前，P 在后").tag(true)
                        }
                    }
                    Toggle("显示 tok/s", isOn: $console.appearance.showUnits)
                    Toggle("标明实时或平均", isOn: $console.appearance.showMode)
                    Toggle("保留一位小数", isOn: $console.appearance.decimal)
                    Toggle("空闲时显示平均速度", isOn: $console.appearance.showAverage)
                }
            }
            Button("恢复默认样式") { console.appearance = MenuAppearance() }
        }
    }

    var kvPrecisionOption: some View {
        Picker("KV 缓存精度", selection: $console.settings.kvPrecision) {
            Text("8-bit（默认）").tag("8-bit")
            Text("BF16（16-bit）").tag("bf16")
        }
    }

    func prefillPrecisionOptions(automatic: String) -> some View {
        Group {
            Picker("INT8 激活预填充（QA8）", selection: $console.settings.qa8) {
                Text(automatic).tag("auto")
                Text("开").tag("on")
                Text("关").tag("off")
            }
            Picker("量化 Prompt GEMM（PF8）", selection: $console.settings.pf8) {
                Text(automatic).tag("auto")
                Text("开").tag("on")
                Text("关").tag("off")
            }
        }
    }

    func presetOptions(flashNext: Bool) -> some View {
        let defaultPreset = flashNext ? "exact" : "legacy"
        let preset = console.settings.preset ?? defaultPreset
        let legacy = preset == "legacy"
        let kv8 = console.settings.kvPrecision == "8-bit"
        let queryPrecision = preset == "exact" || !kv8 ? "关" : "按预设开，适用时使用"
        return box("推理预设与精度") {
            Picker("推理预设", selection: $console.settings.preset) {
                Text("按模型（\(defaultPreset)）").tag(nil as String?)
                ForEach(["exact", "fast", "legacy"], id: \.self) { preset in
                    Text(preset).tag(Optional(preset))
                }
            }
            if console.model != nil, let applied = console.applied?.preset {
                LabeledContent("运行中已应用的预设", value: applied).foregroundStyle(.secondary)
            }
            kvPrecisionOption
            Text("KV 精度单独设置。选 exact 时也可以保留 8-bit KV。")
                .font(.caption).foregroundStyle(.secondary)
            LabeledContent("注意力查询 INT8（ATTN_IQ）", value: queryPrecision)
            LabeledContent("INT8 中间激活（W4A8）", value: legacy ? "按预设开，适用时使用" : "关")
            prefillPrecisionOptions(automatic: legacy && !flashNext ? "自动（引擎判断）" : "自动（关闭）")
            LabeledContent("专家预填充 INT8（MOE_QA8）", value: legacy ? "按预设开，需 QA8 生效" : "关")
            if flashNext {
                LabeledContent("注意力概率（FN_ATTN_P16）", value: legacy ? "BF16" : "高低位分开计算")
                LabeledContent("读入时的专家打分（FN_ROUTER_BF16）", value: legacy ? "适用时 BF16" : "FP32")
            }
            if legacy {
                LabeledContent("神经网络引擎分担 FFN（ANE_UNITS）", value: "按机型和模型")
            }
            Text("QA8 和 PF8 需要 W4A8 及对应内核支持。面板按所选预设显示默认值，保存后在实例重启时应用。")
                .font(.caption).foregroundStyle(.secondary)
        }
    }

    func scheduleOptions(flashNext: Bool) -> some View {
        let flashExact = flashNext && (console.settings.preset ?? "exact") == "exact"
        let steps = Set([1024, 2048, 4096, 8192, console.settings.prefillStep ?? 8192]).sorted()
        let priorities = Set([0, 1, 2, 4, 8, 16, 32, 64, console.settings.prefillPrio ?? 0]).sorted()
        return Group {
            Picker("纯读入步长（token）", selection: $console.settings.prefillStep) {
                Text(flashExact ? "按预设（8,192）" : "跟随基础步长").tag(nil as Int?)
                ForEach(steps, id: \.self) { step in Text(step.formatted()).tag(Optional(step)) }
            }
            Picker("混跑扩块门槛", selection: $console.settings.prefillPrio) {
                Text(flashExact ? "按预设（0）" : "按引擎").tag(nil as Int?)
                ForEach(priorities, id: \.self) { count in
                    Text(count == 0 ? "0 · 不扩块" : "\(count) 路").tag(Optional(count))
                }
            }
            Text("出字路数在门槛内时，读入可以用更大的步长。设为 0 时，混跑沿用基础步长。")
                .font(.caption).foregroundStyle(.secondary)
        }
    }

    var settingsView: some View {
        let model = console.settings.model
        let resolvedBudget = checkpoint?.model == model ? checkpoint?.budget : nil
        let glm = checkpoint?.model == model && checkpoint?.glm == true
        let defaultBudget = model == "flash-next" ? 2048 : resolvedBudget
        let flashNext = defaultBudget != nil || model.localizedCaseInsensitiveContains("flash-next")
        let modelPath = Binding(get: { console.settings.model }, set: { newValue in
            if newValue != console.settings.model {
                console.settings.model = newValue
                console.settings.qsaBudget = nil
                console.settings.preset = nil
                console.settings.prefillStep = nil
                console.settings.prefillPrio = nil
                if Self.checkpointFeatures(newValue).glm {
                    console.settings.agents = 4
                    console.settings.context = 20_480
                    console.settings.draftMode = "auto"
                    console.settings.elasticKV = false
                    console.settings.spillPath = ""
                    console.settings.thinking = "auto"
                }
            }
        })
        return Group {
            box("模型和解码") {
                HStack {
                    Button("Flash-Next oQ4e") { modelPath.wrappedValue = "flash-next" }
                    Button("Qwen 27B 4-bit") { modelPath.wrappedValue = "27b" }
                    Button("Qwen 27B 8-bit") { modelPath.wrappedValue = "27b-8bit" }
                    Button("GLM-5.3-Flash…") { console.pickFolder(into: modelPath) }
                }.controlSize(.small)
                pathField("预设或本机模型目录", modelPath)
                if glm {
                    Text("独立 GLM 引擎 · 文本和工具调用 · 内存前缀缓存")
                        .font(.caption).foregroundStyle(.secondary)
                } else {
                    Picker("投机解码", selection: $console.settings.draftMode) {
                        Text("按模型自动选择").tag("auto"); Text("关闭").tag("off")
                        Text("内置 MTP").tag("mtp"); Text("外置 DFlash").tag("dflash")
                    }
                    if console.settings.draftMode == "dflash" { pathField("草稿权重目录", $console.settings.draftPath) }
                    if console.settings.draftMode == "mtp" || (console.settings.draftMode == "auto" && flashNext) {
                        Picker("MTP 每轮草稿数", selection: $console.settings.mtpDrafts) {
                            Text("引擎默认（3）").tag(nil as Int?)
                            ForEach(1...15, id: \.self) { count in
                                Text("\(count)").tag(Optional(count))
                            }
                        }
                    }
                    if flashNext && console.settings.draftMode == "dflash" {
                        Text("这版 inferd 的 Flash-Next 支持内置 MTP。外置 DFlash 适用于兼容的模型，例如 Qwen 27B。")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            if glm {
                box("上下文与调度") {
                    integer("每路上下文上限", $console.settings.context)
                    integer("同时处理的请求", $console.settings.agents)
                    Text("上游默认 4 路 × 20,480 token。当前版本由 GLM 引擎自行分配缓存与步长。")
                        .font(.caption).foregroundStyle(.secondary)
                }
            } else {
                qwenSettings(defaultBudget: defaultBudget, flashNext: flashNext)
            }
            gpuBudgetView
            box("采样与思考") {
                HStack {
                    TextField("Temperature", text: $console.settings.temperature)
                    TextField("Top P", text: $console.settings.topP)
                    TextField("Top K", text: $console.settings.topK)
                }.textFieldStyle(.roundedBorder)
                if !glm {
                    Picker("默认思考", selection: $console.settings.thinking) {
                        Text("按模型").tag("auto"); Text("关").tag("none"); Text("低").tag("low")
                        Text("中").tag("medium"); Text("极高").tag("xhigh")
                    }
                }
                Text("客户端传入的值优先。留空时，inferd 温度用 0.7，Top P 和 Top K 采用权重提供的默认值，思考按对话模板。")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }.task(id: model) {
            let features = await Task.detached { Self.checkpointFeatures(model) }.value
            if !Task.isCancelled { checkpoint = (model, features.budget, features.glm) }
        }
    }

    @ViewBuilder
    func qwenSettings(defaultBudget: Int?, flashNext: Bool) -> some View {
        if console.presetAvailable {
            presetOptions(flashNext: flashNext)
        }
        box("上下文与调度") {
            integer("每路上下文上限", $console.settings.context)
            if let defaultBudget {
                let selectedBudget = Binding<Int?>(get: {
                    let value = console.settings.qsaBudget
                    return value == defaultBudget ? nil : value
                }, set: { console.settings.qsaBudget = $0 })
                Picker("QSA 注意力预算", selection: selectedBudget) {
                    Text("按模型（\(defaultBudget)）").tag(nil as Int?)
                    ForEach([2048, 4096, 8192].filter {
                        $0 != defaultBudget && ($0 <= console.qsaBudgetLimit || $0 == console.settings.qsaBudget)
                    }, id: \.self) { budget in
                        Text(budget == 2048 ? "2048" : "\(budget)（实验）").tag(Optional(budget))
                            .disabled(budget > console.qsaBudgetLimit)
                    }
                }.disabled(console.qsaBudgetLimit == 0)
                Text(console.qsaBudgetLimit >= 8192
                     ? "每组 4 token。预算越高，长上下文时可读取更多历史。重启所选实例后生效。"
                     : "重新编译 inferd 引擎即可使用全部 QSA 档位。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            integer("同时处理的请求", $console.settings.agents)
            kvPoolOptions
            if !console.presetAvailable {
                kvPrecisionOption
                Text("同样的缓存池，8-bit 能保留更多上下文。应用并重启所选实例后生效。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            integer("基础调度步长（token）", $console.settings.step)
            if console.presetAvailable {
                scheduleOptions(flashNext: flashNext)
            }
            integer("内存快照数", $console.settings.snapshots)
        }
        box("图片与视觉缓存") {
            integer("单次请求图片上限", $console.settings.imageMaxCount)
            Text("历史截图也计入单次请求上限。")
                .font(.caption).foregroundStyle(.secondary)
            integer("视觉缓存上限（MiB）", $console.settings.visionCacheMiB)
            Picker("视觉缓存满时", selection: $console.settings.visionCachePolicy) {
                Text("淘汰最久没用的图（LRU）").tag("lru")
                Text("淘汰最早放入的图（FIFO）").tag("fifo")
            }.disabled(console.settings.visionCacheMiB == 0)
            Text("默认 256 MiB，0 关闭。应用并重启后生效。")
                .font(.caption).foregroundStyle(.secondary)
        }
        box(console.presetAvailable ? "SSD 缓存" : "读入与 SSD 缓存") {
            if !console.presetAvailable {
                prefillPrecisionOptions(automatic: "自动")
            }
            pathField("SSD 缓存目录，留空即关", $console.settings.spillPath)
            if !console.settings.spillPath.isEmpty {
                if console.selectedPort != Console.primaryPort {
                    Text("本实例把缓存保存到该目录下的 inferd-\(console.selectedPort)。")
                        .font(.caption).foregroundStyle(.secondary)
                }
                integer("SSD 上限（GiB）", $console.settings.spillGiB)
                Toggle("保留跨重启恢复", isOn: $console.settings.persist)
            }
            Text("Flash-Next 当前只支持内存缓存。")
                .font(.caption).foregroundStyle(.secondary)
        }
    }

    var gpuBudgetView: some View {
        box("整机 GPU 内存") {
            if let budget = console.metalBudgetGiB {
                LabeledContent("Metal 推荐工作集", value: "\(number(budget)) GiB")
            }
            if let limit = console.wiredLimitMiB {
                LabeledContent("macOS 上限设置", value: limit == 0 ? "系统自动" : "\(number(Double(limit) / 1024)) GiB")
                HStack {
                    Button("恢复自动") { console.command("gpu-auto") }.disabled(limit == 0)
                    if console.supportsGPU240 {
                        Button("设为 240 GiB") { console.command("gpu-240") }.disabled(limit == 245_760)
                    }
                }.disabled(console.busy).controlSize(.small)
            }
            Text("此设置影响整台 Mac，修改须经系统管理员授权。一般保留系统自动，加载模型时仍按内存预算预检。")
                .font(.caption).foregroundStyle(.secondary)
        }
    }

    var settingsActions: some View {
        HStack {
            Button("预览") { console.command("preview") }
            Button("保存设置") { console.command("save") }
            Spacer()
            if console.selectedPort != Console.primaryPort && console.model == nil {
                Button("移除设置", role: .destructive) { console.confirmation = .remove }
            }
            Button("卸载") { console.confirmation = .stop }
            Button(console.model == nil ? "加载并启动" : "应用并重启") {
                if console.model != nil { console.confirmation = .restart } else { console.command("apply") }
            }.buttonStyle(.borderedProminent)
        }.disabled(console.busy)
    }

    nonisolated private static func checkpointFeatures(_ model: String) -> (budget: Int?, glm: Bool) {
        guard model.hasPrefix("/") || model.hasPrefix("~/") else { return (nil, false) }
        let path = URL(fileURLWithPath: (model as NSString).expandingTildeInPath)
            .appending(path: "config.json")
        guard let data = try? Data(contentsOf: path),
              let config = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return (nil, false) }
        if config["model_type"] as? String == "glm5_next" { return (nil, true) }
        let text = config["text_config"] as? [String: Any] ?? config
        guard (text["model_type"] as? String)?.hasPrefix("qwen4_exp") == true,
              text["indexer_compress_ratio"] as? Int == 4,
              text["indexer_head_dim"] as? Int != nil else { return (nil, false) }
        return (text["indexer_budget"] as? Int, false)
    }

    var cacheView: some View {
        Group {
            box("内存 KV 缓存") {
                let reading = console.cacheReading
                if console.live?.engineKind == "glm5f" {
                    Text("GLM 使用独立内存槽，当前引擎未提供分页 KV 用量。").foregroundStyle(.secondary)
                } else if console.model == nil && console.live?.online != true {
                    Text("等待推理服务就绪").foregroundStyle(.secondary)
                } else if let c = reading.value {
                    if let lease = c.elastic {
                        let total = lease.shared.kvBudgetGib
                        let used = lease.shared.instances.values.reduce(0.0) { $0 + $1.committedGib }
                        ProgressView(value: min(used, total), total: max(1, total))
                            .frame(maxWidth: .infinity)
                        LabeledContent("整机共享用量", value: "\(number(used)) / \(number(total)) GiB · \(lease.shared.instances.count) 个实例")
                        LabeledContent("本实例已分配", value: "\(number(lease.committedGib)) GiB · 保留 \(number(lease.minGib)) GiB")
                    } else {
                        ProgressView(value: Double(min(c.kvRunning + c.kvCachedOnly, c.kvBlocks)), total: Double(max(1, c.kvBlocks)))
                            .frame(maxWidth: .infinity)
                        LabeledContent("总容量", value: "\((c.kvBlocks * c.blockTokens).formatted()) token")
                    }
                    LabeledContent("活动 KV", value: "\((c.kvRunning * c.blockTokens).formatted()) token")
                    LabeledContent("可复用前缀", value: "\((c.kvCachedOnly * c.blockTokens).formatted()) token")
                    LabeledContent("快照 · 抢占", value: "\(c.snapshots) · \(c.preempted)")
                    if console.cacheStatsStale, let time = reading.updatedAt {
                        Text("统计刷新暂缓 · 上次更新 \(time.formatted(date: .omitted, time: .standard))")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                } else {
                    if let applied = console.applied {
                        if applied.elasticKV == true, let shared = applied.kvShared {
                            LabeledContent("已配置共享总额", value: "\(shared) GiB")
                        } else if applied.kv > 0 {
                            LabeledContent("已配置 KV 容量", value: "\(applied.kv) GiB")
                        }
                    }
                    Text(reading.delayed ? "暂未取得 KV 缓存统计，稍后自动重试" : "正在读取 KV 缓存统计…")
                        .foregroundStyle(.secondary)
                }
            }
            box("视觉缓存") {
                if let v = console.live?.visionCache {
                    if v.capacityBytes == 0 {
                        Text("已关闭").foregroundStyle(.secondary)
                    } else {
                        ProgressView(value: Double(min(v.retainedBytes, v.capacityBytes)), total: Double(v.capacityBytes))
                            .frame(maxWidth: .infinity)
                            .accessibilityLabel("视觉缓存占用")
                        let used = Double(v.retainedBytes) / 1_048_576
                        LabeledContent("内存 · 图片", value: "\(used.formatted(.number.precision(.fractionLength(1)))) / \(v.capacityBytes / 1_048_576) MiB · \(v.entries) 张")
                        LabeledContent("淘汰策略", value: v.policy == "fifo" ? "先进先出（FIFO）" : "最久未用（LRU）")
                        LabeledContent("复用 · 实际编码", value: "\(v.hits.formatted()) / \(v.images.formatted()) 张 · \(v.encoded.formatted()) 张")
                        LabeledContent("累计淘汰", value: "\(v.evictions.formatted()) 张")
                    }
                } else {
                    Text("等支持视觉缓存的服务启动后显示用量").foregroundStyle(.secondary)
                }
            }
            box("当前服务") {
                LabeledContent("API", value: console.apiAddress).textSelection(.enabled)
                if let version = console.live?.engineVersion {
                    LabeledContent("引擎版本", value: version)
                }
                if console.model != nil, let budget = console.cacheReading.value?.qsaIndexerBudget {
                    LabeledContent("已应用 QSA 注意力预算", value: "\(budget.formatted()) token")
                }
                if let applied = console.applied, console.live?.engineKind == "glm5f" {
                    LabeledContent("应用设置", value: "GLM · \(applied.agents) 路 · \(applied.context.formatted()) token / 路")
                } else if let applied = console.applied, console.model != nil {
                    if applied.elasticKV == true, let shared = applied.kvShared, let minimum = applied.kvMinimum {
                        let reserve = minimum == 0 ? "一个分配块" : "\(minimum) GiB"
                        LabeledContent("共享 KV", value: "整机 \(shared) GiB · 本实例保留\(reserve)")
                        if let maximum = applied.kvMaximum {
                            LabeledContent("本实例 KV 上限", value: "\(maximum) GiB")
                        }
                        LabeledContent("应用设置", value: "\(applied.agents) 路 · 步长 \(applied.step)")
                        Button("共享 KV 实时用量") { console.open("/v1/memory") }
                    } else {
                        LabeledContent("应用设置", value: "\(applied.agents) 路 · \(applied.kv) GiB KV · 步长 \(applied.step)")
                    }
                    if let preset = applied.preset, let step = applied.prefillStep {
                        let prio = applied.prefillPrio.map { String($0) } ?? "按引擎"
                        LabeledContent("应用调度", value: "\(preset) · 纯读入 \(step.formatted()) · 门槛 \(prio)")
                    }
                    LabeledContent("已应用 KV 精度", value: applied.kvPrecision == "bf16" ? "BF16" : "8-bit")
                    LabeledContent("SSD 前缀缓存", value: applied.spillPath.isEmpty ? "关闭" : applied.spillPath)
                }
                HStack {
                    Button("引擎与服务日志") { console.showLogs() }
                    Button("模型文件夹") { console.reveal("models") }
                }
                HStack {
                    Button("原始指标") { console.open("/metrics") }
                    Button("接口文档") { console.open("/docs") }
                }
            }
        }
    }
}

private struct StatusReadout: View, Equatable {
    private struct Line: Equatable {
        let phase: SpeedPhase
        let speed: String
        let mode: String
    }

    let appearance: MenuAppearance
    private let lines: [Line]

    init(_ appearance: MenuAppearance, live: Live?) {
        self.appearance = appearance
        lines = appearance.phases.map { phase in
            let reading: SpeedReading
            switch phase {
            case .prefill:
                reading = SpeedReading(active: live?.prefillActive == true, live: live?.prefillRate,
                                       average: live?.prefillAverage)
            case .decode:
                reading = SpeedReading(active: live?.decodeActive ?? ((live?.decode ?? 0) > 0), live: live?.decode,
                                       average: live?.decodeAverage)
            }
            let (value, mode) = reading.shown(allowAverage: appearance.showAverage)
            return Line(phase: phase, speed: appearance.speedText(value), mode: mode)
        }
    }

    var accessibilityValue: String {
        lines.map { "\($0.phase.rawValue) \($0.mode) \($0.speed)" }.joined(separator: "，")
    }

    private func line(_ reading: Line) -> some View {
        let phase = reading.phase
        return HStack(spacing: MenuAppearance.spacing) {
            if appearance.style != .numbers {
                Text(appearance.style == .detailed ? phase.rawValue : String(phase.rawValue.prefix(1)))
                    .frame(width: appearance.phaseWidth, alignment: .leading)
            }
            Text(reading.speed).monospacedDigit()
                .minimumScaleFactor(0.7)
                .frame(width: appearance.speedWidth, alignment: appearance.style == .numbers ? .center : .trailing)
            if appearance.showUnits {
                Text("tok/s").foregroundStyle(.secondary)
                    .frame(width: MenuAppearance.unitsWidth, alignment: .leading)
            }
            if appearance.showMode {
                Text(appearance.visibleMode(reading.mode)).foregroundStyle(.secondary)
                    .frame(width: appearance.modeWidth, alignment: .trailing)
            }
        }.accessibilityElement(children: .ignore)
            .accessibilityLabel("\(phase.rawValue) \(reading.mode) \(reading.speed)")
    }

    var body: some View {
        Group {
            switch appearance.style {
            case .icon:
                Image(systemName: "gauge.with.dots.needle.50percent")
                    .font(.system(size: 13, weight: .medium)).accessibilityLabel("inferd 控制台")
            case .singleLine:
                HStack(spacing: MenuAppearance.spacing) { ForEach(lines, id: \.phase, content: line) }
            default:
                VStack(spacing: 0) { ForEach(lines, id: \.phase, content: line) }
            }
        }.font(.system(size: 9, weight: .medium)).lineLimit(1).padding(.horizontal, MenuAppearance.inset)
    }
}

@MainActor final class MenuDelegate: NSObject, NSApplicationDelegate, NSPopoverDelegate {
    private let console = Console()
    private var status: NSStatusItem?
    private var readoutUpdates: AnyCancellable?
    private var outsideClickMonitor: Any?
    private let popover = NSPopover()

    func applicationDidFinishLaunching(_ notification: Notification) {
        let item = NSStatusBar.system.statusItem(withLength: console.appearance.width)
        item.autosaveName = "InferdControl"
        status = item
        if let button = item.button {
            button.imagePosition = .imageOnly
            button.setAccessibilityLabel("inferd 控制台")
            button.target = self
            button.action = #selector(togglePanel)
        }
        readoutUpdates = console.$appearance.combineLatest(console.$live)
            .map { StatusReadout($0, live: $1) }
            .removeDuplicates()
            .sink { [weak item] readout in
                guard let item, let button = item.button else { return }
                let style = readout.appearance
                if item.length != style.width { item.length = style.width }
                let size = NSSize(width: style.width, height: NSStatusBar.system.thickness)
                // 使用原生按钮绘制读数，让系统直接处理菜单栏排序手势。
                let renderer = ImageRenderer(content: readout.frame(width: size.width, height: size.height))
                renderer.scale = 2
                if let image = renderer.nsImage {
                    image.size = size
                    image.isTemplate = true
                    button.image = image
                }
                let order = style.phases.map(\.rawValue).joined(separator: style.style == .singleLine ? "，" : " → ")
                button.toolTip = order.isEmpty ? "inferd 控制台" : "inferd · \(order) · tok/s"
                button.setAccessibilityValue(readout.accessibilityValue)
            }
        // 由同一个按钮处理开关。transient 可能先收起，再由按钮事件重新打开。
        popover.behavior = .applicationDefined
        popover.delegate = self
        popover.contentSize = NSSize(width: 480, height: 600)
        popover.contentViewController = NSHostingController(rootView: Panel(console: console))
    }

    @objc private func togglePanel() {
        guard let button = status?.button else { return }
        if popover.isShown { popover.performClose(nil) }
        else {
            NSApp.activate(ignoringOtherApps: true)
            popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
        }
    }

    func popoverDidShow(_ notification: Notification) {
        console.panelVisible = true
        popover.contentViewController?.view.window?.makeKey()
        outsideClickMonitor = NSEvent.addGlobalMonitorForEvents(
            matching: [.leftMouseDown, .rightMouseDown, .otherMouseDown]
        ) { [weak self] _ in
            self?.closePanelWhenLeaving()
        }
    }

    func applicationDidResignActive(_ notification: Notification) {
        closePanelWhenLeaving()
    }

    private func closePanelWhenLeaving() {
        guard popover.isShown, NSApp.modalWindow == nil else { return }
        popover.performClose(nil)
    }

    func popoverWillClose(_ notification: Notification) {
        console.panelVisible = false
        console.confirmation = nil
        console.addingInstance = false
    }

    func popoverDidClose(_ notification: Notification) {
        if let outsideClickMonitor {
            NSEvent.removeMonitor(outsideClickMonitor)
            self.outsideClickMonitor = nil
        }
    }
}

#if !INFERD_CONTROL_TEST
@main struct InferdControl: App {
    @NSApplicationDelegateAdaptor(MenuDelegate.self) private var menu
    var body: some Scene { SwiftUI.Settings { EmptyView() } }
}
#endif
