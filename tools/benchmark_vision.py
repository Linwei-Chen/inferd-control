"""在空闲 Studio 上测试 inferd 视觉缓存；仅发送合成截图和代码。"""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import io
from itertools import count
import json
from pathlib import Path
import random
import re
from threading import Barrier, Event
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from PIL import Image, ImageDraw


BASE = "http://127.0.0.1:8300"
MODEL = "Qwen3.8-Flash-Next-oQ4e-mtp"
LOG = Path.home() / "inference/logs/serve-8300.log"
VISION_LOG = re.compile(
    r"^\[vision-cache\] images=(\d+) encoded=(\d+) retained_mib=([\d.]+) "
    r"tower_ms=([\d.]+) prepare_ms=([\d.]+)$"
)
DIMS = [(640, 480)] * 4 + [(1280, 720), (1920, 1080)]
START = time.monotonic()
RNG = random.Random(int(time.time_ns()))


def live():
    with urlopen(BASE + "/_inferd_panel/live", timeout=30) as response:
        return json.load(response)


def screenshots(group, sizes=DIMS):
    items = []
    for index, (width, height) in enumerate(sizes):
        shade = (24 + group % 39, 36 + index * 11, 58 + group % 78)
        image = Image.new("RGB", (width, height), shade)
        draw = ImageDraw.Draw(image)
        for column in range(18, width - 100, 295):
            for row in range(20, height - 15, 19):
                draw.text((column, row), f"def render_{group}_{index}({row}): return True", fill=(230, 241, 245))
        raw = io.BytesIO()
        image.save(raw, "PNG")
        url = "data:image/png;base64," + base64.b64encode(raw.getvalue()).decode()
        items.append({"type": "image_url", "image_url": {"url": url}})
    return items


def messages(images, extra=""):
    # 给每条请求一个不同的、固定长度的早期前缀，防止原生 KV 重用干扰视觉 A/B。
    marker = " ".join(str(RNG.randint(100, 999)) for _ in range(30))
    return [
        {"role": "system", "content": marker + "\nYou are examining software screenshots."},
        {"role": "user", "content": [{"type": "text", "text": extra + "\nSummarize the code and list the screenshots."}, *images]},
    ]


def stream(prompt, out, ready=None):
    body = {"model": MODEL, "messages": prompt, "temperature": 0, "max_tokens": out, "ignore_eos": True,
            "stream": True, "stream_options": {"include_usage": True}, "chat_template_kwargs": {"enable_thinking": False}}
    request = Request(BASE + "/v1/chat/completions", json.dumps(body).encode(),
                      {"Content-Type": "application/json"})
    began = time.monotonic()
    times, usage, finished, done = [], None, None, False
    with urlopen(request, timeout=150) as response:
        for line in response:
            if not line.startswith(b"data: "):
                continue
            payload = line[6:].strip()
            if payload == b"[DONE]":
                done = True
                break
            event = json.loads(payload)
            usage = event.get("usage") or usage
            for choice in event.get("choices", []):
                delta = choice.get("delta", {})
                if any(delta.get(key) for key in ("content", "reasoning_content", "reasoning", "tool_calls")):
                    times.append(time.monotonic())
                    if ready is not None:
                        ready.set()
                finished = choice.get("finish_reason") or finished
    ended = time.monotonic()
    assert done and times and usage and finished, (usage, finished, done)
    assert usage["completion_tokens"] == out, usage
    return {"begin": began - START, "first": times[0] - START, "end": ended - START,
            "ttft": times[0] - began, "elapsed": ended - began, "input": usage["prompt_tokens"],
            "cached": usage["prompt_tokens_details"]["cached_tokens"], "output": usage["completion_tokens"],
            "arrivals": [t - START for t in times]}


def vision_since(offset):
    with LOG.open(encoding="utf-8") as log:
        log.seek(offset)
        return [
            {"images": int(m[1]), "encoded": int(m[2]), "retained_mib": float(m[3]),
             "tower_ms": float(m[4]), "prepare_ms": float(m[5])}
            for line in log if (m := VISION_LOG.fullmatch(line.strip()))
        ]


def delta(before, after):
    return {key: after[key] - before[key] for key in ("images", "hits", "encoded", "evictions")}


def wait_idle():
    for _ in range(10):
        s = live()
        if s["online"] and s["active_http"] == 0 and not s["requests"]:
            return s["vision_cache"]
        time.sleep(0.4)
    raise RuntimeError("生产服务忙或离线，停止发送新的测试请求")


def wait_to_start(timeout):
    expires = time.monotonic() + timeout
    ready = 0
    previous = None
    while time.monotonic() < expires:
        state = live()
        if not state["online"]:
            raise RuntimeError("生产引擎离线，测试尚未发出请求")
        active = state["active_http"]
        cache = state["vision_cache"]
        fingerprint = (active, cache["images"], cache["hits"])
        if fingerprint != previous:
            progress = [{"phase": r["phase"], "input": r["input"], "output": r["output"], "prefill_pos": r["prefill_pos"]}
                        for r in state["requests"]]
            print("OBSERVE", json.dumps({"active": active, "cache": cache, "requests": progress}), flush=True)
            previous = fingerprint
        ready = ready + 1 if active == 0 and not state["requests"] else 0
        if ready == 2:
            return
        time.sleep(5)
    raise RuntimeError("等待生产服务空闲超时，测试尚未发出请求")


