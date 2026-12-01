"""检查隔离实例多路续聊的旧图命中、首字延迟与发送阶段。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier, Event
from time import monotonic
from urllib.request import Request, urlopen

from verify_live_early_images import fixture, inline


def run(port, image_count, lanes):
    base = f'http://127.0.0.1:{port}'

    def call(path, body=None):
        request = Request(base + path, data=body, headers={'Content-Type': 'application/json'})
        return urlopen(request, timeout=180)

    def read(path):
        with call(path) as response:
            return json.load(response)

    model = read('/v1/models')['data'][0]['id']
    pictures = [inline(fixture(index)) for index in range(image_count)]
    first_turn = {'role': 'user', 'content': [
        {'type': 'text', 'text': 'These screenshots contain synthetic project notes. Reply OK.'}, *pictures,
    ]}

    def payload(messages, stream=False):
        fields = {'model': model, 'messages': messages, 'temperature': 0, 'enable_thinking': False,
                  'max_tokens': 12, 'stream': stream}
        if stream:
            fields['stream_options'] = {'include_usage': True}
        return json.dumps(fields).encode()

    with call('/v1/chat/completions', payload([first_turn])) as response:
        seed = json.load(response)
    answer = seed['choices'][0]['message']['content']
    assert answer
    before = read('/_inferd_panel/live')['vision_cache']
    barrier = Barrier(lanes)
    done = Event()
    stage_seconds = {}

    def sample():
        while not done.is_set():
            for row in read('/v1/requests')['requests']:
                stages = row['stages']
                stage = row['stage']
                if stage in ('lock_wait', 'locked', 'written') and stage in stages:
                    duration = row['age_s'] - stages[stage]
                    stage_seconds[stage] = max(stage_seconds.get(stage, 0), duration)
                if 'submitted' in stages and 'lock_wait' in stages:
                    duration = stages['submitted'] - stages['lock_wait']
                    stage_seconds['send_total'] = max(stage_seconds.get('send_total', 0), duration)
            done.wait(.05)

    def continuation(lane):
        messages = [first_turn, {'role': 'assistant', 'content': answer},
                    {'role': 'user', 'content': f'Agent {lane}. Name one visible color in one word.'}]
        body = payload(messages, True)
        barrier.wait(timeout=20)
        start = monotonic()
        first = usage = None
        with call('/v1/chat/completions', body) as response:
            for line in response:
                if not line.startswith(b'data: ') or line.strip() == b'data: [DONE]':
                    continue
                data = json.loads(line[6:])
                usage = data.get('usage') or usage
                for choice in data.get('choices', []):
                    delta = choice.get('delta', {})
                    if first is None and any(delta.get(k) for k in ('content', 'reasoning_content', 'tool_calls')):
                        first = monotonic() - start
        assert first is not None and usage
        return {'lane': lane, 'ttft_s': round(first, 3), 'wall_s': round(monotonic() - start, 3),
                'prompt': usage['prompt_tokens'], 'output': usage['completion_tokens'],
                'cached': usage.get('prompt_tokens_details', {}).get('cached_tokens', 0)}

    with ThreadPoolExecutor(max_workers=lanes + 1) as pool:
        sampling = pool.submit(sample)
        try:
            rows = list(pool.map(continuation, range(1, lanes + 1)))
        finally:
            done.set()
            sampling.result()
    snapshot = read('/_inferd_panel/live')
    after = snapshot['vision_cache']
    hits = after['hits'] - before['hits']
    encoded = after['encoded'] - before['encoded']
    print(json.dumps({'version': snapshot['engine_version'], 'images_per_lane': image_count,
                      'hits': hits, 'encoded': encoded, 'stages_s': stage_seconds, 'requests': rows}),
          flush=True)
    assert hits == lanes * image_count and encoded == 0, (hits, encoded)
    assert all(row['cached'] > 0 for row in rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('port', type=int, choices=range(18000, 19000), metavar='隔离端口')
    parser.add_argument('--images', type=int, default=24)
    parser.add_argument('--lanes', type=int, default=4)
    args = parser.parse_args()
    run(args.port, args.images, args.lanes)
