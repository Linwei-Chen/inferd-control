"""启动原版 inferd 前端，额外观察本机引擎事件。"""

import asyncio
from collections import deque
from contextlib import suppress
from datetime import datetime
import importlib.util
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
import sys
from threading import Event, Thread
import time


class DrainLease:
    def __init__(self, seconds=60):
        self.seconds = seconds
        self.owner = None
        self.until = 0

    @property
    def active(self):
        return time.monotonic() < self.until

    def acquire(self, owner):
        if self.active and self.owner != owner:
            return False
        self.owner, self.until = owner, time.monotonic() + self.seconds
        return True

    def release(self, owner):
        if self.owner == owner:
            self.owner, self.until = None, 0


class MeasurementWriter:
    def __init__(self, capacity=1024):
        self.records = Queue(maxsize=capacity)
        self.closing = Event()
        self.dropped = 0
        self.failed = 0
        self.worker = Thread(target=self.write, name='inferd-usage-log', daemon=True)
        self.worker.start()

    def enqueue(self, filename, row):
        try:
            self.records.put_nowait((filename, row))
        except Full:
            self.dropped += 1

    def write(self):
        while True:
            try:
                filename, row = self.records.get(timeout=0.1)
            except Empty:
                if self.closing.is_set():
                    return
                continue
            try:
                with os.fdopen(os.open(filename, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600), 'a') as out:
                    out.write(json.dumps(row) + '\n')
            except OSError:
                self.failed += 1
            finally:
                self.records.task_done()

    def close(self):
        self.closing.set()
        self.worker.join(timeout=2)


