"""在用户会话中管理本机 inferd 服务和对应的 Zcode 模型。"""

import copy
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent
HOME = Path.home()
STATE = HOME / 'Library/Application Support/InferdMenu'
SETTINGS, APPLIED = STATE / 'settings.json', STATE / 'applied.json'
RUNNER = HOME / '.local/opt/inferd-0.4.5/run.sh'
PREFILL_RUNNER = HOME / '.local/opt/inferd-0.4.5-panel/run.sh'
LAUNCHER = RUNNER
PROVIDER = HOME / '.zcode/v2/provider_config.json'
BASE = 'http://127.0.0.1:8300'
FLASH = 'Qwen3.8-Flash-Next-oQ4e-mtp'
DEFAULT = {'model': '27b', 'draftMode': 'auto', 'draftPath': '', 'mtpDrafts': None, 'agents': 4,
           'context': 32768, 'kv': 4, 'snapshots': 8, 'step': 2048,
           'qa8': 'auto', 'pf8': 'auto', 'spillPath': '', 'spillGiB': 64,
           'persist': True, 'temperature': '', 'topP': '', 'topK': '', 'thinking': 'auto',
           'imageMaxCount': 16, 'visionCacheMiB': 256, 'visionCachePolicy': 'lru'}


class Busy(Exception):
    pass


