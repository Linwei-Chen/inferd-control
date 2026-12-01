"""在用户会话中管理本机 inferd 服务和对应的 Zcode 模型。"""

import copy
from contextlib import contextmanager, nullcontext, suppress
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import time
from uuid import uuid4
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent
HOME = Path.home()
STATE = HOME / 'Library/Application Support/InferdMenu'
SETTINGS, APPLIED = STATE / 'settings.json', STATE / 'applied.json'
LEGACY_RUNNER = HOME / '.local/opt/inferd-0.4.5/run.sh'
LEGACY_PANEL = HOME / '.local/opt/inferd-0.4.5-panel/run.sh'
CURRENT_RUNNER = HOME / '.local/opt/inferd-0.5.1/run.sh'
CURRENT_PANEL = HOME / '.local/opt/inferd-0.5.1-panel/run.sh'
CURRENT_QSA_PANEL = HOME / '.local/opt/inferd-0.5.1-panel-qsa/run.sh'
RUNNER_053 = HOME / '.local/opt/inferd-0.5.3/run.sh'
PANEL_053 = HOME / '.local/opt/inferd-0.5.3-panel/run.sh'
RUNNER_055 = HOME / '.local/opt/inferd-0.5.5/run.sh'
PANEL_055 = HOME / '.local/opt/inferd-0.5.5-panel/run.sh'
RUNNER_056 = HOME / '.local/opt/inferd-0.5.6/run.sh'
PANEL_056 = HOME / '.local/opt/inferd-0.5.6-panel/run.sh'
RUNNER, PREFILL_RUNNER = ((CURRENT_RUNNER, CURRENT_PANEL) if CURRENT_RUNNER.is_file()
                          else (LEGACY_RUNNER, LEGACY_PANEL))
LAUNCHER = next((path for path in (RUNNER_056, RUNNER_055, RUNNER_053) if path.is_file()), RUNNER)
PROVIDER = HOME / '.zcode/v2/provider_config.json'
PRIMARY = 8300
FLASH = 'Qwen3.8-Flash-Next-oQ4e-mtp'
DEFAULT = {'model': '27b', 'draftMode': 'auto', 'draftPath': '', 'mtpDrafts': None, 'agents': 4,
           'context': 32768, 'kv': 4, 'elasticKV': False, 'kvShared': None, 'kvMinimum': None, 'kvMaximum': None,
           'snapshots': 8, 'step': 2048, 'qsaBudget': None,
           'preset': None, 'prefillStep': None, 'prefillPrio': None,
           'kvPrecision': '8-bit', 'qa8': 'auto', 'pf8': 'auto', 'spillPath': '', 'spillGiB': 64,
           'persist': True, 'temperature': '', 'topP': '', 'topK': '', 'thinking': 'auto',
           'imageMaxCount': 16, 'visionCacheMiB': 256, 'visionCachePolicy': 'lru'}


class Busy(Exception):
    pass


def atomic_json(path, obj, mode=0o600):
    temp = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as fd:
            temp = Path(fd.name)
            json.dump(obj, fd, ensure_ascii=False, indent=2)
            fd.write('\n')
            fd.flush()
            os.fsync(fd.fileno())
        temp.chmod(mode)
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def load(path, default):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


def base_url(port):
    return f'http://127.0.0.1:{port}'


def read_port(value):
    value = str(value)
    if not re.fullmatch(r'[0-9]{1,5}', value) or not 1024 <= int(value) <= 65535:
        raise ValueError('端口须为 1024–65535 的整数')
    return int(value)


def profiles():
    current = load(STATE / 'profiles.json', None)
    if current is not None:
        return current
    entries = {str(PRIMARY): {'settings': load(SETTINGS, {}), 'applied': load(APPLIED, None)}}
    for path in (STATE / 'instances').glob('*.json'):
        if re.fullmatch(r'[1-9][0-9]{3,4}', path.stem) and 1024 <= int(path.stem) <= 65535:
            entry = load(path, None)
            if entry is not None and path.stem != str(PRIMARY):
                entries[path.stem] = entry
    return {'ports': entries, 'shared': load(STATE / 'kv-shared.json', None)}


def profile_ports(current=None):
    return sorted(map(int, (profiles() if current is None else current)['ports']))


def profile_state(port, current=None):
    current = profiles() if current is None else current
    entry = current['ports'].get(str(port))
    if entry is None:
        raise ValueError(f'实例 {port} 不存在')
    applied = entry.get('applied')
    return {'settings': DEFAULT | entry['settings'] | {'kvShared': current['shared']},
            'applied': None if applied is None else DEFAULT | applied}


def save_profile(port, settings, applied):
    current = profiles()
    if settings.get('elasticKV'):
        current['shared'], _, _ = elastic_limits(settings, current['shared'])
    settings = {key: value for key, value in settings.items() if key != 'kvShared'}
    current['ports'][str(port)] = {'settings': settings, 'applied': applied}
    atomic_json(STATE / 'profiles.json', current)


def http(path, post=False, timeout=4, *, port=PRIMARY, headers=None):
    request = Request(base_url(port) + path, data=b'' if post else None, headers=headers or {})
    with urlopen(request, timeout=timeout) as reply:
        return json.load(reply)


def probe(path, *, port=PRIMARY):
    try:
        return http(path, timeout=2, port=port)
    except (OSError, ValueError):
        return None


def listening(port):
    with socket.socket() as connection:
        connection.settimeout(0.2)
        return connection.connect_ex(('127.0.0.1', port)) == 0


