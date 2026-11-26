"""保存 Qwen 视觉编码器已经计算好的 BF16 特征。"""

from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import accumulate, count
import os
import time

import numpy as np


class VisionActivity:
    """视觉锁内发布快照，监控可在工作线程编码时读取。"""

    def __init__(self):
        self.ids = count(1)
        self.state = (None, ())

    @contextmanager
    def track(self, images):
        started = time.monotonic()
        record = {"id": next(self.ids), "phase": "preparing", "images": images}
        _, recent = self.state
        self.state = ((started, record), recent)

        def update(phase, **fields):
            nonlocal record
            record = {**record, **fields, "phase": phase}
            self.state = ((started, record), recent)

        phase = "failed"
        try:
            yield update
            phase = "complete"
        finally:
            finished = {**record, "phase": phase, "seconds": time.monotonic() - started}
            self.state = (None, (finished, *recent[:2]))

    def snapshot(self):
        active, recent = self.state
        current = None
        if active is not None:
            started, record = active
            current = {**record, "seconds": time.monotonic() - started}
        return {"current": current, "recent": recent}


vision_activity = VisionActivity()


@dataclass(frozen=True)
class CachedImage:
    key: bytes
    pixels: int
    grid: tuple[int, int, int]


class VisionFeatureCache:
    """请求由 inferd 现有视觉锁串行处理。监控读取最新完成请求的快照。"""

    def __init__(self, max_bytes, policy="lru"):
        if policy not in ("lru", "fifo"):
            raise ValueError("视觉缓存淘汰策略须为 lru 或 fifo")
        self.max_bytes = max(0, max_bytes)
        self.policy = policy
        self.retained_bytes = 0
        self.entries = OrderedDict()
        self.source_images = {}
        self.sources_by_feature = {}
        self.evictions = 0
        self.stats = self._stats(0, 0, 0)

    @classmethod
    def from_env(cls):
        try:
            size_mib = int(os.environ.get("INFERD_VISION_FEATURE_CACHE_MIB", "256"))
        except ValueError:
            size_mib = 256
        policy = os.environ.get("INFERD_VISION_FEATURE_CACHE_POLICY", "lru")
        return cls(size_mib << 20, "fifo" if policy == "fifo" else "lru")

    def _stats(self, images, hits, encoded):
        return {
            "capacity_bytes": self.max_bytes,
            "policy": self.policy,
            "retained_bytes": self.retained_bytes,
            "entries": len(self.entries),
            "images": images,
            "hits": hits,
            "encoded": encoded,
            "evictions": self.evictions,
        }

    def _complete(self, output, images, hits, encoded):
        self.stats = self._stats(self.stats["images"] + images, self.stats["hits"] + hits,
                                 self.stats["encoded"] + encoded)
        return output

    def find_source(self, digest):
        return self.source_images.get(digest)

    def remember_source(self, digest, record):
        # 每份缓存特征只保存一个原始字节指纹，跟特征一起淘汰。
        if record.key in self.entries:
            previous = self.sources_by_feature.get(record.key)
            if previous != digest:
                self.source_images.pop(previous, None)
            self.sources_by_feature[record.key] = digest
            self.source_images[digest] = record

    def _remember(self, key, feature):
        if len(feature) > self.max_bytes:
            return
        while self.retained_bytes + len(feature) > self.max_bytes:
            evicted, removed = self.entries.popitem(last=False)
            source = self.sources_by_feature.pop(evicted, None)
            self.source_images.pop(source, None)
            self.retained_bytes -= len(removed)
            self.evictions += 1
        self.entries[key] = feature
        self.retained_bytes += len(feature)

    def encode(self, pixels, grid, keys, merge, run_tower, on_encoding=None, *, prepared=None):
        """只编码缺少特征的图片，按原始提示中的图片顺序返回。"""
        def encode_batch(batch_pixels, batch_grid, hits):
            if on_encoding is not None:
                on_encoding(hits, len(batch_grid))
            return run_tower(batch_pixels, batch_grid)

        if not self.max_bytes:
            return self._complete(encode_batch(pixels, grid, 0).tobytes(), len(keys), 0, len(grid))
        patch_counts = np.prod(grid, axis=1, dtype=np.int64)
        sparse = prepared is not None
        prepared = list(range(len(keys))) if prepared is None else prepared
        available = patch_counts[prepared]
        if (np.any(patch_counts <= 0) or np.any(patch_counts % merge)
                or len(pixels) != available.sum()):
            if sparse:
                raise ValueError("新图的像素数据与网格不匹配")
            return self._complete(encode_batch(pixels, grid, 0).tobytes(), len(keys), 0, len(grid))

        features = {}
        missing = {}
        hits = 0
        for index, key in enumerate(keys):
            if key in self.entries:
                if self.policy == "lru":
                    self.entries.move_to_end(key)
                features[key] = self.entries[key]
                hits += 1
            elif key not in missing:
                missing[key] = index

        if missing:
            indices = list(missing.values())
            if indices == prepared:
                encoded = encode_batch(pixels, grid[indices], hits)
            else:
                offsets = list(accumulate(map(int, available), initial=0))
                chunks = {i: pixels[offsets[j]:offsets[j + 1]] for j, i in enumerate(prepared)}
                selected = np.concatenate([chunks[i] for i in indices])
                encoded = encode_batch(selected, grid[indices], hits)
            feature_counts = [int(patch_counts[i]) // merge for i in indices]
            if encoded.ndim != 2 or len(encoded) != sum(feature_counts):
                raise ValueError("视觉编码输出的行数与图片网格不匹配")
            offset = 0
            for key, count in zip(missing, feature_counts):
                feature = encoded[offset:offset + count].tobytes()
                features[key] = feature
                self._remember(key, feature)
                offset += count

        return self._complete(b"".join(features[key] for key in keys), len(keys), hits, len(missing))
