"""对隔离端口的 inferd 控制台实例做低负载集成验收。"""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import io
import json
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from PIL import Image


def verify(port, exercise_drain, image_limit, engine_version='0.5.1'):
    endpoint = f'http://127.0.0.1:{port}'

    def call(path, body=None, status=200):
        request = Request(endpoint + path, None if body is None else json.dumps(body).encode(),
                          {'Content-Type': 'application/json'})
        try:
            return urlopen(request, timeout=60)
        except HTTPError as error:
            if error.code != status:
                raise AssertionError(f'{path} returned {error.code}: {error.read(2000)!r}') from error
            return error

    def read(path, body=None, status=200):
        with call(path, body, status) as response:
            assert response.status == status, (path, response.status, status)
            return json.load(response)

    def live():
        return read('/_inferd_panel/live')

    def checked(messages, **fields):
        return {'model': model, 'messages': messages, 'temperature': 0, 'enable_thinking': False,
                'max_tokens': 16, **fields}

    def text(value):
        return [{'role': 'user', 'content': value}]

    def stream():
        request = checked(text('Review the following notes. ' * 720 + 'Now list 100 different integers.'), stream=True,
                          max_tokens=128)
        with call('/v1/chat/completions', request) as response:
            return [line[6:].strip() for line in response if line.startswith(b'data: ')]

    assert read('/health')
    card = read('/v1/models')['data'][0]
    model = card['id']
    first = live()
    assert first['online'] and first['engine_version'] == engine_version, first.get('engine_version')
    assert first['native_prefill'] and first['supports_images']
    if engine_version == '0.5.3':
        requests = read('/v1/requests')
        assert requests['engine_alive'] and isinstance(requests['requests'], list)
        assert requests['event_loop_lag_max_s'] >= 0
    with call('/metrics') as response:
        assert b'inferd:' in response.read()
    result = read('/v1/chat/completions', checked(text('Say hello in one word.')))
    assert result['choices'][0]['finish_reason'] and result['usage']['completion_tokens'] > 0
    original_stamp = first['kv_sample']['captured_at_ms']
    with ThreadPoolExecutor(1) as thread:
        output = thread.submit(stream)
        active = False
        deadline = monotonic() + 30
        while not output.done() and monotonic() < deadline:
            panel = live()
            if panel['active_http']:
                active = True
                if exercise_drain:
                    read('/_inferd_panel/drain', {}, 409)
                break
            sleep(.05)
        chunks = output.result(timeout=60)
    assert chunks[-1] == b'[DONE]' and any(json.loads(row)['choices'] for row in chunks[:-1])
    assert active, '未捕获进行中的流式请求'

    data = io.BytesIO()
    picture = Image.new('RGB', (84, 84), '#006ee6')
    unique = uuid4().bytes
    for offset, value in enumerate(unique):
        picture.putpixel((offset, 0), (value, 110, 230))
    picture.save(data, format='PNG')
    image = {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,' +
                                              base64.b64encode(data.getvalue()).decode()}}
    messages = [{'role': 'user', 'content': [
        {'type': 'text', 'text': 'Image check ' + unique.hex() + '. Name the color in one word.'}, image]}]
    before = live()['vision_cache']
    # 对照图片缓存时关闭本轮新建文本前缀，避免把两种缓存影响混在一起。
    vision_request = checked(messages, inferd={'cache': 'drop'})
    vision_first = read('/v1/chat/completions', vision_request)
    miss = live()['vision_activity']['recent'][0]
    vision_second = read('/v1/chat/completions', vision_request)
    after = live()
    hit = after['vision_activity']['recent'][0]
    assert miss['encoded'] >= 1 and hit['hits'] == hit['images'] == 1 and hit['encoded'] == 0, (miss, hit)
    assert after['vision_cache']['hits'] >= before['hits'] + 1
    assert after['vision_cache']['encoded'] >= before['encoded'] + 1
    assert after['vision_cache']['retained_bytes'] > 0
    for image_result in (vision_first, vision_second):
        assert image_result['usage']['completion_tokens'] > 0
    assert vision_first['choices'][0]['message']['content'] == vision_second['choices'][0]['message']['content'], (
        [result['choices'][0]['message']['content'] for result in (vision_first, vision_second)],
        [result['usage'] for result in (vision_first, vision_second)])
    if image_limit is not None:
        messages = [{'role': 'user', 'content': [image] * (image_limit + 1)}]
        read('/v1/chat/completions', checked(messages), 400)

    if exercise_drain:
        read('/_inferd_panel/drain', {})
        try:
            read('/v1/chat/completions', checked(text('Drain test.')), 503)
        finally:
            read('/_inferd_panel/resume', {})
    end = live()
    deadline = monotonic() + 6
    while (end['kv_sample']['captured_at_ms'] <= original_stamp or not end['kv_sample']['stats']['kv_cached_only']) and monotonic() < deadline:
        sleep(.25)
        end = live()
    stat = end['kv_sample']
    assert stat['captured_at_ms'] > original_stamp
    stats = stat['stats']
    assert stats['block_tokens'] == 32 and 0 < stats['kv_blocks'] and stats['kv_cached_only'] > 0
    assert 0 < end['prefill_average'] and 0 < end['decode_average']
    assert any(row['prefill_rows'] > 0 and row['ttft'] > 0 for row in end['history'])
    print(json.dumps({'port': port, 'engine_version': engine_version,
                      'model': model, 'context': card['max_model_len'],
                      'kv_blocks': stats['kv_blocks'], 'prefill_average': end['prefill_average'],
                      'decode_average': end['decode_average'], 'image_miss_s': miss['seconds'],
                      'image_hit_s': hit['seconds'], 'checked_drain': exercise_drain,
                      'checked_image_limit': image_limit}, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('port', type=int)
    parser.add_argument('--exercise-drain', action='store_true', help='会闸住新请求，只在隔离端口使用')
    parser.add_argument('--image-limit', type=int)
    parser.add_argument('--engine-version', choices=('0.5.1', '0.5.3', '0.5.5'), default='0.5.1')
    args = parser.parse_args()
    verify(args.port, args.exercise_drain, args.image_limit, args.engine_version)