def run(argv, extra=None, timeout=530):
    env = {**os.environ, 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin',
           'INFERD_MODELS': os.environ.get('INFERD_MODELS', str(HOME / 'models')), 'INFERD_HOST': '127.0.0.1',
           'INFERD_LOGS': str(HOME / 'inference/logs')}
    # 这些控制台设置不继承登录环境中的覆盖值。
    for key in ('QSA_INDEXER_BUDGET', 'PREFILL_PRIO', 'ELASTIC_KV', 'KV_SHARED_GIB', 'KV_MIN_GIB', 'KV_MAX_GIB'):
        env.pop(key, None)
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
    if values['kvPrecision'] not in ('8-bit', 'bf16'):
        raise ValueError('KV 缓存精度须为 8-bit 或 BF16')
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
    if values['preset'] not in (None, 'exact', 'fast', 'legacy'):
        raise ValueError('推理预设须为按模型、exact、fast 或 legacy')
    for key, low, high in (('prefillStep', 256, 8192), ('prefillPrio', 0, 64)):
        value = values[key]
        if value is not None and (type(value) is not int or not low <= value <= high):
            raise ValueError(f'{key} 的可用范围为 {low}–{high}，也可使用自动')
    budget = values['qsaBudget']
    if budget is not None and (type(budget) is not int or budget not in (2048, 4096, 8192)):
        raise ValueError('QSA 注意力预算须为 2048、4096、8192 或按模型')
    if type(values['persist']) is not bool:
        raise ValueError('SSD 重启恢复选项无效')
    if type(values['elasticKV']) is not bool:
        raise ValueError('共享 KV 开关无效')
    for key, label, lower in (('kvShared', '整机共享总额', 1), ('kvMinimum', '实例最低保留量', 0),
                              ('kvMaximum', '实例上限', 1)):
        value = values[key]
        if value is not None and (type(value) is not int or not lower <= value <= 1024):
            raise ValueError(f'共享 KV 的{label}须为 {lower}–1024 GiB')
    return values


def elastic_limits(values, saved_total=None):
    shared = values.get('kvShared') or saved_total or profiles()['shared'] or values['kv']
    minimum = values.get('kvMinimum')
    if minimum is None:
        minimum = min(2, shared)
    maximum = values.get('kvMaximum')
    if minimum > shared or (maximum is not None and not minimum <= maximum <= shared):
        raise ValueError('共享 KV 的最低保留须不超过实例上限和整机总额')
    return shared, minimum, maximum


def elastic_lease_matches(memory, shared, minimum, maximum):
    lease = memory.get('lease') or {}
    extent = lease.get('extent_gib') or 0
    actual_minimum = lease.get('min_gib')
    # Metal 按整块分配，实例的实际保留量和上限会取整。全机预算仍须精确匹配。
    target_minimum = extent if minimum == 0 else minimum
    minimum_tolerance = 0.001 if minimum == 0 else extent + 0.001
    return (memory.get('elastic') is True and extent > 0
            and (lease.get('shared') or {}).get('budget_gib') == shared
            and actual_minimum is not None and abs(actual_minimum - target_minimum) <= minimum_tolerance
            and abs(lease.get('max_gib', 0) - (maximum or shared)) <= extent + 0.001)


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
    # 当前 Flash-Next 专家内核采用 4/8-bit 和 64 的倍数组大小。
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
            raise ValueError(f'这份模型的专家权重是 {bits}-bit。Flash-Next 专家层仅支持 4-bit 和 8-bit。')
        if isinstance(group, int) and (group < 64 or group % 64):
            raise ValueError(f'这份模型的专家量化组为 {group}。inferd 要求它是 64 的倍数。')


def spill_directory(values, port):
    if not values['spillPath']:
        return None
    directory = Path(values['spillPath']).expanduser().resolve()
    if not directory.is_dir() or not os.access(directory, os.W_OK):
        raise ValueError('请选择已挂载且可写的 SSD 目录')
    return directory if port == PRIMARY else (directory / f'inferd-{port}').resolve()


def launch_paths(version=None):
    """只有新版监控构建已准备好时，才把新版作为界面默认。"""
    if version == '0.5.6' or (version is None and RUNNER_056.is_file() and PANEL_056.is_file()):
        return RUNNER_056, PANEL_056, '0.5.6'
    if version == '0.5.5' or (version is None and RUNNER_055.is_file() and PANEL_055.is_file()):
        return RUNNER_055, PANEL_055, '0.5.5'
    if version == '0.5.3' or (version is None and RUNNER_053.is_file() and PANEL_053.is_file()):
        return RUNNER_053, PANEL_053, '0.5.3'
    if version == '0.4.5':
        return LEGACY_RUNNER, LEGACY_PANEL, '0.4.5'
    runner, panel = (CURRENT_RUNNER, CURRENT_PANEL) if version == '0.5.1' else (RUNNER, PREFILL_RUNNER)
    if runner == CURRENT_RUNNER:
        return runner, CURRENT_QSA_PANEL if CURRENT_QSA_PANEL.is_file() else panel, '0.5.1'
    return runner, panel, '0.4.5'


def qsa_budget_limit(panel=None):
    if panel is None:
        _, panel, _ = launch_paths()
    if not panel.is_file():
        return 0
    if (panel.parent / 'build/QSA-BUDGET-8192').is_file():
        return 8192
    return 4096 if panel == CURRENT_QSA_PANEL else 0


def flash_checkpoint(model, config):
    return (model in ('flash-next', FLASH)
            or str(config.get('text_config', config).get('model_type', '')).startswith('qwen4_exp'))