def atomic_json(path, obj, mode=0o600):
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as fd:
        temp = Path(fd.name)
        json.dump(obj, fd, ensure_ascii=False, indent=2)
        fd.write('\n')
        fd.flush()
        os.fsync(fd.fileno())
    try:
        temp.chmod(mode)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def load(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def http(path, post=False, timeout=4):
    request = Request(BASE + path, data=b'' if post else None)
    with urlopen(request, timeout=timeout) as reply:
        return json.load(reply)


def probe(path):
    try:
        return http(path, timeout=2)
    except (OSError, ValueError):
        return None


def run(argv, extra=None, timeout=530):
    env = {**os.environ, 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin',
           'INFERD_MODELS': os.environ.get('INFERD_MODELS', str(HOME / 'models')), 'INFERD_HOST': '127.0.0.1',
           'INFERD_LOGS': str(HOME / 'inference/logs')}
    env.update(extra or {})
    return subprocess.run([str(item) for item in argv], env=env, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)


def required(result):
    if result.returncode:
        message = (result.stderr or result.stdout or 'inferd 命令失败').strip()
        raise RuntimeError('\n'.join(message.splitlines()[-9:]))
    return result.stdout


def validate(user):
    if any(key not in DEFAULT for key in user):
        raise ValueError('存在未知设置字段')
    values = DEFAULT | user
    if type(values['imageMaxCount']) is not int or values['imageMaxCount'] < 1:
        raise ValueError('单次请求图片上限须为正整数')
    if type(values['visionCacheMiB']) is not int or not 0 <= values['visionCacheMiB'] <= 4096:
        raise ValueError('视觉缓存上限须为 0–4096 MiB')
    if values['visionCachePolicy'] not in ('lru', 'fifo'):
        raise ValueError('请选择视觉缓存的淘汰策略')
    for key, limits in {'agents': (1, 64), 'context': (4096, 262144), 'kv': (1, 96),
                        'snapshots': (0, 512), 'step': (256, 8192), 'spillGiB': (1, 1024)}.items():
        if type(values[key]) is not int or not limits[0] <= values[key] <= limits[1]:
            raise ValueError(f'{key} 的可用范围为 {limits[0]}–{limits[1]}')
    for key, allowed in {'draftMode': ('auto', 'off', 'dflash', 'mtp'), 'qa8': ('auto', 'on', 'off'),
                         'pf8': ('auto', 'on', 'off'), 'thinking': ('auto', 'none', 'low', 'medium', 'xhigh')}.items():
        if values[key] not in allowed:
            raise ValueError(f'{key} 选项无效')
    for key in ('model', 'draftPath', 'spillPath', 'temperature', 'topP', 'topK'):
        if not isinstance(values[key], str):
            raise ValueError(f'{key} 必须是文本')
        values[key] = values[key].strip()
    if not values['model']:
        raise ValueError('请选择本机模型目录或模型预设')
    drafts = values['mtpDrafts']
    if drafts is not None and (type(drafts) is not int or not 1 <= drafts <= 15):
        raise ValueError('MTP 每轮草稿数须为 1–15，或使用引擎默认值')
    if type(values['persist']) is not bool:
        raise ValueError('SSD 重启恢复选项无效')
    return values


def request_defaults(values):
    defaults = {}
    for key, name, convert, low, high in (('temperature', 'temperature', float, 0, 2),
                                           ('topP', 'top_p', float, 0.000001, 1),
                                           ('topK', 'top_k', int, -1, 1048576)):
        if not values[key]:
            continue
        n = convert(values[key])
        if not low <= n <= high:
            raise ValueError(f'{name} 的可用范围为 {low}–{high}')
        defaults[name] = n
    if values['thinking'] != 'auto':
        defaults['thinking'] = values['thinking']
    return defaults


def validate_flash_experts(model_path, config):
    # inferd 0.4.5 的 load_moe 只支持 4/8-bit，组大小须为 64 的倍数。
    quantization = config.get('quantization') or config.get('quantization_config') or {}
    index = load(model_path / 'model.safetensors.index.json', {})
    for name in index.get('weight_map', {}):
        if '.switch_mlp.' not in name or not name.endswith('.weight'):
            continue
        layer = quantization.get(name.removesuffix('.weight'), quantization)
        if not isinstance(layer, dict):
            continue
        bits = layer.get('bits', quantization.get('bits'))
        group = layer.get('group_size', quantization.get('group_size'))
        if isinstance(bits, int) and bits not in (4, 8):
            raise ValueError(f'这份模型的专家权重是 {bits}-bit。inferd 0.4.5 的 Flash-Next 专家层仅支持 4-bit 和 8-bit。')
        if isinstance(group, int) and (group < 64 or group % 64):
            raise ValueError(f'这份模型的专家量化组为 {group}。inferd 0.4.5 要求它是 64 的倍数。')


def startup(values, original=False):
    if not RUNNER.is_file():
        raise ValueError('请先按 README 安装 inferd 0.4.5')
    model = values['model']
    if model not in {'flash-next', '27b', '27b-8bit'}:
        model = str(Path(model).expanduser().resolve())
        if not (Path(model) / 'config.json').is_file():
            raise ValueError('模型目录缺少 config.json')
    draft = values['draftMode']
    options = [LAUNCHER, 'start', '--model', model, '--spill', 'off', '--dry-run']
    if draft == 'off' or draft == 'mtp':
        options += ['--draft', 'none']
    if draft == 'dflash':
        path = Path(values['draftPath']).expanduser().resolve()
        if not (path / 'config.json').is_file():
            raise ValueError('请选择完整的 DFlash 草稿权重目录')
        options += ['--draft', str(path)]
    result = run(options, timeout=30)
    preview = required(result)
    if 'warning (dry run)' in result.stderr:
        raise ValueError(result.stderr.strip())
    model_path = Path(next(line[10:].strip() for line in preview.splitlines() if line.startswith('model     ')))
    engine = next(line for line in preview.splitlines() if line.startswith('engine    '))
    env_fields = dict(part.split('=', 1) for part in shlex.split(engine) if part.startswith(('DRAFT=', 'MTP=')))
    model_config = load(model_path / 'config.json', {})
    language = model_config.get('text_config', model_config)
    is_flash = (model_path.name == FLASH or str(language.get('model_type', '')).startswith('qwen4_exp'))
    if is_flash:
        validate_flash_experts(model_path, model_config)
    if draft == 'mtp' and not (language.get('mtp') or language.get('mtp_num_hidden_layers') or is_flash):
        raise ValueError('这份权重没有可识别的 MTP 配置')
    if draft == 'dflash' and is_flash:
        raise ValueError('已安装的 inferd 0.4.5 的 Flash-Next 路径使用 MTP')
    if is_flash and values['spillPath']:
        raise ValueError('Flash-Next 的 inferd 路径没有 SSD 前缀恢复')
    max_context = language.get('max_position_embeddings')
    if isinstance(max_context, int) and values['context'] > max_context:
        raise ValueError(f'所选权重的上下文上限为 {max_context:,} tokens')
    spill = ''
    if values['spillPath']:
        p = Path(values['spillPath']).expanduser().resolve()
        if not p.is_dir() or not os.access(p, os.W_OK):
            raise ValueError('请选择已挂载且可写的 SSD 目录')
        spill = str(p)
    env = {'PY': str(ROOT / 'python-launcher.sh'), 'MODEL': str(model_path),
           'MTP': '1' if draft == 'mtp' or (draft == 'auto' and is_flash) else env_fields.get('MTP', '0'),
           'DRAFT': env_fields.get('DRAFT', ''), 'SPILL_DIR': spill,
           'SPILL_GIB': str(values['spillGiB']), 'SPILL_PERSIST': str(int(values['persist'])),
           'INFERD_STRICT_MODEL': '1', 'INFERD_PANEL_DEFAULTS': json.dumps(request_defaults(values)),
           'VISION': '1', 'INFERD_IMAGE_MAX_COUNT': str(values['imageMaxCount']),
           'INFERD_VISION_FEATURE_CACHE_MIB': str(values['visionCacheMiB']),
           'INFERD_VISION_FEATURE_CACHE_POLICY': values['visionCachePolicy']}
    for field in ('qa8', 'pf8'):
        if values[field] != 'auto':
            env[field.upper()] = str(int(values[field] == 'on'))
    if env['MTP'] == '1' and values.get('mtpDrafts') is not None:
        env['MTP_K'] = str(values['mtpDrafts'])
    native_prefill = not original and PREFILL_RUNNER.is_file()
    env['INFERD_PANEL_PREFILL'] = str(int(native_prefill))
    command = [PREFILL_RUNNER if native_prefill else RUNNER, 8300, values['agents'], values['step'], values['kv'],
               values['snapshots'], values['context']]
    return command, env, model_path


def quiet():
    if not probe('/health'):
        status = run([LAUNCHER, 'status'], timeout=6)
        if status.returncode == 0:
            raise Busy('inferd 的进程还在，但 API 未就绪。请稍等。')
        return
    try:
        http('/_inferd_panel/drain', post=True)
        return
    except HTTPError as error:
        if error.code == 409:
            raise Busy('仍有 Agent 请求，等待空闲再切换') from None
        if error.code != 404:
            raise
    # 还未启用监控的原版实例。连续观察短暂空闲，再交给原版启动器停止。
    for _ in range(3):
        cache = probe('/v1/cache')
        if cache is None or cache.get('running') or cache.get('waiting'):
            raise Busy('仍有 Agent 请求，等待空闲再切换')
        time.sleep(1)


def sync_zcode():
    cards = http('/v1/models')['data']
    if not cards:
        raise RuntimeError('inferd 没有报告已加载的模型')
    if not PROVIDER.exists():
        raise RuntimeError('找不到 Zcode 供应商配置')
    old = PROVIDER.read_bytes()
    document = json.loads(old)
    cfg = document['config']
    rows = cfg['modelConfigRules']['providerModelRules']
    provider = next(p for p in cfg['providerConfigRules']['providerRules'] if p['providerId'] == 'inferd-local')
    baseline = next(p for p in rows if p['providerId'] == 'inferd-local')
    ids = provider['config']['personalModelIds']
    official_id = cards[0]['id']
    for card in cards:
        name, context = card['id'], card['max_model_len']
        existing = next((p for p in rows if p['providerId'] == 'inferd-local' and p['modelId'] == name), None)
        if existing is None:
            existing = copy.deepcopy(baseline)
            existing['modelId'] = name
            rows.append(existing)
        existing['config']['properties']['contextWindow'] = context
        existing['config']['optionSpecs']['maxOutputTokens']['max'] = min(32768, context // 2)
        if name not in ids:
            ids.append(name)
    if official_id in ids:
        ids.remove(official_id)
        ids.insert(0, official_id)
    if document == json.loads(old):
        return f'Zcode 已同步 {official_id} · {cards[0]["max_model_len"]:,}'
    if PROVIDER.read_bytes() != old:
        raise Busy('Zcode 正在保存设置，请再点一次同步')
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    backup = PROVIDER.with_name(PROVIDER.name + '.bak-inferd-panel-' + stamp)
    with open(backup, 'xb', opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
        f.write(old)
    atomic_json(PROVIDER, document, PROVIDER.stat().st_mode & 0o777)
    return f'Zcode 已同步 {official_id} · {cards[0]["max_model_len"]:,}'


def state():
    applied = load(APPLIED, None)
    return {'settings': DEFAULT | load(SETTINGS, {}),
            'applied': None if applied is None else DEFAULT | applied}


def start(values, *, force=False):
    command, env, target = startup(values)
    previous = load(APPLIED, None)
    online = probe('/health') is not None or (force and run([LAUNCHER, 'status'], timeout=6).returncode == 0)
    if force:
        # 启动器本身也会等待旧进程退出，强制模式只给旧进程短暂清理时间。
        env['STOP_WAIT'] = '1'
    else:
        quiet()
    try:
        required(run(command, env))
        card = http('/v1/models')['data'][0]
        if card.get('max_model_len') != values['context'] or card.get('root') != target.name:
            raise RuntimeError('inferd 启动后报告的模型或上下文与配置不符')
        monitor = http('/_inferd_panel/live')
        if not monitor['online'] or (env['INFERD_PANEL_PREFILL'] == '1' and not monitor.get('native_prefill')):
            raise RuntimeError('实时监控未连接到引擎')
        if (command[0].parent / 'frontend' / 'vision_feature_cache.py').is_file():
            vision = monitor.get('vision_cache') or {}
            if (vision.get('capacity_bytes') != values['visionCacheMiB'] << 20
                    or vision.get('policy') != values['visionCachePolicy']):
                raise RuntimeError('inferd 未应用预期的视觉缓存设置')
    except Exception as error:
        if online and previous:
            try:
                restore, restore_env, _ = startup(DEFAULT | previous, original=True)
                required(run(restore, restore_env))
            except Exception as failure:
                raise RuntimeError(f'{error}\n恢复上一次服务也失败：{failure}') from error
        raise
    atomic_json(APPLIED, values)
    atomic_json(SETTINGS, values)
    return f'inferd 已启动 · {target.name} · {values["context"]:,} token'


def main(action):
    STATE.mkdir(parents=True, mode=0o700, exist_ok=True)
    if action == 'state':
        return state()
    if action == 'preview':
        command, env, target = startup(validate(json.load(sys.stdin)))
        draft = env['DRAFT'] or '直接解码'
        if env['MTP'] == '1':
            count = env.get('MTP_K') or os.environ.get('MTP_K') or '3'
            draft = f'内置 MTP · 每轮 {count} 个草稿'
        if (command[0].parent / 'frontend' / 'vision_feature_cache.py').is_file():
            mib = int(env['INFERD_VISION_FEATURE_CACHE_MIB'])
            policy = env['INFERD_VISION_FEATURE_CACHE_POLICY'].upper()
            vision = f'{mib} MiB · {policy}' if mib else '关闭'
        else:
            vision = '当前运行器未安装视觉缓存'
        return {'message': f'{target.name}\n{draft}\n'
                           f'{command[2]} 路 · {int(command[-1]):,} token · KV {command[4]} GiB\n'
                           f'单次请求最多 {env["INFERD_IMAGE_MAX_COUNT"]} 张图\n视觉缓存：{vision}'}
    values = validate(json.load(sys.stdin)) if action in {'apply', 'wait-and-apply', 'force-apply'} else None
    deadline = time.monotonic() + 3600
    while True:
        with (STATE / 'control.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                if values is not None:
                    return {'message': start(values, force=action == 'force-apply')}
                if action == 'stop':
                    quiet()
                    try:
                        required(run([LAUNCHER, 'stop']))
                    except Exception:
                        if probe('/_inferd_panel/live'):
                            http('/_inferd_panel/resume', post=True)
                        raise
                    return {'message': 'inferd 已停止，模型已卸载'}
                if action == 'sync':
                    return {'message': sync_zcode()}
                raise ValueError('未知操作')
            except Busy:
                if action != 'wait-and-apply' or time.monotonic() >= deadline:
                    raise
        time.sleep(5)


if __name__ == '__main__':
    try:
        print(json.dumps(main(sys.argv[1]), ensure_ascii=False))
    except (OSError, ValueError, RuntimeError, Busy, KeyError, StopIteration, subprocess.SubprocessError) as error:
        print(json.dumps({'error': str(error) or type(error).__name__}, ensure_ascii=False))
        sys.exit(1)
