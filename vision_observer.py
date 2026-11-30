"""读取上游缓存的状态，并记录对视觉塔的实际调用。"""

from collections import OrderedDict, deque
from functools import wraps
from itertools import count
from threading import Lock
from time import monotonic


class FIFO(OrderedDict):
    def move_to_end(self, key, last=True):
        # 上游命中时会更新 LRU 顺序。FIFO 保留首次写入的顺序。
        pass


class VisionObserver:
    def __init__(self, capacity, policy):
        self.lock = Lock()
        self.stats = dict(capacity_bytes=capacity, policy=policy, retained_bytes=0,
                          entries=0, images=0, hits=0, encoded=0, evictions=0)
        self.current = None
        self.recent = deque(maxlen=6)
        self.ids = count(1)

    def snapshot(self):
        with self.lock:
            current = None
            if self.current is not None:
                current = dict(self.current)
                current['seconds'] = monotonic() - current['seconds']
            return dict(self.stats), {'current': current, 'recent': list(self.recent)}

    def attach(self, model):
        cache = getattr(model, 'feature_cache', None)
        if cache is None or getattr(cache, '_control_observed', False):
            return model
        if self.stats['policy'] == 'fifo':
            cache.entries = FIFO(cache.entries)
        put, encode, prepare = cache._put, cache.encode, model.prepare

        @wraps(put)
        def observed_put(key, value):
            before = len(cache.entries)
            new = key not in cache.entries
            put(key, value)
            with self.lock:
                self.stats['evictions'] += before + int(new and key in cache.entries) - len(cache.entries)
                self.stats.update(retained_bytes=cache.nbytes, entries=len(cache.entries))

        @wraps(encode)
        def observed_encode(pixels, grid, keys, merge, tower, **kwargs):
            def observed_tower(rows, grids):
                with self.lock:
                    self.current['phase'] = 'encoding'
                result = tower(rows, grids)
                with self.lock:
                    self.current['encoded'] += len(grids)
                return result

            output = encode(pixels, grid, keys, merge, observed_tower, **kwargs)
            with self.lock:
                self.current['phase'] = 'finalizing'
                self.current['hits'] = len(keys) - self.current['encoded']
            return output

        @wraps(prepare)
        def observed_prepare(messages, *args, **kwargs):
            images = sum(part.get('type') in ('image_url', 'image')
                         for entry in messages if isinstance(entry.get('content'), list)
                         for part in entry['content'] if isinstance(part, dict))
            with self.lock:
                self.current = dict(id=next(self.ids), phase='preparing', images=images,
                                    hits=None, encoded=0, seconds=monotonic())
            success = False
            try:
                result = prepare(messages, *args, **kwargs)
                success = True
                return result
            finally:
                with self.lock:
                    row, self.current = self.current, None
                    row['seconds'] = monotonic() - row['seconds']
                    row['phase'] = 'complete' if success else 'failed'
                    self.recent.appendleft(row)
                    if success and row['hits'] is not None:
                        for key in ('images', 'hits', 'encoded'):
                            self.stats[key] += row[key]

        cache._put, cache.encode, model.prepare = observed_put, observed_encode, observed_prepare
        cache._control_observed = True
        return model
