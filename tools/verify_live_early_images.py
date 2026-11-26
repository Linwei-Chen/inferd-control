"""对本机 inferd 前端执行图片回归和计时，使用合成截图。"""

import argparse
import base64
import io
import json
import statistics
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import time

from PIL import Image, ImageDraw


BASE = "http://127.0.0.1:8300"


def call(route, data=None):
    body = json.dumps(data).encode() if data is not None else None
    query = Request(BASE + route, body, {"Content-Type": "application/json"})
    with urlopen(query, timeout=240) as response:
        return json.load(response)


def fixture(number):
    dimensions = ((1920, 1080), (1280, 720), (640, 480), (1280, 720), (640, 480), (1280, 720))
    width, height = dimensions[number % len(dimensions)]
    image = Image.new("RGB", (width, height), (25 + number % 29, 36 + number % 31, 52 + number % 37))
    draw = ImageDraw.Draw(image)
    for left in range(16, width - 110, 295):
        for top in range(12, height - 12, 19):
            draw.text((left, top), f"def example_{number}_{top}(): return {left}", fill=(235, 239, 244))
    return image


def inline(image, level=6):
    buffer = io.BytesIO()
    image.save(buffer, "PNG", compress_level=level)
    raw = base64.b64encode(buffer.getvalue()).decode()
    return {"type": "image_url", "image_url": {"url": "data:image/png;base64," + raw}}


def idle():
    for _ in range(12):
        live = call("/_inferd_panel/live")
        assert live["online"], "inferd 离线"
        if not live["active_http"] and not live["requests"] and live["vision_activity"]["current"] is None:
            return live
        time.sleep(.25)
    raise RuntimeError("已有请求进入服务，此阶段不发送新测试。")


def batch(model, parts, expected, mode, label):
    before = idle()
    rows = before["vision_activity"]["recent"]
    last = rows[0]["id"] if rows else 0
    body = {"model": model,
            "messages": [{"role":"user", "content":[{"type":"text", "text":"Name a visible color in one word."}, *parts]}],
            "max_tokens": 8, "temperature": 0,
            "chat_template_kwargs":{"enable_thinking":False}}
    began = time.perf_counter()
    result = call("/v1/chat/completions", body)
    elapsed = time.perf_counter() - began
    assert result["usage"]["completion_tokens"] > 0 and result["choices"]
    current = idle()
    record = current["vision_activity"]["recent"][0]
    assert record["id"] == last+1, record
    assert (record["phase"], record["images"], record["hits"], record["encoded"]) == (
        "complete", len(parts), expected[0], expected[1]), record
    if mode == "after":
        assert record["early_hits"] == expected[2], record
    else:
        assert "early_hits" not in record, "服务已是早命中版，无法作为旧版对照"
    row = {"mode": mode, "case": label, "images":len(parts), "hits":record["hits"],
           "encoded":record["encoded"], "early_hits":record.get("early_hits"),
           "prepare_s":round(record["seconds"],4), "total_s":round(elapsed,4),
           "prompt_tokens":result["usage"]["prompt_tokens"],
           "cached_tokens":result["usage"]["prompt_tokens_details"]["cached_tokens"]}
    print(json.dumps(row), flush=True)
    return row


def run(mode, skip_seed):
    model = call("/v1/models")["data"][0]["id"]
    parts = [inline(fixture(i)) for i in range(47)]
    print(json.dumps({"mode":mode,"stage":"start"}),flush=True)
    if not skip_seed:
        batch(model, parts, (0,47,0), mode, "seed")
    samples = {19:[], 47:[]}
    for attempt in range(3):
        counts = (19,47) if attempt % 2 == 0 else (47,19)
        for n in counts:
            samples[n].append(batch(model, parts[:n], (n,0,n), mode, f"warm-{n}-{attempt}"))
    print(json.dumps({"mode":mode,"median":{n:statistics.median(row["prepare_s"] for row in rows)
                                               for n,rows in samples.items()}}),flush=True)
    if mode == "after":
        batch(model, [*parts[:19], inline(fixture(50))], (19,1,19), mode, "mixed")
        batch(model, [inline(fixture(4),level=0)], (1,0,0), mode, "repacked")
        damaged={"type":"image_url","image_url":{"url":"data:image/png;base64,bm90YW5pbWFnZQ=="}}
        try:
            call("/v1/chat/completions", {"model":model,"max_tokens":8,"messages":[
                {"role":"user","content":[parts[-1],damaged]}]})
        except HTTPError as e:
            assert e.code == 400, e
            e.close()
        else:
            raise AssertionError("坏图被接受")
        batch(model, [parts[-1]], (1,0,1), mode, "recovery")
    assert call("/health")["ok"]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("before","after"))
    p.add_argument("--skip-seed", action="store_true", help="已有同一组合成图片的暖缓存时续跑")
    args = p.parse_args()
    run(args.mode, args.skip_seed)