def glm_startup(values, runner, engine_version, model, config, port):
    if engine_version != '0.5.6':
        raise ValueError('控制台的 GLM-5.3-Flash 支持需要 inferd 0.5.6')
    if values['draftMode'] not in ('auto', 'off') or values.get('elasticKV') or values['spillPath']:
        raise ValueError('GLM 使用独立缓存。请选择自动或关闭投机解码，关闭共享 KV 和 SSD 缓存')
    context_limit = config.get('text_config', config).get('max_position_embeddings')
    if isinstance(context_limit, int) and values['context'] > context_limit:
        raise ValueError('设置超过 GLM 权重的上下文上限')
    command = [runner, 'start', '--model', model, '--port', port, '--spill', 'off',
               '--draft', 'none', '--agents', values['agents'], '--context', values['context']]
    env = {'PY': str(ROOT / 'python-launcher.sh'), 'INFERD_VENV': str(HOME / '.venvs/inferd-0.5.6'),
           'INFERD_PANEL_ENGINE_VERSION': engine_version, 'INFERD_PANEL_ENGINE_KIND': 'glm5f',
           'INFERD_PANEL_PREFILL': '0', 'INFERD_OVER_BUDGET': '0',
           'INFERD_PANEL_DEFAULTS': json.dumps(request_defaults(values)), 'DRAFT': '', 'SPILL_DIR': ''}
    preview = run(command + ['--dry-run'], env, timeout=30)
    engine = next((line for line in required(preview).splitlines() if line.startswith('engine    ')), '')
    if './build/glm5f_server' not in shlex.split(engine):
        raise ValueError('inferd 启动器未识别这份 GLM 权重')
    return command, env, model


def startup(values, original=False, *, port=PRIMARY, version=None):
    runner, panel, engine_version = launch_paths(version)
    modern = engine_version != '0.4.5'
    if not runner.is_file():
        raise ValueError('请先按 README 安装受支持的 inferd 版本')
    model = values['model']
    input_config = {}
    if model not in {'flash-next', '27b', '27b-8bit'}:
        model = str(Path(model).expanduser().resolve())
        config_path = Path(model) / 'config.json'
        if not config_path.is_file():
            raise ValueError('模型目录缺少 config.json')
        input_config = load(config_path, {})
    if input_config.get('model_type') == 'glm5_next':
        return glm_startup(values, runner, engine_version, Path(model), input_config, port)
    elastic = values.get('elasticKV', False)
    if elastic and engine_version != '0.5.6':
        raise ValueError('共享 KV 需要 inferd 0.5.6 及配套控制台引擎')
    shared, minimum, maximum = elastic_limits(values) if elastic else (None, values['kv'], None)
    budget = values.get('qsaBudget')
    if budget is not None:
        limit = qsa_budget_limit(panel)
        if not limit:
            raise ValueError('调整 QSA 注意力预算需先安装支持 QSA 设置的 inferd 引擎')
        if budget > limit:
            raise ValueError('请重新编译支持 8192 档的 inferd 引擎后再应用')
    draft = values['draftMode']
    options = [runner, 'start', '--model', model, '--port', port, '--spill', 'off', '--dry-run']
    preview_env = None
    if modern:
        flash_default = flash_checkpoint(Path(model).name, input_config) and not original
        preset = values['preset'] or ('exact' if flash_default else 'legacy')
        flash_exact = flash_default and preset == 'exact'
        prefill_step = values['prefillStep'] or (8192 if flash_exact else values['step'])
        prefill_prio = values['prefillPrio']
        if prefill_prio is None and flash_exact:
            prefill_prio = 0
        options += ['--agents', values['agents'], '--context', values['context'], '--snapshots', values['snapshots']]
        if elastic:
            options += ['--kv-min', minimum, '--kv-shared', shared]
            if maximum is not None:
                options += ['--kv-max', maximum]
        else:
            options += ['--kv', minimum]
        preview_env = {'INFERD_PRESET': preset, 'KV8': str(int(values['kvPrecision'] == '8-bit')),
                       'PREFILL_STEP': str(prefill_step)}
    if draft == 'off' or draft == 'mtp':
        options += ['--draft', 'none']
    if draft == 'dflash':
        path = Path(values['draftPath']).expanduser().resolve()
        if not (path / 'config.json').is_file():
            raise ValueError('请选择完整的 DFlash 草稿权重目录')
        options += ['--draft', str(path)]
    result = run(options, preview_env, timeout=30) if modern else run(options, timeout=30)
    preview = required(result)
    if 'warning (dry run)' in result.stderr:
        raise ValueError(result.stderr.strip())
    model_path = Path(next(line[10:].strip() for line in preview.splitlines() if line.startswith('model     ')))
    engine = next(line for line in preview.splitlines() if line.startswith('engine    '))
    if modern and './build/inferd' not in shlex.split(engine):
        raise ValueError('这个模型使用独立引擎，请用 inferd 的 run.sh 启动')
    env_fields = dict(part.split('=', 1) for part in shlex.split(engine) if part.startswith(('DRAFT=', 'MTP=')))
    model_config = load(model_path / 'config.json', {})
    language = model_config.get('text_config', model_config)
    is_flash = flash_checkpoint(model_path.name, model_config)
    if elastic and not str(language.get('model_type', '')).startswith(('qwen3_5', 'qwen3_6', 'qwen3_8', 'qwen4_exp')):
        raise ValueError('此版本的共享 KV 适用于 Qwen3.5／3.6／3.8（含 Flash-Next）')
    if budget is not None and (not str(language.get('model_type', '')).startswith('qwen4_exp')
                               or language.get('indexer_compress_ratio') != 4
                               or not language.get('indexer_head_dim')):
        raise ValueError('QSA 注意力预算仅适用于使用 4-token 索引块的 Flash-Next')
    if is_flash:
        validate_flash_experts(model_path, model_config)
    if draft == 'mtp':
        if not str(language.get('model_type', '')).startswith('qwen4_exp'):
            if not original:
                raise ValueError('inferd 对这类模型不加载内置 MTP。Qwen 27B 可选外置 DFlash2 或关闭投机。')
            # 较早的控制台可保存这个无效选项。恢复时按实际旧路径关闭投机。
            draft = 'off'
        elif not language.get('mtp_num_hidden_layers'):
            raise ValueError('这份权重没有可识别的 MTP 头')
    if draft == 'dflash' and is_flash:
        raise ValueError('inferd 的 Flash-Next 路径使用 MTP')
    if is_flash and values['spillPath']:
        raise ValueError('Flash-Next 的 inferd 路径没有 SSD 前缀恢复')
    max_context = language.get('max_position_embeddings')
    if isinstance(max_context, int) and values['context'] > max_context:
        raise ValueError(f'所选权重的上下文上限为 {max_context:,} tokens')
    spill = spill_directory(values, port)
    is_gemma = any(str(config.get('model_type', '')).startswith('gemma4')
                   for config in (model_config, language))
    kv8 = values['kvPrecision'] == '8-bit' and not is_gemma
    env = {'PY': str(ROOT / 'python-launcher.sh'), 'MODEL': str(model_path),
           'MTP': '1' if draft == 'mtp' or (draft == 'auto' and is_flash) else '0',
           'DRAFT': env_fields.get('DRAFT', ''), 'SPILL_DIR': str(spill) if spill else '',
           'SPILL_GIB': str(values['spillGiB']), 'SPILL_PERSIST': str(int(values['persist'])),
           'KV8': str(int(kv8)), 'KV4': '0',
           'INFERD_STRICT_MODEL': '1', 'INFERD_PANEL_DEFAULTS': json.dumps(request_defaults(values)),
           'VISION': '1', 'INFERD_IMAGE_MAX_COUNT': str(values['imageMaxCount']),
           'INFERD_VISION_FEATURE_CACHE_MIB': str(values['visionCacheMiB']),
           'INFERD_VISION_FEATURE_CACHE_POLICY': values['visionCachePolicy']}
    for field in ('qa8', 'pf8'):
        if values[field] != 'auto':
            env[field.upper()] = str(int(values[field] == 'on'))
    if env['MTP'] == '1' and values.get('mtpDrafts') is not None:
        env['MTP_K'] = str(values['mtpDrafts'])
    if modern:
        env['INFERD_PRESET'] = preset
        env['PREFILL_STEP'] = str(prefill_step)
        if prefill_prio is not None:
            env['PREFILL_PRIO'] = str(prefill_prio)
        if is_flash and preset == 'exact':
            env['ATTN_IQ'] = '0'
    if budget is not None:
        env['QSA_INDEXER_BUDGET'] = str(budget)
    env['INFERD_PANEL_ENGINE_VERSION'] = engine_version
    version_venv = HOME / f'.venvs/inferd-{engine_version}'
    if engine_version in ('0.5.5', '0.5.6') and (version_venv / 'bin/python').is_file():
        env['INFERD_VENV'] = str(version_venv)
    if elastic:
        env.update(ELASTIC_KV='1', KV_SHARED_GIB=str(shared), KV_MIN_GIB=str(minimum))
        if maximum is not None:
            env['KV_MAX_GIB'] = str(maximum)
    native_prefill = panel.is_file() and (not original or version is not None or budget is not None)
    env['INFERD_PANEL_PREFILL'] = str(int(native_prefill))
    command = [panel if native_prefill else runner, port, values['agents'], values['step'], minimum,
               values['snapshots'], values['context']]
    return command, env, model_path