def main():
    source = Path(sys.argv[1]).resolve()
    sys.argv = sys.argv[1:]
    model = Path(sys.argv[sys.argv.index('--model') + 1]).name
    port = int(sys.argv[sys.argv.index('--port') + 1]) if '--port' in sys.argv else 8300
    sys.argv += ['--name', model]
    spec = importlib.util.spec_from_file_location('inferd_upstream', source)
    server = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = server
    spec.loader.exec_module(server)
    supports_images = any('vision_tower.' in key for index in Path(server.args.model).glob('*.index.json')
                          for key in json.loads(index.read_bytes()).get('weight_map', {}))
    vision_cache_initial = None
    vision_activity = None
    upstream_vision_monitor = None
    if (source.parent / 'vision_feature_cache.py').is_file():
        import vision_feature_cache
        configure = getattr(vision_feature_cache.VisionFeatureCache, 'from_env', None)
        if configure is not None:
            vision_cache_initial = configure().stats
        else:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from vision_observer import VisionObserver
            upstream_vision_monitor = VisionObserver(
                max(0, int(os.environ.get('INFERD_VISION_FEATURE_CACHE_MIB', '256'))) << 20,
                os.environ.get('INFERD_VISION_FEATURE_CACHE_POLICY', 'lru'))
            load_vision = server.vision

            def observed_vision():
                return upstream_vision_monitor.attach(load_vision())

            server.vision = observed_vision
        vision_activity = getattr(vision_feature_cache, 'vision_activity', None)

    requests = {}
    history, output = deque(maxlen=20), deque(maxlen=65536)
    prefill_output = deque(maxlen=4096)
    prefill_total_rows, prefill_total_ms = 0, 0.
    decoder_count, decode_total, decode_elapsed, decode_started = 0, 0, 0., 0.
    native_prefill = os.environ.get('INFERD_PANEL_PREFILL') == '1'
    active_http = 0
    drain = DrainLease()
    kv_sample = None
    pump = server.Engine.pump
    submit, release = server.Engine.submit, server.Engine.release
    next_event, read_json = server.next_event, server.read_json
    defaults = json.loads(os.environ.get('INFERD_PANEL_DEFAULTS', '{}'))
    measurements = MeasurementWriter()

    def save_measurement(row):
        now = datetime.now().astimezone()
        directory = Path.home() / 'inference/logs'
        suffix = '' if port == 8300 else f'-{port}'
        filename = directory / f'prefill{suffix}-{now:%Y-%m-%d}.jsonl'
        measurements.enqueue(filename, {'at': now.isoformat(), 'model': model, **row})

    def decode_average(now):
        elapsed = decode_elapsed + (now - decode_started if decoder_count else 0.)
        return decode_total / elapsed if decode_total and elapsed > 0 else None

    def end_request(rid, stamp):
        nonlocal decoder_count, decode_elapsed
        record = requests.pop(rid, None)
        if record is not None and record['first'] is not None:
            decoder_count -= 1
            if not decoder_count:
                decode_elapsed += stamp - decode_started

    async def observed_pump(self, reader):
        nonlocal kv_sample
        queue = asyncio.Queue()
        self.queues[0] = queue

        async def collect():
            nonlocal kv_sample
            while True:
                event = await queue.get()
                sample = event.get('kv_sample')
                if isinstance(sample, dict):
                    kv_sample = sample

        collector = asyncio.create_task(collect())
        try:
            await pump(self, reader)
        finally:
            self.queues.pop(0, None)
            collector.cancel()
            with suppress(asyncio.CancelledError):
                await collector
            kv_sample = None

    async def observed_submit(self, rid, body, op='gen'):
        if op == 'gen':
            requests[rid] = {'id': str(rid), 'start': time.monotonic(), 'first': None,
                             'input': len(body.get('tokens') or []), 'output': 0,
                             'ticks': deque(maxlen=65536), 'last_output': None, 'max_gap': 0.,
                             'pf_ticks': deque(maxlen=4096), 'pf_rows': 0, 'pf_pos': 0,
                             'pf_cached': None, 'pf_seconds': 0., 'pf_mixed': False}
        try:
            return await submit(self, rid, body, op)
        except BaseException:
            requests.pop(rid, None)
            raise

    def observed_release(self, rid):
        end_request(rid, time.monotonic())
        return release(self, rid)

    async def observed_event(queue, rid=None):
        nonlocal prefill_total_rows, prefill_total_ms, decoder_count, decode_total, decode_started
        ev = await next_event(queue, rid)
        record = requests.get(rid)
        # 进度事件用于监控，既有 Chat Completions 与 SSE 继续收到原版事件。
        while 'prefill_rows' in ev:
            if record is not None:
                stamp, rows = time.monotonic(), int(ev['prefill_rows'])
                record['pf_rows'] += rows
                record['pf_pos'], record['pf_cached'] = int(ev['prefill_pos']), int(ev['prefill_cached'])
                record['pf_seconds'] += float(ev['prefill_ms']) / 1000
                record['pf_mixed'] |= bool(ev['prefill_mixed'])
                record['pf_ticks'].append((stamp, rows))
                prefill_output.append((stamp, rows))
                if int(ev.get('prefill_total_rows', 0)) > prefill_total_rows:
                    prefill_total_rows = int(ev['prefill_total_rows'])
                    prefill_total_ms = float(ev['prefill_total_ms'])
            ev = await next_event(queue, rid)
        if record is None:
            return ev
        stamp = time.monotonic()
        if 't' in ev:
            count = len(ev['t']) if isinstance(ev['t'], list) else 1
            if record['first'] is None:
                record['first'] = stamp
                if not decoder_count:
                    decode_started = stamp
                decoder_count += 1
                decode_total += max(0, count - 1)
            else:
                decode_total += count
            if record['last_output'] is not None:
                record['max_gap'] = max(record['max_gap'], stamp - record['last_output'])
            record['last_output'] = stamp
            record['output'] += count
            record['ticks'].append((stamp, count))
            output.append((stamp, count))
        if 'done' in ev:
            end_request(rid, stamp)
            first = record['first']
            prompt, cached = int(ev.get('p') or 0), int(ev.get('cached') or 0)
            ttft = first - record['start'] if first is not None else None
            decode_seconds = record['last_output'] - first if first is not None else 0.
            row = {'id': record['id'], 'input': prompt, 'cached': cached,
                   'output': int(ev.get('c') or 0), 'ttft': ttft,
                   'prefill': max(0, prompt - cached) / ttft if ttft and prompt > cached else None,
                   'prefill_rows': record['pf_rows'], 'prefill_mixed': record['pf_mixed'],
                   'prefill_steps_seconds': record['pf_seconds'],
                   'model_prefill': record['pf_rows'] / record['pf_seconds'] if record['pf_seconds'] else None,
                   'request_decode': (record['output'] - 1) / decode_seconds if decode_seconds > 0 else None,
                   'prefill_average': 1000 * prefill_total_rows / prefill_total_ms if prefill_total_ms else None,
                   'decode_average': decode_average(stamp),
                   'max_decode_gap': record['max_gap'], 'seconds': stamp - record['start'],
                   'status': str(ev['done']).split(':', 1)[0]}
            history.appendleft(row)
            if prompt or record['pf_rows']:
                save_measurement(row)
        return ev

    async def with_defaults(request):
        body = await read_json(request)
        if isinstance(body, dict) and request.url.path in {'/v1/completions', '/v1/chat/completions'}:
            for key in ('temperature', 'top_p', 'top_k'):
                if key in defaults:
                    body.setdefault(key, defaults[key])
            if request.url.path.endswith('/chat/completions') and 'thinking' in defaults:
                kwargs = body.get('chat_template_kwargs')
                if kwargs is not None and not isinstance(kwargs, dict):
                    return body  # 让原版校验返回相同的输入错误
                kwargs = kwargs or {}
                if all(key not in body and key not in kwargs for key in ('enable_thinking', 'reasoning_effort')):
                    body['enable_thinking'] = defaults['thinking'] != 'none'
                    if defaults['thinking'] != 'none':
                        body['reasoning_effort'] = defaults['thinking']
        return body

    def window(samples, now):
        while samples and now - samples[0][0] > 2.0:
            samples.popleft()
        return sum(count for _, count in samples) / 2.0

    @server.app.get('/_inferd_panel/live')
    async def live():
        now = time.monotonic()
        vision_cache = vision_cache_initial
        vision_model = getattr(server, '_vision', None)
        if vision_cache is not None and vision_model is not None:
            vision_cache = vision_model.feature_cache.stats
        activity = vision_activity.snapshot() if vision_activity is not None else None
        if upstream_vision_monitor is not None and supports_images:
            vision_cache, activity = upstream_vision_monitor.snapshot()
        return {'online': server.engine.alive, 'active_http': active_http, 'draining': drain.active,
                'usage_log_dropped': measurements.dropped, 'usage_log_failed': measurements.failed,
                'kv_sample': kv_sample,
                'vision_cache': vision_cache, 'supports_images': supports_images,
                'vision_activity': activity,
                'engine_version': os.environ.get('INFERD_PANEL_ENGINE_VERSION'),
                'engine_kind': os.environ.get('INFERD_PANEL_ENGINE_KIND'),
                'decode': window(output, now), 'history': list(history),
                'decode_average': decode_average(now),
                'native_prefill': native_prefill,
                'prefill_rate': window(prefill_output, now) if native_prefill else None,
                'prefill_average': 1000 * prefill_total_rows / prefill_total_ms if prefill_total_ms else None,
                'prefill_active': any(r['first'] is None and r['pf_rows'] > 0 for r in requests.values()),
                'decode_active': bool(decoder_count),
                'requests': [{'id': r['id'], 'input': r['input'], 'output': r['output'],
                              'seconds': now - r['start'], 'decode': window(r['ticks'], now),
                              'prefill_rate': window(r['pf_ticks'], now) if native_prefill else None,
                              'prefill_pos': r['pf_pos'], 'prefill_cached': r['pf_cached'],
                              'decode_gap': now - r['last_output'] if r['last_output'] is not None else None,
                              'phase': 'decode' if r['first'] is not None else 'prefill'}
                             for r in requests.values()]}

    @server.app.post('/_inferd_panel/drain')
    async def begin_drain(request: server.Request):
        if active_http or requests or not drain.acquire(request.headers.get('X-Inferd-Drain-ID')):
            return server.JSONResponse({'error': '仍有请求，请等待空闲'}, status_code=409)
        return {'ok': True}

    @server.app.post('/_inferd_panel/resume')
    async def resume(request: server.Request):
        drain.release(request.headers.get('X-Inferd-Drain-ID'))
        return {'ok': True}

    class MeasureHTTP:
        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            nonlocal active_http
            track = (scope['type'] == 'http' and scope['method'] in {'POST', 'DELETE', 'PUT', 'PATCH'}
                     and scope['path'].startswith('/v1/'))
            if track and drain.active:
                response = server.JSONResponse({'error': {'message': 'inferd 正在切换，请稍后重试'}},
                                               status_code=503, headers={'Retry-After': '5'})
                return await response(scope, receive, send)
            if track:
                active_http += 1
            try:
                return await self.app(scope, receive, send)
            finally:
                if track:
                    active_http -= 1

    server.Engine.pump = observed_pump
    server.Engine.submit = observed_submit
    server.Engine.release = observed_release
    server.next_event = observed_event
    server.read_json = with_defaults
    try:
        server.uvicorn.run(server.Guard(MeasureHTTP(server.app)), host=server.args.host,
                           port=server.args.port, log_level='warning')
    finally:
        measurements.close()


if __name__ == '__main__':
    main()
