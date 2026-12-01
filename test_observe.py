"""排空租约和统计日志的故障回归。"""

import json
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

import observe


class ObserverTests(unittest.TestCase):
    def test_drain_owner_and_expiration(self):
        clock = [100.0]
        with patch.object(observe.time, 'monotonic', side_effect=lambda: clock[0]):
            lease = observe.DrainLease(seconds=60)
            self.assertFalse(lease.active)
            self.assertTrue(lease.acquire('first'))
            self.assertFalse(lease.acquire('another'))
            lease.release('another')
            self.assertTrue(lease.active)
            clock[0] += 61
            self.assertFalse(lease.active)
            self.assertTrue(lease.acquire('another'))
            lease.release('first')
            self.assertTrue(lease.active)
            lease.release('another')
            self.assertFalse(lease.active)

    def test_slow_log_does_not_block_submit_and_queue_is_bounded(self):
        writing = Event()
        finish = Event()
        real_open = observe.os.open
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'usage.jsonl'

            def blocked_open(filename, *args):
                if filename == path:
                    writing.set()
                    finish.wait(timeout=5)
                return real_open(filename, *args)

            with patch.object(observe.os, 'open', side_effect=blocked_open):
                writer = observe.MeasurementWriter(capacity=1)
                try:
                    writer.enqueue(path, {'input': 1})
                    self.assertTrue(writing.wait(timeout=2))
                    writer.enqueue(path, {'input': 2})
                    writer.enqueue(path, {'input': 3})
                    self.assertEqual(writer.dropped, 1)
                    self.assertFalse(path.exists())
                finally:
                    finish.set()
                    writer.close()
            self.assertEqual([json.loads(s)['input'] for s in path.read_text().splitlines()], [1, 2])
            self.assertEqual(writer.failed, 0)

    def test_failed_write_does_not_stop_future_statistics(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            writer = observe.MeasurementWriter()
            writer.enqueue(root / 'missing' / 'daily.jsonl', {'input': 1})
            writer.enqueue(root / 'daily.jsonl', {'input': 2})
            writer.close()
            self.assertEqual(writer.failed, 1)
            self.assertEqual(json.loads((root / 'daily.jsonl').read_text())['input'], 2)