def running(port):
    return run([LAUNCHER, 'status', port], timeout=6).returncode == 0


def stale_frontend(port, *, force=False):
    """确认监听者是启动器登记的前端，且该端口的原生引擎已退出。"""
    result = run([LAUNCHER, 'status', port], timeout=6)
    if (result.returncode != 3 or not re.search(r'^front end [1-9][0-9]*(?:\s|$)', result.stdout, re.M)
            or not re.search(r'^inferd    not running$', result.stdout, re.M)
            or re.search(r'^other\s', result.stdout, re.M)):
        return False
    panel = probe('/_inferd_panel/live', port=port)
    if panel and panel.get('online'):
        return False
    if panel and not force and (panel.get('active_http') or panel.get('requests')):
        raise Busy(f'端口 {port} 的前端还有请求，请等请求退出再恢复')
    return True


def release_drain(port, headers):
    with suppress(OSError, ValueError):
        http('/_inferd_panel/resume', post=True, timeout=2, port=port, headers=headers)


@contextmanager
def quiet(port):
    if not probe('/health', port=port):
        raise Busy(f'端口 {port} 的进程仍在启动或尚未就绪')
    headers = {'X-Inferd-Drain-ID': uuid4().hex}
    acquired = False
    try:
        http('/_inferd_panel/drain', post=True, port=port, headers=headers)
        acquired = True
    except HTTPError as error:
        if error.code == 409:
            raise Busy(f'端口 {port} 仍有 Agent 请求，请等空闲') from None
        if error.code != 404:
            release_drain(port, headers)
            raise
    except (OSError, ValueError):
        # 响应未送达时，后端仍可能已经执行了排空。
        release_drain(port, headers)
        raise
    if not acquired:
        # 旧版前端没有排空接口时，连续观察该端口的活动请求。
        for _ in range(3):
            cache = probe('/v1/cache', port=port)
            if cache is None or cache.get('running') or cache.get('waiting'):
                raise Busy(f'端口 {port} 仍有 Agent 请求，请等空闲')
            time.sleep(1)
    try:
        yield
    finally:
        if acquired:
            release_drain(port, headers)


