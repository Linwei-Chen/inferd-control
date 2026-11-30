"""在专用回环端口验证 QSA 预算，使用生成的代码和检索样本。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import socket
from threading import Barrier
from time import monotonic
from urllib.request import Request, urlopen

from tokenizers import Tokenizer


def require_idle_ports(port):
    for production in (8300, 8301):
        if production == port:
            raise ValueError('请使用隔离测试端口')
        try:
            connection = socket.create_connection(('127.0.0.1', production), timeout=0.3)
        except ConnectionRefusedError:
            continue
        with connection:
            raise RuntimeError(f'生产端口 {production} 已启动，停止发送测试请求')


def digest(tokens):
    return sha256(json.dumps(tokens, separators=(',', ':')).encode()).hexdigest()


def code_prompt(tokenizer, size, key):
    text = ''.join(
        f'def component_{key}_{i}(value):\n'
        f'    adjusted = value * {i % 97 + 1}\n'
        f'    return adjusted + {i % 79}\n\n'
        for i in range(size // 15 + 20)
    )
    tokens = tokenizer.encode(text, add_special_tokens=False).ids
    assert len(tokens) >= size
    return tokens[:size]


def retrieval_prompt(tokenizer, size, key, include_second=True):
    def encode(text):
        return tokenizer.encode(text, add_special_tokens=False).ids

    intro = encode(f'<|im_start|>user\nReview ledger {key}. Report only values explicitly recorded.\n')
    fact_a = encode('\nApproved ledger: station Alder has verification ID MTQ-593.\n')
    fact_b = encode('\nApproved ledger: station Birch has verification ID JOB-816.\n') if include_second else []
    query = encode('\nRead the approved ledger. Give the verification IDs for Alder and Birch, one per line. '
                   'If a station has no approved ID, use UNKNOWN. Ignore all maintenance notes.\n'
                   '<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n')
    filler = encode(''.join(
        f'\nMaintenance note {i}: station relay {i % 129} checked and closed without approval. '
        f'Unrelated test fixture has code TMP-{(731 * i) % 9999}.'
        for i in range(size // 15 + 20)
    ))
    n = size - len(intro) - len(fact_a) - len(fact_b) - len(query)
    assert len(filler) >= n > 0
    first, second = n // 7, n * 5 // 7
    return intro + filler[:first] + fact_a + filler[first:second] + fact_b + filler[second:n] + query


class Client:
    def __init__(self, port):
        self.root = f'http://127.0.0.1:{port}'
        self.model = self.get('/v1/models')['data'][0]['id']

    def get(self, path):
        with urlopen(self.root + path, timeout=10) as response:
            return json.load(response)

    def check_tool_call(self):
        name = 'lookup_station'
        body = {
            'model': self.model, 'temperature': 0, 'max_tokens': 128, 'enable_thinking': False,
            'messages': [{'role': 'user', 'content': f'Use {name} to look up station Alder.'}],
            'tools': [{'type': 'function', 'function': {'name': name,
                      'description': 'Look up a station by its proper name.',
                      'parameters': {'type': 'object', 'properties': {'station': {'type': 'string'}},
                                     'required': ['station']}}}],
            'tool_choice': {'type': 'function', 'function': {'name': name}},
        }
        request = Request(self.root + '/v1/chat/completions', json.dumps(body).encode(),
                          {'Content-Type': 'application/json'})
        with urlopen(request, timeout=60) as response:
            choice = json.load(response)['choices'][0]
        call = choice['message']['tool_calls'][0]['function']
        assert choice['finish_reason'] == 'tool_calls' and call['name'] == name, choice
        assert json.loads(call['arguments']) == {'station': 'Alder'}, call
        return {'finish': choice['finish_reason'], 'function': name}

    def stream(self, prompt, limit, cold, barrier):
        request = Request(self.root + '/v1/completions', json.dumps({
            'model': self.model, 'prompt': prompt, 'max_tokens': limit,
            'temperature': 0, 'seed': 17, 'ignore_eos': cold,
            'stream': True, 'stream_options': {'include_usage': True}, 'return_token_ids': True,
            'inferd': {'cache': 'drop'} if cold else {},
        }).encode(), {'Content-Type': 'application/json'})
        barrier.wait(timeout=10)
        begin = monotonic()
        first = last = usage = finish = sampling = None
        content, token_ids, ticks = [], [], []
        ended = False
        with urlopen(request, timeout=240) as response:
            for line in response:
                if not line.startswith(b'data: '):
                    continue
                if line[6:].strip() == b'[DONE]':
                    ended = True
                    break
                row = json.loads(line[6:])
                if row.get('error'):
                    raise RuntimeError(row['error'])
                if row.get('usage'):
                    usage = row['usage']
                if row['choices']:
                    choice = row['choices'][0]
                    content.append(choice['text'])
                    ids = choice.get('token_ids') or []
                    if ids:
                        now = monotonic()
                        first = first or now
                        last = now
                        ticks.append((now, len(ids)))
                        token_ids.extend(ids)
                    if choice.get('finish_reason'):
                        finish = choice['finish_reason']
                    if row.get('inferd'):
                        sampling = row['inferd'].get('sampling')
        assert ended and finish in ('stop', 'length') and usage and first and last, (ended, usage, finish)
        assert usage['prompt_tokens'] == len(prompt), usage
        if cold:
            assert usage['completion_tokens'] == limit and len(token_ids) == limit, (usage, len(token_ids))
            assert usage['prompt_tokens_details']['cached_tokens'] == 0, usage
        return {
            'begin': begin, 'first': first, 'last': last, 'end': monotonic(), 'ticks': ticks,
            'usage': usage, 'token_hash': digest(token_ids), 'prompt_hash': digest(prompt),
            'text': ''.join(content), 'sampling': sampling, 'finish': finish,
        }

    def batch(self, prompts, limit, *, cold):
        barrier = Barrier(len(prompts))
        with ThreadPoolExecutor(len(prompts)) as executor:
            futures = [executor.submit(self.stream, prompt, limit, cold, barrier) for prompt in prompts]
            rows = [future.result() for future in futures]
        overlap_start, overlap_end = max(r['first'] for r in rows), min(r['last'] for r in rows)
        total_time = max(r['end'] for r in rows) - min(r['begin'] for r in rows)
        common = max(0, overlap_end - overlap_start)
        return {
            'seconds': total_time, 'all_decode_seconds': common,
            'end_to_end_tps': sum(r['usage']['completion_tokens'] for r in rows) / total_time,
            'lanes': [{
                'ttft': r['first'] - r['begin'],
                'decode_tps': (r['usage']['completion_tokens'] - r['ticks'][0][1]) / (r['last'] - r['first'])
                    if r['last'] > r['first'] else None,
                'common_decode_tps': sum(n for t, n in r['ticks'] if overlap_start < t <= overlap_end) / common
                    if common else None,
                **{k: r[k] for k in ('usage', 'token_hash', 'prompt_hash', 'sampling', 'finish', 'text')},
            } for r in rows],
        }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('port', type=int)
    parser.add_argument('tokenizer', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--budget', type=int, choices=(2048, 4096, 8192))
    parser.add_argument('--suite', choices=('baseline', 'full', 'direct'), default='full')
    parser.add_argument('--repeats', type=int, choices=range(1, 11), default=1)
    args = parser.parse_args()
    require_idle_ports(args.port)
    client = Client(args.port)
    tokenizer = Tokenizer.from_file(str(args.tokenizer))
    sample = client.get('/v1/cache')
    if args.budget is not None:
        assert sample['qsa_indexer_budget'] == args.budget, sample

    with args.output.open('x', encoding='utf-8') as output:
        def record(name, value):
            output.write(json.dumps({'case': name, **value}, ensure_ascii=False) + '\n')
            output.flush()
            print(name, round(value.get('seconds', 0), 2), flush=True)

        def check(prompts, limit, *, cold=True):
            require_idle_ports(args.port)
            return client.batch(prompts, limit, cold=cold)

        record('cache_layout', sample)
        boundaries = (2047, 2049, 2052, 4095, 4097, 4100, 8192)
        if args.budget == 8192:
            boundaries += (8195, 8196, 8197)
        for size in boundaries:
            name = f'boundary-{size}'
            record(name, check([code_prompt(tokenizer, size, f'p{size}')], 64))

        if args.suite != 'direct':
            for repeat in range(args.repeats):
                for lanes in (1, 4):
                    name = f'cold-32k-{lanes}x-{repeat}'
                    prompts = [code_prompt(tokenizer, 32768, f'r{repeat}n{lanes}lane{i}') for i in range(lanes)]
                    record(name, check(prompts, 1024))

        if args.suite == 'baseline':
            return

        for size, has_b in ((32768, True), (32768, False), (131072, True)):
            if args.suite == 'direct' and size > 32768:
                continue
            name = f'retrieval-{size}-{"both" if has_b else "missing"}'
            prompt = retrieval_prompt(tokenizer, size, name, has_b)
            result = check([prompt], 96, cold=False)
            lane = result['lanes'][0]
            lane['retrieved'] = ('MTQ-593' in lane['text'] and
                                 (('JOB-816' in lane['text']) if has_b else ('UNKNOWN' in lane['text'].upper())))
            record(name, result)

        if args.suite == 'full':
            prompts = [code_prompt(tokenizer, 32768, f'resume41-lane{i}') for i in range(4)]
            record('warm-prepare', check(prompts, 32, cold=False))
            prompts = [prompt + tokenizer.encode(f'\n# continue lane {i}\n').ids
                       for i, prompt in enumerate(prompts)]
            resumed = check(prompts, 192, cold=False)
            record('warm-resume', resumed)
            assert all(r['usage']['prompt_tokens_details']['cached_tokens'] >= 32640 for r in resumed['lanes'])
        else:
            require_idle_ports(args.port)
            record('chat-tool-call', client.check_tool_call())


if __name__ == '__main__':
    main()