def batch(prompts, out, pool):
    gate = Barrier(len(prompts))
    def send(prompt):
        gate.wait(timeout=10)
        return stream(prompt, out)
    before = time.monotonic()
    calls = list(pool.map(send, prompts))
    return calls, time.monotonic() - before


def run_batch(label, prompts, expected_encoded, out, pool):
    before = wait_idle()
    offset = LOG.stat().st_size
    calls, wall = batch(prompts, out, pool)
    after = wait_idle()
    v = vision_since(offset)
    changes = delta(before, after)
    assert changes["encoded"] == expected_encoded and sum(x["encoded"] for x in v) == expected_encoded, (changes, v)
    assert after["retained_bytes"] <= after["capacity_bytes"], after
    for call in calls:
        call.pop("arrivals")
    row = {"label": label, "http": calls, "wall": wall, "vision": v, "cache": changes}
    print(json.dumps(row), flush=True)
    return row


def mixed(label, images, expected_encoded, pool):
    before = wait_idle()
    offset = LOG.stat().st_size
    signals = [Event(), Event()]
    old = [pool.submit(stream, messages([], "Write a detailed report in complete sentences."), 1024, ready)
           for ready in signals]
    for ready in signals:
        assert ready.wait(timeout=30), "背景流未开始输出"
    time.sleep(0.6)
    incoming = time.monotonic() - START
    foreground, wall = batch([messages(items) for items in images], 96, pool)
    sent_first = max(row["first"] for row in foreground)
    background = []
    for task in old:
        row = task.result()
        arrivals = row.pop("arrivals")
        gaps = [b - a for a, b in zip(arrivals, arrivals[1:]) if a < sent_first and b > incoming]
        row["max_gap_during_arrival"] = max(gaps, default=None)
        row["chunks_during_arrival"] = sum(incoming <= t < sent_first for t in arrivals)
        assert row["first"] < incoming < sent_first < row["end"], row
        background.append(row)
    for row in foreground:
        row.pop("arrivals")
    v = vision_since(offset)
    after = wait_idle()
    changes = delta(before, after)
    assert changes["encoded"] == expected_encoded and sum(x["encoded"] for x in v) == expected_encoded, (changes, v)
    row = {"label": label, "http": foreground, "wall": wall, "vision": v, "cache": changes,
           "background": background, "arrival_window": sent_first - incoming}
    print(json.dumps(row), flush=True)
    return row


def verify_rejection(img):
    before = wait_idle()
    bad = [{"type": "image_url", "image_url": {"url": "data:image/png;base64,bm90YW5pbWFnZQ=="}}]
    try:
        stream(messages(img + bad), 8)
    except HTTPError as e:
        assert e.code == 400, e
        e.close()
    else:
        raise AssertionError("无效图片未被拒绝")
    assert wait_idle() == before


def main(output_path, stages):
    seed = RNG.randrange(2000000, 9000000)
    trial = count(seed)
    wait_to_start(600)
    started = wait_idle()
    print("READY", started, flush=True)
    results = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        if "single" in stages or "long" in stages:
            sample = screenshots(next(trial), [(640, 480)])
            results.append(run_batch("warmup", [messages(sample)], 1, 16, pool))
            verify_rejection(sample)

        for stage, n, repeats in (("single", 1, 4), ("parallel", 4, 3)):
            if stage not in stages:
                continue
            for repeat in range(repeats):
                groups = [screenshots(next(trial)) for _ in range(n)]
                cold = run_batch(f"n{n}-{repeat}-vision-miss", [messages(group) for group in groups], n * 6, 128, pool)
                hot = run_batch(f"n{n}-{repeat}-vision-hit", [messages(group) for group in groups], 0, 128, pool)
                assert all(r["cached"] == 0 for r in cold["http"] + hot["http"]), (cold["http"], hot["http"])
                assert abs(sum(r["input"] for r in cold["http"]) - sum(r["input"] for r in hot["http"])) <= n * 4
                results.extend((cold, hot))

        if "mixed" in stages:
            groups = [screenshots(next(trial)) for _ in range(2)]
            results.append(mixed("2decode-2image-vision-miss", groups, 12, pool))
            results.append(mixed("2decode-2image-vision-hit", groups, 0, pool))

        if "long" in stages:
            group = screenshots(next(trial))
            extra = "\n".join(f"def render_scene_{i}(value, history, context): return value + history.get({i}, 0)" for i in range(1400))
            prompt = messages(group, extra)
            results.append(run_batch("long-first", [prompt], 6, 128, pool))
            prompt = [*prompt, {"role": "assistant", "content": "I reviewed the code."},
                      {"role": "user", "content": "Continue, checking the existing screenshots."}]
            results.append(run_batch("long-resume", [prompt], 0, 128, pool))
            prompt = [*prompt, {"role": "assistant", "content": "Ready for the next screenshot."},
                      {"role": "user", "content": [{"type": "text", "text": "Also examine this new screenshot."},
                                                    *screenshots(next(trial), [(640, 480)])]}]
            results.append(run_batch("long-resume-add-image", [prompt], 1, 128, pool))

    end = wait_idle()
    result = {"initial": started, "final": end, "samples": results}
    Path(output_path).write_text(json.dumps(result, indent=2) + "\n")
    print("FINISHED", end, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output")
    parser.add_argument("stages", nargs="*", choices=("single", "parallel", "mixed", "long"))
    options = parser.parse_args()
    main(options.output, options.stages or ("single", "parallel", "mixed", "long"))