def sync_zcode(port=PRIMARY):
    if not running(port):
        raise ValueError(f'端口 {port} 的 inferd 未运行')
    cards = http('/v1/models', port=port)['data']
    if not cards:
        raise ValueError('inferd 没有报告已加载的模型')
    official_id = cards[0]['id']
    if not PROVIDER.exists():
        raise ValueError('请先在 Zcode 创建 inferd-local 供应商并配置一个模型作为模板')
    old = PROVIDER.read_bytes()
    document = json.loads(old)
    cfg = document['config']
    providers = cfg['providerConfigRules']['providerRules']
    rows = cfg['modelConfigRules']['providerModelRules']
    template = next((p for p in providers if p['providerId'] == 'inferd-local'), None)
    baseline = next((p for p in rows if p['providerId'] == 'inferd-local'), None)
    if template is None or baseline is None:
        raise ValueError('请先在 Zcode 配置 inferd-local 供应商及一个模型作为模板')

    name = 'inferd-local' if port == PRIMARY else f'inferd-local-{port}'
    provider = next((p for p in providers if p['providerId'] == name), None)
    if provider is None:
        provider = copy.deepcopy(template)
        provider['providerId'] = name
        provider['providerName'] = f'inferd 本机 · {port}'
        provider['enabled'] = True
        provider['config']['api']['baseUrl'] = f'{base_url(port)}/v1'
        provider['config']['access'] = {'type': 'api-key', 'apiKey': 'unused'}
        provider['config']['personalModelIds'] = []
        providers.append(provider)
    endpoint = urlsplit(provider['config']['api']['baseUrl'])
    if (endpoint.scheme != 'http' or endpoint.hostname not in ('localhost', '127.0.0.1')
            or endpoint.port != port or endpoint.path.rstrip('/') != '/v1'
            or endpoint.username or endpoint.query or endpoint.fragment):
        raise ValueError(f'Zcode 供应商 {name} 的地址与本机端口 {port} 不符')

    ids = provider['config']['personalModelIds']
    listed = list(dict.fromkeys(card['id'] for card in cards))
    if port != PRIMARY:
        # 旧会话仍可引用原规则，选择器只列出该端口当前能提供的模型。
        ids[:] = listed
    else:
        ids[:] = listed + [model_id for model_id in ids if model_id not in listed]
    live = probe('/_inferd_panel/live', port=port) or {}
    supports_images = live.get('supports_images')
    for card in cards:
        model_id, context = card['id'], card['max_model_len']
        existing = next((p for p in rows if p['providerId'] == name and p['modelId'] == model_id), None)
        if existing is None:
            existing = copy.deepcopy(baseline)
            existing['modelId'] = model_id
            existing['providerId'] = name
            rows.append(existing)
        properties = existing['config']['properties']
        properties['contextWindow'] = context
        if isinstance(supports_images, bool):
            properties.setdefault('inputFormat', {})['supportsImage'] = supports_images
        existing['config']['optionSpecs']['maxOutputTokens']['max'] = min(32768, context // 2)
        if live.get('engine_kind') == 'glm5f':
            existing['config']['optionSpecs']['reasoningLevel'] = {
                'values': ['low', 'high', 'xhigh'],
                'map': '{"enable_thinking": true, "reasoning_effort": reasoningLevel}',
            }

    message = f'Zcode 已同步 {official_id} · {port} · {cards[0]["max_model_len"]:,} token'
    if document == json.loads(old):
        return message
    if PROVIDER.read_bytes() != old:
        raise Busy('Zcode 正在保存设置，请再点一次同步')
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    backup = PROVIDER.with_name(PROVIDER.name + '.bak-inferd-panel-' + stamp)
    with open(backup, 'xb', opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
        f.write(old)
    if PROVIDER.read_bytes() != old:
        raise Busy('Zcode 正在保存设置，请再点一次同步')
    atomic_json(PROVIDER, document, PROVIDER.stat().st_mode & 0o777)
    return message


def state(port):
    instances = []
    current = profiles()
    for number in profile_ports(current):
        entry = profile_state(number, current)
        instances.append({'port': number, 'model': entry['settings']['model'],
                          'appliedModel': entry['applied']['model'] if entry['applied'] else None})
    budget_limit = qsa_budget_limit()
    version = launch_paths()[2]
    return {**profile_state(port, current), 'instances': instances, 'qsaEngineAvailable': budget_limit > 0,
            'qsaBudgetLimit': budget_limit, 'presetAvailable': version != '0.4.5', 'elasticKVAvailable': version == '0.5.6'}


def model_weights_size(target, draft):
    paths = [target, Path(draft)] if draft else [target]
    return sum(shard.stat().st_size for path in paths for shard in path.glob('*.safetensors'))


def glm_memory_estimate(target, values):
    # 0.5.6 的 glm5f_server 使用固定槽位。计算每个槽的 MLA 缓存和 KDA 状态，
    # 再加权重文件大小与官方 run.sh 采用的近似 scratch 成本。
    config = load(target / 'config.json', {})
    text = config.get('text_config', config)
    linear = text.get('linear_attn_config') or {}
    kda = len(linear.get('kda_layers', []))
    mla = len(linear.get('full_attn_layers', []))
    heads, dimension = linear.get('num_heads', 64), linear.get('head_dim', 128)
    slots = 3 * values['agents'] // 2
    context = (values['context'] + 255) // 256 * 256
    kda_bytes = 2 * kda * heads * (128 * 128 * 4 + 3 * 3 * dimension * 2)
    mla_bytes = mla * context * (512 * 2 + 128 * 2 * 2 + 128 * 2 // 4)
    return model_weights_size(target, '') + slots * (kda_bytes + mla_bytes) + int((6 + .02 * values['agents']) * 2**30)


def sysctl_number(name):
    return int(required(run(['/usr/sbin/sysctl', '-n', name], timeout=3)).strip())


def metal_budget():
    reported = int(os.environ.get('INFERD_CONTROL_METAL_BYTES', '0'))
    if reported > 0:
        return reported
    wired = sysctl_number('iogpu.wired_limit_mb')
    return wired * 2**20 if wired else sysctl_number('hw.memsize') - 32 * 2**30


def change_gpu_limit(mib):
    if mib not in (0, 245760):
        raise ValueError('GPU 上限选项无效')
    if mib and sysctl_number('hw.memsize') != 256 * 2**30:
        raise ValueError('240 GiB 档面向 256 GB Mac')
    if sysctl_number('iogpu.wired_limit_mb') != mib:
        script = f'do shell script "/usr/sbin/sysctl -w iogpu.wired_limit_mb={mib}" with administrator privileges'
        required(run(['/usr/bin/osascript', '-e', script], timeout=120))
    if sysctl_number('iogpu.wired_limit_mb') != mib:
        raise RuntimeError('macOS 未应用请求的 GPU 上限')
    return {'message': '已设置整机 GPU 上限为 ' + ('240 GiB' if mib else '系统自动')}


def engine_status(port):
    return run([LAUNCHER, 'status', port], timeout=6).stdout


def process_footprint(pid, port):
    memory = run(['/usr/bin/footprint', '-p', pid, '-f', 'bytes', '--noCategories'], timeout=8)
    footprint = re.search(r'^\s*phys_footprint:\s*([\d,]+)(?:\s+B)?\s*$', memory.stdout, re.M)
    if not footprint:
        raise ValueError(f'暂无法取得端口 {port} 的进程内存用量，请稍后重试')
    return int(footprint[1].replace(',', ''))


def native_footprint(port, status):
    engine = re.search(r'^inferd\s+([1-9][0-9]*)\s+\(', status, re.M)
    return process_footprint(engine[1], port) if engine else 0


def check_metal_headroom(estimate, port, label):
    budget = metal_budget()
    used = sum(native_footprint(other, engine_status(other)) for other in profile_ports() if other != port)
    if estimate + used > budget:
        raise ValueError(f'{label}预计需 {estimate / 2**30:.1f} GiB，其他 Inferd 引擎占 {used / 2**30:.1f} GiB，'
                         f'Metal 预算为 {budget / 2**30:.1f} GiB。请减少并发或上下文，或先卸载其他模型。')


def system_headroom():
    stats = required(run(['/usr/bin/vm_stat'], timeout=3))
    page_size = re.search(r'page size of (\d+) bytes', stats)
    pages = {field: int(value) for field, value in re.findall(r'^([\w -]+):\s+(\d+)\.', stats, re.M)}
    if not page_size or 'Pages free' not in pages:
        raise RuntimeError('无法读取系统可用内存，请稍后重试')
    # 活动和已锁页不可当作余量。只把空闲、推测读取和可能回收的非活动文件页计入。
    available = (pages['Pages free'] + pages.get('Pages speculative', 0)
                 + min(pages.get('Pages inactive', 0), pages.get('File-backed pages', 0)))
    return available * int(page_size[1])


def verify_glm_allocation(started, port):
    report = re.search(r'^glm5f_server: loaded .*?; ([\d.]+) GiB allocated \(budget ([\d.]+)\)', started, re.M)
    if not report:
        raise RuntimeError('GLM 引擎未报告实际分配与 Metal 预算')
    allocated, budget = map(float, report.groups())
    warm = re.search(r'^glm5f_server: step scratch pre-sized: .*?; ([\d.]+) GiB allocated$', started, re.M)
    if warm:
        allocated = max(allocated, float(warm[1]))
    if allocated > budget:
        raise RuntimeError(f'GLM 实际分配 {allocated:.1f} GiB，超过引擎报告的 {budget:.1f} GiB Metal 预算')
    actual = native_footprint(port, engine_status(port))
    if not actual:
        raise RuntimeError('无法核对 GLM 引擎预热后的内存占用')
    check_metal_headroom(max(actual, int(allocated * 2**30)), port, 'GLM 实际')


def start_memory_check(target, env, values, port, previous=None):
    if env.get('INFERD_PANEL_ENGINE_KIND') == 'glm5f':
        estimate = glm_memory_estimate(target, values)
        check_metal_headroom(estimate, port, 'GLM ')
        available = system_headroom()
        if previous is not None:
            status = engine_status(port)
            available += native_footprint(port, status)
            frontend = re.search(r'^front end\s+([1-9][0-9]*)\s+\(', status, re.M)
            if frontend:
                available += process_footprint(frontend[1], port)
        if estimate > available:
            raise ValueError(f'GLM 预计需 {estimate / 2**30:.1f} GiB，系统估算可回收或可用 '
                             f'{available / 2**30:.1f} GiB。请释放其他应用的内存。')
        return
    if not any(running(other) for other in profile_ports() if other != port):
        return
    weights = model_weights_size(target, env['DRAFT'])
    if not weights:
        return
    estimate = weights + (int(env.get('KV_MIN_GIB', values['kv'])) << 30) + (values['visionCacheMiB'] << 20)
    if any(other != port and (probe('/_inferd_panel/live', port=other) or {}).get('engine_kind') == 'glm5f'
           for other in profile_ports()):
        check_metal_headroom(estimate, port, '该模型')
    if previous:
        try:
            _, current_env, current_path = startup(previous, port=port)
            previous_kv = int(current_env.get('KV_MIN_GIB', previous['kv']))
            estimate -= model_weights_size(current_path, current_env['DRAFT']) + (previous_kv << 30)
        except (OSError, ValueError, RuntimeError, StopIteration, subprocess.SubprocessError):
            pass
    try:
        memory = run(['/usr/sbin/sysctl', '-n', 'hw.memsize'], timeout=3)
        pressure = run(['/usr/bin/memory_pressure', '-Q'], timeout=3)
        percent = re.search(r'System-wide memory free percentage:\s*(\d+)%', pressure.stdout)
        available = int(memory.stdout.strip()) * int(percent[1]) // 100 if percent else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return
    if available is not None and estimate > available:
        raise ValueError(f'另一个实例已在运行。预计还需要约 {estimate / 2**30:.1f} GiB 权重与缓存内存，'
                         f'系统当前估算可用 {available / 2**30:.1f} GiB。请缩小 KV 池或释放内存。')


def start(values, *, port=PRIMARY, force=False):
    command, env, target = startup(values, port=port)
    glm = env.get('INFERD_PANEL_ENGINE_KIND') == 'glm5f'
    if values.get('elasticKV'):
        shared, minimum, maximum = elastic_limits(values)
        reserved = minimum
        for other in profile_ports():
            if other == port:
                continue
            sibling = profile_state(other)['applied']
            if sibling and sibling.get('elasticKV') and running(other):
                sibling_shared, sibling_minimum, _ = elastic_limits(sibling)
                if sibling_shared != shared:
                    raise ValueError(f'端口 {other} 正使用 {sibling_shared} GiB 共享总额。调整总额前请先卸载其他共享实例。')
                reserved += sibling_minimum
        if reserved > shared:
            raise ValueError('已启动实例和本实例的最低保留量之和超过共享总额')
        values = values | {'kvShared': shared, 'kvMinimum': minimum, 'kvMaximum': maximum}
    previous = profile_state(port)['applied']
    online = running(port)
    prior_monitor = probe('/_inferd_panel/live', port=port) if online else None
    restore_version = (prior_monitor.get('engine_version') or '0.4.5') if prior_monitor else None
    if not online and listening(port) and not stale_frontend(port, force=force):
        raise ValueError(f'端口 {port} 已被其他进程占用')
    start_memory_check(target, env, values, port, previous if online else None)
    if env['SPILL_DIR']:
        spill = Path(env['SPILL_DIR'])
        for other in profile_ports():
            if other == port:
                continue
            sibling = profile_state(other)['applied']
            if sibling and sibling['spillPath'] and running(other) and spill == spill_directory(sibling, other):
                raise ValueError(f'该 SSD 缓存目录已被端口 {other} 使用')
        spill.mkdir(exist_ok=True)
    if force:
        env['STOP_WAIT'] = '1'
    with quiet(port) if online and not force else nullcontext():
        try:
            started = required(run(command, env))
            if glm:
                verify_glm_allocation(started, port)
            if (not glm and values.get('qsaBudget') is not None
                    and f'inferd: QSA indexer budget: {values["qsaBudget"]} tokens (override)' not in started.splitlines()):
                raise RuntimeError('inferd 启动后报告的 QSA 预算与配置不符')
            card = http('/v1/models', port=port)['data'][0]
            if card.get('max_model_len') != values['context'] or card.get('root') != target.name:
                raise RuntimeError('inferd 启动后报告的模型或上下文与配置不符')
            monitor = http('/_inferd_panel/live', port=port)
            if (not monitor['online'] or (env['INFERD_PANEL_PREFILL'] == '1' and not monitor.get('native_prefill'))
                    or (glm and monitor.get('engine_kind') != 'glm5f')):
                raise RuntimeError('实时监控未连接到引擎')
            if values.get('elasticKV'):
                memory = http('/v1/memory', timeout=7, port=port)
                if not elastic_lease_matches(memory, shared, minimum, maximum):
                    raise RuntimeError('inferd 实际报告的共享 KV 额度与设置不符')
            if monitor.get('supports_images', True) and (command[0].parent / 'frontend' / 'vision_feature_cache.py').is_file():
                vision = monitor.get('vision_cache') or {}
                if (vision.get('capacity_bytes') != values['visionCacheMiB'] << 20
                        or vision.get('policy') != values['visionCachePolicy']):
                    raise RuntimeError('inferd 未应用预期的视觉缓存设置')
            effective_precision = '8-bit' if env.get('KV8') == '1' else 'bf16'
            applied = values | {'kvPrecision': effective_precision}
            if 'INFERD_PRESET' in env:
                applied |= {'preset': env['INFERD_PRESET'], 'prefillStep': int(env['PREFILL_STEP']),
                            'prefillPrio': int(env['PREFILL_PRIO']) if 'PREFILL_PRIO' in env else None}
            save_profile(port, values, applied)
        except Exception as error:
            try:
                if online and previous:
                    previous_engine = {'version': restore_version} if restore_version else {}
                    restore, restore_env, _ = startup(previous, original=True, port=port, **previous_engine)
                    required(run(restore, restore_env))
                else:
                    required(run([LAUNCHER, 'stop', port]))
            except Exception as failure:
                raise RuntimeError(f'{error}\n端口 {port} 的恢复操作也失败：{failure}') from error
            raise
    return f'inferd 已启动 · {target.name} · {base_url(port)}/v1'


def main(action, port=PRIMARY):
    STATE.mkdir(parents=True, mode=0o700, exist_ok=True)
    if action == 'state':
        return state(port)
    if action == 'preview':
        profile_state(port)
        values = validate(json.load(sys.stdin))
        command, env, target = startup(values, port=port)
        if env.get('INFERD_PANEL_ENGINE_KIND') == 'glm5f':
            memory = glm_memory_estimate(target, values) / 2**30
            return {'message': f'{target.name} · {base_url(port)}/v1\n'
                               f'GLM 原生引擎 · {values["agents"]} 路 · 每路 {values["context"]:,} token\n'
                               f'预计 {memory:.1f} GiB，Metal 推荐预算 {metal_budget() / 2**30:.1f} GiB\n'
                               '内存前缀缓存 · 无 MTP、DFlash、共享 KV 或 SSD 缓存'}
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
        precision = '8-bit' if env['KV8'] == '1' else 'BF16'
        if precision == 'BF16' and values['kvPrecision'] == '8-bit':
            precision += '（模型要求）'
        budget = env.get('QSA_INDEXER_BUDGET')
        qsa = f' · QSA 预算 {int(budget):,} token' if budget else ''
        if 'INFERD_PRESET' in env:
            prio = env.get('PREFILL_PRIO', '引擎默认')
            schedule = (f'预设 {env["INFERD_PRESET"]} · 基础步长 {command[3]} · '
                        f'纯读入预算 {env["PREFILL_STEP"]} · 混跑扩块门槛 {prio}\n')
        else:
            schedule = ''
        if 'ELASTIC_KV' in env:
            minimum = env['KV_MIN_GIB']
            reserve = '一个分配块' if minimum == '0' else f'{minimum} GiB'
            kv_description = f'共享 KV {env["KV_SHARED_GIB"]} GiB · 保留{reserve}'
        else:
            kv_description = f'KV {command[4]} GiB'
        return {'message': f'{target.name} · {base_url(port)}/v1\n{draft}{qsa}\n'
                           f'{command[2]} 路 · {int(command[-1]):,} token · {kv_description} · {precision}\n'
                           f'{schedule}'
                           f'单次请求最多 {env["INFERD_IMAGE_MAX_COUNT"]} 张图\n视觉缓存：{vision}'}
    values = validate(json.load(sys.stdin)) if action in {'save', 'apply', 'wait-and-apply', 'force-apply'} else None
    deadline = time.monotonic() + 3600
    while True:
        with (STATE / 'control.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                if action in ('gpu-240', 'gpu-auto'):
                    return change_gpu_limit(245760 if action == 'gpu-240' else 0)
                if action == 'add':
                    if port in profile_ports():
                        raise ValueError(f'端口 {port} 已有配置')
                    if listening(port) or running(port):
                        raise ValueError(f'端口 {port} 已被占用，请换一个端口')
                    defaults = DEFAULT | {'model': '27b', 'agents': 2, 'context': 32768, 'kv': 4, 'snapshots': 8}
                    save_profile(port, defaults, None)
                    return {'message': f'已添加实例 {port}，选择模型后即可启动'}
                profile = profile_state(port)
                if action == 'save':
                    save_profile(port, values, profile['applied'])
                    return {'message': f'已保存端口 {port} 的设置'}
                if action == 'remove':
                    if port == PRIMARY:
                        raise ValueError('默认实例 8300 始终保留')
                    if running(port) or listening(port):
                        raise Busy(f'请先停止端口 {port} 的实例')
                    current = profiles()
                    del current['ports'][str(port)]
                    atomic_json(STATE / 'profiles.json', current)
                    return {'message': f'已移除实例 {port} 的设置'}
                if values is not None:
                    return {'message': start(values, port=port, force=action == 'force-apply')}
                if action in {'stop', 'force-stop'}:
                    force = action == 'force-stop'
                    online = running(port)
                    if not online and listening(port) and not stale_frontend(port, force=force):
                        raise ValueError(f'端口 {port} 不属于控制台管理的 inferd')
                    with quiet(port) if online and not force else nullcontext():
                        required(run([LAUNCHER, 'stop', port], {'STOP_WAIT': '1'} if force else None))
                    if force and listening(port):
                        raise RuntimeError(f'端口 {port} 仍有监听进程，请核对端口占用情况')
                    return {'message': f'端口 {port} 的 inferd 已停止，模型已卸载'}
                if action == 'sync':
                    return {'message': sync_zcode(port)}
                raise ValueError('未知操作')
            except Busy:
                if action != 'wait-and-apply' or time.monotonic() >= deadline:
                    raise
        time.sleep(5)


if __name__ == '__main__':
    try:
        print(json.dumps(main(sys.argv[1], read_port(sys.argv[2]) if len(sys.argv) > 2 else PRIMARY), ensure_ascii=False))
    except (OSError, ValueError, RuntimeError, Busy, KeyError, TypeError, IndexError, StopIteration, subprocess.SubprocessError) as error:
        print(json.dumps({'error': str(error) or type(error).__name__, 'busy': isinstance(error, Busy)}, ensure_ascii=False))
        sys.exit(1)
