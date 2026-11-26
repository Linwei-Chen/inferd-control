import AppKit
import Combine
import SwiftUI

struct Settings: Codable, Sendable {
    var model = "27b"
    var draftMode = "auto"
    var draftPath = ""
    var mtpDrafts: Int?
    var agents = 4
    var context = 32768
    var kv = 4
    var snapshots = 8
    var step = 2048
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

struct Saved: Decodable { let settings: Settings; let applied: Settings? }
struct Reply: Decodable { let message: String?; let error: String? }
struct Models: Decodable { let data: [ModelCard] }
struct Health: Decodable { let ok: Bool }
struct ModelCard: Decodable {
    let id: String
    let root: String
    let maxModelLen: Int?
}
struct Live: Decodable {
    let decode: Double
    let nativePrefill: Bool?
    let prefillRate: Double?
    let prefillAverage: Double?
    let decodeAverage: Double?
    let prefillActive: Bool?
    let decodeActive: Bool?
    let activeHttp: Int
    let draining: Bool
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

    var width: CGFloat {
        guard style != .icon else { return 30 }
        let label: CGFloat = style == .numbers ? 0 : style == .detailed ? 40 : 13
        let cell: CGFloat = (decimal ? 49 : 42) + label + (showUnits ? 25 : 0) + (showMode ? 23 : 0)
        return style == .singleLine ? cell * 2 + 4 : cell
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
}

@MainActor final class Console: ObservableObject {
    @Published var settings = Settings()
    @Published var applied: Settings?
    @Published var model: ModelCard?
    @Published var live: Live?
    @Published var cache: Cache?
    @Published var busy = false
    @Published var message = ""
    @Published var isError = false
    @Published var tab = "监控"
    @Published var confirmation: ControlConfirmation?
    @Published var appearance = MenuAppearance.load() {
        didSet { appearance.save() }
    }
    private var loop: Task<Void, Never>?
    private let base = URL(string: "http://127.0.0.1:8300")!
    private let client: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 2
        configuration.timeoutIntervalForResource = 3
        return URLSession(configuration: configuration)
    }()

    init() {
        loop = Task { [weak self] in
            await self?.loadSettings()
            var count = 0
            while !Task.isCancelled {
                guard let self else { break }
                await self.refresh(full: count % 3 == 0)
                count += 1
                try? await Task.sleep(for: .seconds(1))
            }
        }
    }

    private func fetch<T: Decodable>(_ path: String, as: T.Type) async -> T? {
        let url = base.appending(path: path)
        guard let (data, response) = try? await client.data(from: url),
              (response as? HTTPURLResponse)?.statusCode == 200 else { return nil }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try? decoder.decode(T.self, from: data)
    }

    func refresh(full: Bool) async {
        async let current = fetch("/_inferd_panel/live", as: Live.self)
        if full {
            async let models = fetch("/v1/models", as: Models.self)
            async let health = fetch("/health", as: Health.self)
            async let cacheState = fetch("/v1/cache", as: Cache.self)
            model = await health?.ok == true ? (await models)?.data.first : nil
            cache = await cacheState
        }
        live = await current
    }

    private func helper(_ action: String, input: Settings? = nil) async throws -> Data {
        let base = FileManager.default.homeDirectoryForCurrentUser
            .appending(path: "Library/Application Support/InferdMenu/bin")
        let request = try input.map { try JSONEncoder().encode($0) }
        return try await Task.detached {
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
            process.arguments = [base.appending(path: "manage.py").path, action]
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
        }.value
    }

    private func loadSettings() async {
        if let data = try? await helper("state"), let saved = try? JSONDecoder().decode(Saved.self, from: data) {
            settings = saved.settings
            applied = saved.applied
        }
    }

