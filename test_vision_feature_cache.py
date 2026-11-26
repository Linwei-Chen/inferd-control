import unittest
from unittest.mock import patch
import os
import random
from threading import Event, Thread

import numpy as np

from vision_feature_cache import CachedImage, VisionActivity, VisionFeatureCache


class VisionFeatureCacheTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.images = {
            b"a": (np.full((4, 2), 11), [1, 2, 2]),
            b"b": (np.full((8, 2), 22), [1, 2, 4]),
            b"c": (np.full((16, 2), 33), [1, 4, 4]),
        }

    def tower(self, pixels, grid):
        self.calls.append((pixels[:, 0].tolist(), grid.tolist()))
        return pixels[::4].astype("<u2")

    def encode(self, cache, *keys):
        images = [self.images[key] for key in keys]
        return cache.encode(
            np.concatenate([pixels for pixels, _ in images]),
            np.array([grid for _, grid in images]),
            keys,
            4,
            self.tower,
        )

    def test_cold_warm_and_mixed_keep_exact_prompt_order(self):
        cache = VisionFeatureCache(64)
        off = VisionFeatureCache(0)
        baseline = self.encode(off, b"b", b"a")
        self.assertEqual(self.encode(cache, b"b", b"a"), baseline)
        self.calls.clear()
        self.assertEqual(self.encode(cache, b"b", b"a"), baseline)
        self.assertEqual(self.calls, [])

        baseline = self.encode(off, b"a", b"c", b"b", b"c")
        self.calls.clear()
        self.assertEqual(self.encode(cache, b"a", b"c", b"b", b"c"), baseline)
        self.assertEqual(self.calls, [([33] * 16, [[1, 4, 4]])])

    def test_lru_and_oversize_entries(self):
        cache = VisionFeatureCache(12)
        self.encode(cache, b"a", b"b")
        self.encode(cache, b"a")
        self.calls.clear()
        first = self.encode(cache, b"a", b"c")
        self.assertEqual(cache.retained_bytes, 12)
        self.assertEqual(list(cache.entries), [b"b", b"a"])
        self.assertEqual(self.encode(cache, b"a", b"c"), first)
        self.assertEqual(len(self.calls), 2)

        self.images[b"d"] = (np.full((4, 2), 44), [1, 2, 2])
        self.encode(cache, b"d")
        self.assertEqual(cache.retained_bytes, 8)
        self.assertEqual(list(cache.entries), [b"a", b"d"])

    def test_disabled_runs_identical_batches_each_time(self):
        cache = VisionFeatureCache(0)
        first = self.encode(cache, b"a", b"a")
        self.assertEqual(self.encode(cache, b"a", b"a"), first)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[0], self.calls[1])
        self.assertEqual(cache.retained_bytes, 0)

    def test_eviction_policy_reuse_changes_only_lru_order(self):
        for policy, remaining in (("lru", b"a"), ("fifo", b"b")):
            with self.subTest(policy=policy):
                cache = VisionFeatureCache(12, policy)
                self.images[b"d"] = (np.full((4, 2), 44), [1, 2, 2])
                self.encode(cache, b"a", b"b")
                self.encode(cache, b"a")
                self.encode(cache, b"d")
                self.assertEqual(list(cache.entries), [remaining, b"d"])
                self.assertEqual(cache.stats["evictions"], 1)
                self.assertEqual(cache.stats["retained_bytes"], 8 if policy == "lru" else 12)
                self.assertEqual((cache.stats["images"], cache.stats["hits"], cache.stats["encoded"]), (4, 1, 3))

    def test_failed_encode_keeps_existing_features(self):
        cache = VisionFeatureCache(64)
        existing = self.encode(cache, b"a")
        before = cache.stats

        def bad_tower(pixels, grid):
            return np.zeros((99, 2), dtype="<u2")

        self.calls.clear()
        with patch.object(self, "tower", bad_tower), self.assertRaises(ValueError):
            self.encode(cache, b"b", b"c")
        self.assertEqual(cache.stats, before)
        self.assertEqual(self.encode(cache, b"a"), existing)
        self.assertEqual(self.calls, [])
        self.assertEqual(list(cache.entries), [b"a"])

    def test_env_and_disable(self):
        for cap, policy, expected in (
            ("0", "fifo", (0, "fifo")),
            ("512", "fifo", (512, "fifo")),
            ("bad", "bad", (256, "lru")),
            ("-1", "lru", (0, "lru")),
        ):
            with self.subTest(cap=cap, policy=policy), patch.dict(os.environ, {
                "INFERD_VISION_FEATURE_CACHE_MIB": cap,
                "INFERD_VISION_FEATURE_CACHE_POLICY": policy,
            }):
                cache = VisionFeatureCache.from_env()
                self.assertEqual((cache.max_bytes >> 20, cache.policy), expected)

    def test_randomized_order_duplicates_and_capacity(self):
        rand = random.Random(42)
        reference = VisionFeatureCache(0)
        for policy in ("lru", "fifo"):
            for limit in (1, 4, 12, 20, 64):
                cache = VisionFeatureCache(limit, policy)
                self.calls.clear()
                for _ in range(120):
                    keys = rand.choices(list(self.images), k=rand.randint(1, 10))
                    self.assertEqual(self.encode(cache, *keys), self.encode(reference, *keys))
                    self.assertEqual(cache.retained_bytes, sum(map(len, cache.entries.values())))
                    self.assertLessEqual(cache.retained_bytes, limit)
                    self.assertEqual(cache.stats["entries"], len(cache.entries))

    def test_monitor_sees_active_encoding_with_real_hit_count(self):
        cache, activity = VisionFeatureCache(64), VisionActivity()
        self.encode(cache, b"a")
        a, b = self.images[b"a"], self.images[b"b"]
        pixels = np.concatenate([a[0], b[0]])
        grid = np.array([a[1], b[1]])
        entered, resume = Event(), Event()

        def paused_tower(pixels, grid):
            entered.set()
            resume.wait(timeout=3)
            return self.tower(pixels, grid)

        def encode():
            with activity.track(2) as report:
                cache.encode(pixels, grid, [b"a", b"b"], 4, paused_tower,
                             on_encoding=lambda hits, n: report("encoding", hits=hits, encoded=n))

        worker = Thread(target=encode)
        worker.start()
        try:
            self.assertTrue(entered.wait(timeout=3))
            current = activity.snapshot()["current"]
            self.assertEqual((current["phase"], current["images"], current["hits"], current["encoded"]),
                             ("encoding", 2, 1, 1))
        finally:
            resume.set()
            worker.join(timeout=3)
        self.assertIsNone(activity.snapshot()["current"])
        self.assertEqual(activity.snapshot()["recent"][0]["phase"], "complete")

    def test_cache_hit_skips_encoding_event_and_failure_clears_activity(self):
        cache, activity = VisionFeatureCache(16), VisionActivity()
        self.encode(cache, b"a")
        pixels, grid = self.images[b"a"]
        with activity.track(1) as report:
            self.assertEqual(activity.snapshot()["current"]["phase"], "preparing")
            cache.encode(pixels, np.array([grid]), [b"a"], 4, self.tower,
                         on_encoding=lambda *_: self.fail("全命中时不应显示正在编码"))
            report("finalizing", hits=1, encoded=0)
        self.assertEqual(activity.snapshot()["recent"][0]["hits"], 1)
        with self.assertRaises(ValueError), activity.track(1):
            raise ValueError("坏图")
        self.assertIsNone(activity.snapshot()["current"])
        self.assertEqual(activity.snapshot()["recent"][0]["phase"], "failed")
        for _ in range(4):
            with activity.track(1):
                pass
        self.assertEqual([row["id"] for row in activity.snapshot()["recent"]], [6, 5, 4])

    def test_source_index_follows_feature_eviction_and_rebinding(self):
        cache = VisionFeatureCache(4)
        record = CachedImage(b"a", 16, (1, 2, 2))
        cache.remember_source(b"a-original", record)
        self.assertIsNone(cache.find_source(b"a-original"))
        self.encode(cache, b"a")
        cache.remember_source(b"a-original", record)
        self.assertEqual(cache.find_source(b"a-original"), record)
        cache.remember_source(b"a-repacked", record)
        self.assertIsNone(cache.find_source(b"a-original"))
        self.assertEqual(cache.find_source(b"a-repacked"), record)
        self.images[b"d"] = (np.full((4, 2), 44), [1, 2, 2])
        self.encode(cache, b"d")
        self.assertIsNone(cache.find_source(b"a-repacked"))
        self.assertFalse(cache.sources_by_feature)

    def test_only_prepared_images_have_pixel_rows(self):
        cache = VisionFeatureCache(64)
        self.encode(cache, b"a", b"b")
        original = self.encode(VisionFeatureCache(0), b"b", b"c", b"a", b"c")
        self.calls.clear()
        pixels = np.concatenate([self.images[b"c"][0]] * 2)
        grid = np.array([self.images[key][1] for key in (b"b", b"c", b"a", b"c")])
        result = cache.encode(pixels, grid, [b"b", b"c", b"a", b"c"], 4, self.tower, prepared=[1, 3])
        self.assertEqual(result, original)
        self.assertEqual(self.calls, [([33]*16, [[1, 4, 4]])])
        self.calls.clear()
        repeated = cache.encode(np.array([]), grid, [b"b", b"c", b"a", b"c"], 4, self.tower, prepared=[])
        self.assertEqual(repeated, original)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
