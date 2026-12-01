// swiftc -D INFERD_CONTROL_TEST -parse-as-library InferdMenu.swift TokenUsage.swift tools/test_loading.swift -o /tmp/inferd-test-loading
import Foundation

private struct TestProfile: Encodable {
    let settings: Settings
    let applied: Settings?
}

private enum Timeout: Error {
    case waitingForConsole
}

@main @MainActor struct LoadingTest {
    private static func waitFor(_ condition: () -> Bool) async throws {
        let clock = ContinuousClock()
        let deadline = clock.now + .seconds(10)
        while !condition() {
            guard clock.now < deadline else { throw Timeout.waitingForConsole }
            try await Task.sleep(for: .milliseconds(15))
        }
    }

    static func main() async throws {
        let name = "inferd-loading-test-\(UUID())"
        let root = FileManager.default.temporaryDirectory.appending(path: name)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
        let preferences = UserDefaults(suiteName: name)!
        defer {
            preferences.removePersistentDomain(forName: name)
            try? FileManager.default.removeItem(at: root)
        }
        let primary = Console.primaryPort
        let secondary = primary + 1
        for (port, model) in [(primary, "flash-next"), (secondary, "27b")] {
            var settings = Settings()
            settings.model = model
            let profile = TestProfile(settings: settings, applied: nil)
            try JSONEncoder().encode(profile).write(to: root.appending(path: "\(port).json"))
        }
        let helper = root.appending(path: "manage.py")
        try #"""
        import json
        from pathlib import Path
        import sys
        import time

        root = Path(__file__).parent
        action, port = sys.argv[1:]
        profile = root / f'{port}.json'
        if action == 'state':
            data = json.loads(profile.read_text())
            data['instances'] = [{'port': int(p.stem), 'model': json.loads(p.read_text())['settings']['model']}
                                 for p in sorted(root.glob('83??.json'))]
            print(json.dumps(data))
        else:
            with (root / 'commands').open('a') as log:
                log.write(f'{action} {port}\n')
            values = json.load(sys.stdin)
            if (root / 'busy').exists():
                print(json.dumps({'error': '模拟活动请求', 'busy': True}))
                sys.exit(1)
            for _ in range(250):
                if (root / 'proceed').exists():
                    break
                time.sleep(0.04)
            else:
                print(json.dumps({'error': 'test release signal timed out'}))
                sys.exit(1)
            if (root / 'fail').exists():
                print(json.dumps({'error': '模拟加载失败'}))
                sys.exit(1)
            temp = profile.with_suffix('.tmp')
            temp.write_text(json.dumps({'settings': values, 'applied': values}))
            temp.replace(profile)
            print(json.dumps({'message': f'已启动 {port}'}))
        """#.write(to: helper, atomically: true, encoding: .utf8)

        let console = Console(helperScript: helper, preferences: preferences, idleRetryInterval: .seconds(1))
        try await waitFor { !console.selecting }
        precondition(console.settings.model == "flash-next")
        console.settings.temperature = "0.6"
        console.command("apply")
        precondition(console.operation?.status == "加载中" && console.operation?.port == primary)
        precondition(console.canSelectPort && console.settingsDisabled)

        console.tab = "缓存与日志"
        console.selectPort(secondary)
        try await waitFor { !console.selecting }
        precondition(console.selectedPort == secondary && !console.settingsDisabled && console.busy)
        precondition(console.operation?.port == primary && console.tab == "缓存与日志")
        console.settings.temperature = "0.85"
        console.command("save")
        let proceed = root.appending(path: "proceed")
        try Data().write(to: proceed)
        try await waitFor { !console.busy }
        precondition(!console.isError && console.selectedPort == secondary && console.settings.temperature == "0.85")
        console.selectPort(primary)
        try await waitFor { !console.selecting }
        precondition(console.applied?.temperature == "0.6")

        try FileManager.default.removeItem(at: proceed)
        try Data().write(to: root.appending(path: "fail"))
        console.settings.temperature = "0.4"
        console.command("apply")
        console.selectPort(secondary)
        try await waitFor { !console.selecting }
        try Data().write(to: proceed)
        try await waitFor { !console.busy }
        precondition(console.isError && console.message == "模拟加载失败")
        precondition(console.selectedPort == secondary && console.settings.temperature == "0.85")
        console.selectPort(primary)
        try await waitFor { !console.selecting }
        precondition(console.settings.temperature == "0.4" && console.applied?.temperature == "0.6")
        let commands = try String(contentsOf: root.appending(path: "commands"), encoding: .utf8)
        precondition(commands == "apply \(primary)\napply \(primary)\n")

        try FileManager.default.removeItem(at: root.appending(path: "fail"))
        let busy = root.appending(path: "busy")
        try Data().write(to: busy)
        console.settings.temperature = "0.9"
        console.command("wait-and-apply")
        try await waitFor { console.waitingForIdle }
        console.cancelIdleWait()
        try await waitFor { !console.busy }
        precondition(!console.isError && console.message == "已取消等待重启")
        precondition(console.applied?.temperature == "0.6")

        console.command("wait-and-apply")
        try await waitFor { console.waitingForIdle }
        try FileManager.default.removeItem(at: busy)
        try await waitFor { !console.busy }
        precondition(!console.isError && console.applied?.temperature == "0.9")
        let retried = try String(contentsOf: root.appending(path: "commands"), encoding: .utf8)
        precondition(retried == String(repeating: "apply \(primary)\n", count: 5))

        let cache = Cache(running: 0, waiting: 0, kvBlocks: 10, kvRunning: 0, kvCachedOnly: 0,
                          kvPinned: 0, preempted: 0, blockTokens: 64, snapshots: 0,
                          qsaIndexerBudget: nil, elastic: nil)
        let sample = KVSample(capturedAtMs: 100_000, stats: cache)
        precondition(sample.isFresh(at: Date(timeIntervalSince1970: 105)))
        precondition(!sample.isFresh(at: Date(timeIntervalSince1970: 107)))
        print("后台加载回归通过：切实例、保留草稿、失败恢复、取消等待、空闲重启、KV 快照过期")
    }
}