    func command(_ action: String) {
        guard !busy else { return }
        let applying = action == "apply" || action == "force-apply"
        busy = true
        isError = false
        if action == "force-apply" {
            message = "正在中断旧请求并重新加载模型…"
        } else {
            message = applying ? "正在按新设置启动 inferd…" : "正在处理…"
        }
        let input = applying || action == "preview" ? settings : nil
        Task {
            defer { busy = false }
            do {
                let data = try await helper(action, input: input)
                if let result = try? JSONDecoder().decode(Reply.self, from: data) {
                    message = result.error ?? result.message ?? "已完成"
                    isError = result.error != nil
                } else {
                    message = String(data: data, encoding: .utf8) ?? "无法读取操作结果"
                    isError = true
                }
                if applying && !isError { await loadSettings() }
                await refresh(full: true)
            } catch {
                message = error.localizedDescription
                isError = true
            }
        }
    }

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

    func open(_ path: String) { NSWorkspace.shared.open(base.appending(path: path)) }
}

struct Panel: View {
    @ObservedObject var console: Console
    let tabs = ["监控", "模型与设置", "缓存与日志", "菜单栏"]

    private func number(_ n: Double?) -> String {
        n.map { $0.formatted(.number.precision(.fractionLength(1))) } ?? "—"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            header
            Picker("视图", selection: $console.tab) { ForEach(tabs, id: \.self) { Text($0) } }
                .labelsHidden().pickerStyle(.segmented)
                .disabled(console.confirmation != nil)
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    switch console.tab {
                    case "模型与设置": settingsView
                    case "缓存与日志": cacheView
                    case "菜单栏": menuBarView
                    default: monitor
                    }
                }.frame(maxWidth: .infinity, alignment: .leading)
            }.defaultScrollAnchor(.top).disabled(console.confirmation != nil)
            if let confirmation = console.confirmation {
                confirmationView(confirmation)
            }
            if !console.message.isEmpty {
                Text(console.message).font(.caption).textSelection(.enabled)
                    .foregroundStyle(console.isError ? Color.red : Color.secondary)
                    .lineLimit(5)
            }
            Divider()
            HStack {
                Button("复制 API 地址") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString("http://127.0.0.1:8300/v1", forType: .string)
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

    private func confirmationView(_ confirmation: ControlConfirmation) -> some View {
        let stopping = confirmation == .stop
        return box(stopping ? "停止 inferd 并卸载模型？" : "应用设置并重新加载模型？") {
            Text(stopping
                 ? "检查空闲后才会卸载。卸载会清除内存会话缓存。"
                 : "重启会清除内存会话缓存。强制重启还会中断正在运行和排队的请求。")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack {
                Button("取消") { console.confirmation = nil }
                    .keyboardShortcut(.cancelAction)
                Spacer()
                if stopping {
                    Button("停止并卸载", role: .destructive) { confirm("stop") }
                } else {
                    Button("空闲时重启") { confirm("apply") }
                    Button("强制重启", role: .destructive) { confirm("force-apply") }
                }
            }
        }
    }

    private func confirm(_ action: String) {
        console.confirmation = nil
        console.command(action)
    }

    var header: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: "gauge.with.dots.needle.50percent")
                .font(.system(size: 23, weight: .medium)).foregroundStyle(.blue)
                .frame(width: 39, height: 39).background(.blue.opacity(0.10), in: RoundedRectangle(cornerRadius: 11))
            VStack(alignment: .leading, spacing: 4) {
                Text("inferd 控制台").font(.headline)
                Text(console.model?.root ?? "当前未加载模型").font(.callout).foregroundStyle(.secondary)
                    .lineLimit(2).textSelection(.enabled)
            }
            Spacer(minLength: 3)
            if console.busy { ProgressView().controlSize(.small) }
            Text(console.model == nil ? "离线" : "运行中")
                .font(.caption.weight(.semibold))
                .foregroundStyle(console.model == nil ? Color.secondary : Color.green)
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
            LabeledContent("\(console.cache?.running ?? console.live?.activeHttp ?? 0) 运行 · \(console.cache?.waiting ?? 0) 排队",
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
                    StatusReadout(console: console)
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

    var settingsView: some View {
        let flashNext = console.settings.model.localizedCaseInsensitiveContains("flash-next")
        return Group {
            box("模型和解码") {
                HStack {
                    Button("Flash-Next oQ4e") { console.settings.model = "flash-next" }
                    Button("Qwen 27B 4-bit") { console.settings.model = "27b" }
                    Button("Qwen 27B 8-bit") { console.settings.model = "27b-8bit" }
                }.controlSize(.small)
                pathField("预设或本机模型目录", $console.settings.model)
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
            box("上下文与调度") {
                integer("每路上下文上限", $console.settings.context)
                integer("同时处理的请求", $console.settings.agents)
                integer("KV 缓存池（GiB）", $console.settings.kv)
                integer("基础调度步长（token）", $console.settings.step)
                if flashNext {
                    Text("Flash-Next 的读入预算默认是每步合计 8,192 token。基础步长从 4,096 调到 8,192 时，该读入预算相同。")
                        .font(.caption).foregroundStyle(.secondary)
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
            DisclosureGroup("更多设置") {
                VStack(alignment: .leading, spacing: 9) {
                    Picker("INT8 激活预填充（QA8）", selection: $console.settings.qa8) {
                        Text("自动").tag("auto"); Text("开").tag("on"); Text("关").tag("off")
                    }
                    Picker("量化 Prompt GEMM（PF8）", selection: $console.settings.pf8) {
                        Text("自动").tag("auto"); Text("开").tag("on"); Text("关").tag("off")
                    }
                    pathField("SSD 缓存目录，留空即关", $console.settings.spillPath)
                    if !console.settings.spillPath.isEmpty {
                        integer("SSD 上限（GiB）", $console.settings.spillGiB)
                        Toggle("保留跨重启恢复", isOn: $console.settings.persist)
                    }
                    Text("Flash-Next 当前只支持内存缓存。")
                        .font(.caption).foregroundStyle(.secondary)
                    HStack {
                        TextField("Temperature", text: $console.settings.temperature)
                        TextField("Top P", text: $console.settings.topP)
                        TextField("Top K", text: $console.settings.topK)
                    }.textFieldStyle(.roundedBorder)
                    Picker("默认思考", selection: $console.settings.thinking) {
                        Text("按模型").tag("auto"); Text("关").tag("none"); Text("低").tag("low")
                        Text("中").tag("medium"); Text("极高").tag("xhigh")
                    }
                    Text("客户端传入的值优先。留空时，inferd 温度用 0.7，Top P 和 Top K 采用权重提供的默认值，思考按对话模板。")
                        .font(.caption).foregroundStyle(.secondary)
                }.padding(.top, 8)
            }
            HStack {
                Button("预览") { console.command("preview") }
                Spacer()
                Button("卸载") { console.confirmation = .stop }.disabled(console.model == nil)
                Button(console.model == nil ? "加载并启动" : "应用并重启") {
                    if console.model != nil { console.confirmation = .restart } else { console.command("apply") }
                }.buttonStyle(.borderedProminent)
            }.disabled(console.busy)
        }
    }

    var cacheView: some View {
        Group {
            box("内存 KV 缓存") {
                if let c = console.cache {
                    ProgressView(value: Double(min(c.kvRunning + c.kvCachedOnly, c.kvBlocks)), total: Double(max(1, c.kvBlocks)))
                        .frame(maxWidth: .infinity)
                    LabeledContent("总容量", value: "\((c.kvBlocks * c.blockTokens).formatted()) token")
                    LabeledContent("活动 KV", value: "\((c.kvRunning * c.blockTokens).formatted()) token")
                    LabeledContent("可复用前缀", value: "\((c.kvCachedOnly * c.blockTokens).formatted()) token")
                    LabeledContent("快照 · 抢占", value: "\(c.snapshots) · \(c.preempted)")
                } else { Text("服务就绪后显示缓存用量").foregroundStyle(.secondary) }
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
                LabeledContent("API", value: "127.0.0.1:8300/v1").textSelection(.enabled)
                if let applied = console.applied, console.model != nil {
                    LabeledContent("应用设置", value: "\(applied.agents) 路 · \(applied.kv) GiB KV · 步长 \(applied.step)")
                    LabeledContent("SSD 前缀缓存", value: applied.spillPath.isEmpty ? "关闭" : applied.spillPath)
                }
                HStack {
                    Button("引擎与服务日志") { console.reveal("inference/logs") }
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

struct StatusReadout: View {
    @ObservedObject var console: Console

    private func reading(for phase: SpeedPhase) -> SpeedReading {
        let live = console.live
        switch phase {
        case .prefill:
            return SpeedReading(active: live?.prefillActive == true, live: live?.prefillRate,
                                average: live?.prefillAverage)
        case .decode:
            return SpeedReading(active: live?.decodeActive ?? ((live?.decode ?? 0) > 0), live: live?.decode,
                                average: live?.decodeAverage)
        }
    }

    private func line(_ phase: SpeedPhase) -> some View {
        let appearance = console.appearance
        let (value, mode) = reading(for: phase).shown(allowAverage: appearance.showAverage)
        let speed = appearance.speedText(value)
        return HStack(spacing: 3) {
            if appearance.style != .numbers {
                Text(appearance.style == .detailed ? phase.rawValue : String(phase.rawValue.prefix(1)))
                    .frame(width: appearance.style == .detailed ? 37 : 10, alignment: .leading)
            }
            Text(speed).monospacedDigit()
                .frame(maxWidth: .infinity, alignment: appearance.style == .numbers ? .center : .trailing)
            if appearance.showUnits { Text("tok/s").foregroundStyle(.secondary) }
            if appearance.showMode { Text(mode).foregroundStyle(.secondary).frame(width: 20, alignment: .trailing) }
        }.accessibilityElement(children: .ignore)
            .accessibilityLabel("\(phase.rawValue) \(mode) \(speed)")
    }

    var body: some View {
        Group {
            switch console.appearance.style {
            case .icon:
                Image(systemName: "gauge.with.dots.needle.50percent")
                    .font(.system(size: 13, weight: .medium)).accessibilityLabel("inferd 控制台")
            case .singleLine:
                HStack(spacing: 4) { ForEach(console.appearance.phases, id: \.self, content: line) }
            default:
                VStack(spacing: 0) { ForEach(console.appearance.phases, id: \.self, content: line) }
            }
        }.font(.system(size: 9, weight: .medium)).lineLimit(1).padding(.horizontal, 3)
    }
}

final class StatusDisplay: NSHostingView<StatusReadout> {
    override func hitTest(_ point: NSPoint) -> NSView? { nil }
}

@MainActor final class MenuDelegate: NSObject, NSApplicationDelegate, NSPopoverDelegate {
    private let console = Console()
    private var status: NSStatusItem?
    private var appearanceUpdates: AnyCancellable?
    private var outsideClickMonitor: Any?
    private let popover = NSPopover()

    func applicationDidFinishLaunching(_ notification: Notification) {
        let item = NSStatusBar.system.statusItem(withLength: console.appearance.width)
        status = item
        if let button = item.button {
            let view = StatusDisplay(rootView: StatusReadout(console: console))
            view.translatesAutoresizingMaskIntoConstraints = false
            button.addSubview(view)
            NSLayoutConstraint.activate([
                view.leadingAnchor.constraint(equalTo: button.leadingAnchor),
                view.trailingAnchor.constraint(equalTo: button.trailingAnchor),
                view.topAnchor.constraint(equalTo: button.topAnchor),
                view.bottomAnchor.constraint(equalTo: button.bottomAnchor)
            ])
            button.setAccessibilityLabel("inferd 控制台")
            button.target = self
            button.action = #selector(togglePanel)
        }
        appearanceUpdates = console.$appearance.removeDuplicates().sink { [weak item] style in
            item?.length = style.width
            let order = style.phases.map(\.rawValue).joined(separator: style.style == .singleLine ? "，" : " → ")
            item?.button?.toolTip = order.isEmpty ? "inferd 控制台" : "inferd · \(order) · tok/s"
        }
        popover.behavior = .transient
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
        console.confirmation = nil
    }

    func popoverDidClose(_ notification: Notification) {
        if let outsideClickMonitor {
            NSEvent.removeMonitor(outsideClickMonitor)
            self.outsideClickMonitor = nil
        }
    }
}

@main struct InferdControl: App {
    @NSApplicationDelegateAdaptor(MenuDelegate.self) private var menu
    var body: some Scene { SwiftUI.Settings { EmptyView() } }
}
