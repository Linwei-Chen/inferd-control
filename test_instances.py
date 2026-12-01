"""多实例管理与 Zcode 路由的回归。测试仅使用临时配置。"""

from contextlib import ExitStack
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import manage


class InstanceTests(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.state = self.root / 'settings'
        self.settings = self.state / 'settings.json'
        self.applied = self.state / 'applied.json'
        self.provider = self.root / 'provider_config.json'
        runner = self.root / 'run.sh'
        runner.touch()
        stack.enter_context(patch.multiple(manage, STATE=self.state, SETTINGS=self.settings,
                                           APPLIED=self.applied, PROVIDER=self.provider, RUNNER=runner,
                                           PREFILL_RUNNER=self.root/'no-prefill-runner',
                                           CURRENT_RUNNER=self.root/'current-run.sh',
                                           CURRENT_PANEL=self.root/'current-panel.sh',
                                           CURRENT_QSA_PANEL=self.root/'qsa-run.sh',
                                           RUNNER_053=self.root/'absent-053-run.sh', PANEL_053=self.root/'absent-053-panel.sh',
                                           RUNNER_055=self.root/'absent-055-run.sh', PANEL_055=self.root/'absent-055-panel.sh',
                                           RUNNER_056=self.root/'absent-056-run.sh', PANEL_056=self.root/'absent-056-panel.sh'))
        self.running = stack.enter_context(patch.object(manage, 'running', return_value=False))
        self.listening = stack.enter_context(patch.object(manage, 'listening', return_value=False))
        self.read = stack.enter_context(patch.object(manage, 'http'))
        self.probe = stack.enter_context(patch.object(manage, 'probe', return_value=None))

    def add(self):
        return manage.main('add', 8301)

    def save(self, port, **fields):
        with patch('sys.stdin', io.StringIO(json.dumps(fields))):
            return manage.main('save', port)

    def checkpoint(self, name):
        path = self.root / name
        path.mkdir()
        (path / 'config.json').write_text('{}')
        return path

    def glm_checkpoint(self):
        target = self.checkpoint('glm')
        manage.atomic_json(target / 'config.json', {'model_type': 'glm5_next', 'text_config': {
            'max_position_embeddings': 1048576, 'linear_attn_config': {
                'kda_layers': list(range(34)), 'full_attn_layers': list(range(34, 45))}}})
        return target

    def test_glm_routes_to_official_runner_without_qwen_settings(self):
        self.add()
        target = self.glm_checkpoint()
        runner = self.root / 'run.sh'
        values = manage.validate({'model': str(target), 'context': 20480, 'qsaBudget': 2048})
        preview = subprocess.CompletedProcess([], 0, f'model     {target}\nengine    ./build/glm5f_server\n', '')
        with patch.object(manage, 'launch_paths', return_value=(runner, None, '0.5.6')), \
             patch.object(manage, 'run', return_value=preview) as run:
            command, env, model = manage.startup(values, port=8301)
            self.assertEqual(run.call_args.args[0], command + ['--dry-run'])
            self.assertEqual(model, target)
            self.assertEqual(command, [runner, 'start', '--model', target, '--port', 8301, '--spill', 'off',
                                       '--draft', 'none', '--agents', 4, '--context', 20480])
            self.assertEqual(env['INFERD_PANEL_ENGINE_KIND'], 'glm5f')
            self.assertNotIn('QSA_INDEXER_BUDGET', env)
            self.assertNotIn('KV8', env)
            with self.assertRaisesRegex(ValueError, '关闭共享 KV'):
                manage.startup(values | {'elasticKV': True}, port=8301)
            with patch.object(manage, 'metal_budget', return_value=240 << 30), \
                 patch('sys.stdin', io.StringIO(json.dumps(values))):
                self.assertIn('Metal 推荐预算 240.0 GiB', manage.main('preview', 8301)['message'])

    def test_glm_budget_counts_other_engines_at_their_actual_footprint(self):
        self.add()
        gib = 1 << 30
        target = self.glm_checkpoint()
        values = manage.validate({'model': str(target), 'context': 20480})
        process = subprocess.CompletedProcess([], 0, 'inferd    952 (./build/inferd)\n', '')
        memory = subprocess.CompletedProcess([], 0, f'    phys_footprint: {143 * gib} B\n', '')
        with patch.object(manage, 'metal_budget', return_value=240 * gib), \
             patch.object(manage, 'glm_memory_estimate', return_value=180 * gib), \
             patch.object(manage, 'run', side_effect=[process, memory]):
            with self.assertRaisesRegex(ValueError, '143.0 GiB'):
                manage.start_memory_check(target, {'INFERD_PANEL_ENGINE_KIND': 'glm5f'}, values, 8301)

    def test_glm_start_verifies_engine_before_saving_applied_settings(self):
        self.add()
        target = self.glm_checkpoint()
        values = manage.validate({'model': str(target), 'context': 20480})
        env = {'INFERD_PANEL_ENGINE_KIND': 'glm5f', 'INFERD_PANEL_PREFILL': '0', 'SPILL_DIR': ''}
        ok = subprocess.CompletedProcess([], 0,
            'glm5f_server: loaded in 26 s; 45 layers resident; 174.0 GiB allocated (budget 240.0)\n', '')
        card = {'data': [{'root': target.name, 'max_model_len': 20480}]}
        with patch.object(manage, 'startup', return_value=([], env, target)), \
             patch.object(manage, 'start_memory_check'), patch.object(manage, 'run', return_value=ok), \
             patch.object(manage, 'engine_status'), patch.object(manage, 'native_footprint', return_value=175 << 30), \
             patch.object(manage, 'check_metal_headroom'):
            self.read.side_effect = [card, {'online': True, 'engine_kind': 'glm5f', 'supports_images': False}]
            self.assertIn(target.name, manage.start(values, port=8301))
            self.assertEqual(manage.profile_state(8301)['applied']['model'], str(target))
            self.assertEqual(manage.profile_state(8301)['applied']['kvPrecision'], 'bf16')
            self.read.side_effect = [card, {'online': True, 'engine_kind': None}]
            with self.assertRaisesRegex(RuntimeError, '实时监控'):
                manage.start(values, port=8301)

    def test_glm_checks_allocations_after_scratch_warmup_before_saving(self):
        self.add()
        target = self.glm_checkpoint()
        settings = manage.validate({'model': str(target), 'context': 20480})
        env = {'INFERD_PANEL_ENGINE_KIND': 'glm5f', 'SPILL_DIR': ''}
        start_result = subprocess.CompletedProcess([], 0,
            'glm5f_server: loaded in 26 s; 45 layers resident; 183.0 GiB allocated (budget 240.0)\n'
            'glm5f_server: step scratch pre-sized: 67.00 GiB in 1 buffers (4 warm-up steps); 250.0 GiB allocated\n', '')
        with patch.object(manage, 'startup', return_value=([target / 'run.sh'], env, target)), \
             patch.object(manage, 'start_memory_check'), patch.object(manage, 'run', return_value=start_result) as run:
            with self.assertRaisesRegex(RuntimeError, '250.0 GiB.*240.0 GiB'):
                manage.start(settings, port=8301)
        self.assertIsNone(manage.profile_state(8301)['applied'])
        self.assertEqual(run.call_args.args[0][1:], ['stop', 8301])
        self.read.assert_not_called()

    def test_glm_system_headroom_is_checked_even_without_other_profiles(self):
        target = self.glm_checkpoint()
        gib = 1 << 30
        with patch.object(manage, 'glm_memory_estimate', return_value=183 * gib), \
             patch.object(manage, 'check_metal_headroom'), patch.object(manage, 'system_headroom', return_value=100*gib):
            with self.assertRaisesRegex(ValueError, '100.0 GiB'):
                manage.start_memory_check(target, {'INFERD_PANEL_ENGINE_KIND': 'glm5f'}, manage.DEFAULT, 8300)

    def test_vm_stat_estimate_omits_wired_and_active_pages(self):
        stats = subprocess.CompletedProcess([], 0, '''Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                       100.
Pages active:                     700.
Pages inactive:                    40.
Pages speculative:                 50.
Pages wired down:                 800.
File-backed pages:                 30.
''', '')
        with patch.object(manage, 'run', return_value=stats):
            self.assertEqual(manage.system_headroom(), 180 * 16384)

    def test_gpu_setting_is_explicit_and_checks_system_readback(self):
        ok = subprocess.CompletedProcess([], 0, '', '')
        with patch.object(manage, 'sysctl_number', side_effect=[256 << 30, 0, 245760]), \
             patch.object(manage, 'run', return_value=ok) as run:
            self.assertIn('240 GiB', manage.main('gpu-240')['message'])
            self.assertIn('iogpu.wired_limit_mb=245760', run.call_args.args[0][-1])
        with patch.object(manage, 'sysctl_number', side_effect=[245760, 245760]), \
             patch.object(manage, 'run', return_value=ok):
            with self.assertRaisesRegex(RuntimeError, '未应用'):
                manage.main('gpu-auto')

    def zcode_template(self):
        provider = {'providerId': 'inferd-local', 'providerName': 'Primary', 'enabled': True,
                    'config': {'api': {'type': 'openai-chat-completions', 'baseUrl': 'http://127.0.0.1:8300/v1'},
                               'access': {'type': 'api-key', 'apiKey': 'fixture-primary-key'},
                               'personalModelIds': ['flash', 'old-alias']}}
        model = {'providerId': 'inferd-local', 'modelId': 'flash',
                 'config': {'properties': {'contextWindow': 262144, 'inputFormat': {'supportsImage': True}},
                            'optionSpecs': {'maxOutputTokens': {'max': 32768}}}}
        primary = {'config': {'providerConfigRules': {'providerRules': [provider]},
                              'modelConfigRules': {'providerModelRules': [model]}}}
        manage.atomic_json(self.provider, primary)
        return provider, model

    def test_default_instance_reads_legacy_files_and_new_settings_stay_separate(self):
        self.state.mkdir()
        manage.atomic_json(self.settings, {'model': 'flash-next', 'kv': 28})
        manage.atomic_json(self.applied, {'model': 'flash-next', 'agents': 18})
        self.add()
        before = self.settings.read_bytes()
        previous = self.applied.read_bytes()
        self.save(8301, model='/models/dense', kv=6, agents=2, kvPrecision='bf16')
        self.assertEqual(self.settings.read_bytes(), before)
        self.assertEqual(self.applied.read_bytes(), previous)
        primary = manage.main('state')
        secondary = manage.main('state', 8301)
        self.assertEqual(primary['applied']['agents'], 18)
        self.assertEqual(primary['settings']['kv'], 28)
        self.assertEqual(secondary['settings']['kv'], 6)
        self.assertEqual(primary['settings']['kvPrecision'], '8-bit')
        self.assertEqual(primary['applied']['kvPrecision'], '8-bit')
        self.assertEqual(secondary['settings']['kvPrecision'], 'bf16')
        self.assertIsNone(secondary['applied'])
        self.assertEqual([profile['port'] for profile in secondary['instances']], [8300, 8301])

    def test_duplicate_and_occupied_ports_and_default_removal(self):
        self.add()
        with self.assertRaisesRegex(ValueError, '已有配置'):
            self.add()
        self.listening.return_value = True
        with self.assertRaisesRegex(ValueError, '占用'):
            manage.main('add', 8302)
        with self.assertRaisesRegex(manage.Busy, '先停止'):
            manage.main('remove', 8301)
        self.listening.return_value = False
        manage.main('remove', 8301)
        self.assertEqual(manage.profile_ports(), [8300])
        with self.assertRaisesRegex(ValueError, '始终保留'):
            manage.main('remove', 8300)
        for port in ('65536', '0', '１２３４', '8301/../../'):
            with self.assertRaises(ValueError):
                manage.read_port(port)

    def test_second_elastic_instance_inherits_the_shared_total(self):
        self.add()
        self.save(8300, kv=28, elasticKV=True)
        self.save(8301, kv=4, elasticKV=True)
        self.assertEqual(manage.profiles()['shared'], 28)
        self.assertNotIn('kvShared', manage.profiles()['ports']['8301']['settings'])
        target = self.checkpoint('dense')
        manage.atomic_json(target / 'config.json', {'model_type': 'qwen3_8'})
        preview = subprocess.CompletedProcess([], 0, f'model     {target}\nengine    ./build/inferd MTP=0\n', '')
        runner = panel = self.root / 'run.sh'
        with patch.object(manage, 'launch_paths', return_value=(runner, panel, '0.5.6')), \
             patch.object(manage, 'run', return_value=preview) as run:
            for port, fixed in ((8300, 28), (8301, 4)):
                settings = manage.profile_state(port)['settings'] | {'model': str(target)}
                self.assertEqual(settings['kv'], fixed)
                command, env, _ = manage.startup(settings, port=port)
                self.assertEqual(command[4], 2)
                self.assertEqual(env['KV_SHARED_GIB'], '28')
                self.assertEqual(env['KV_MIN_GIB'], '2')
                self.assertNotIn('KV_MAX_GIB', env)
                self.assertIn('--kv-shared', run.call_args.args[0])
            _, env, _ = manage.startup(settings | {'elasticKV': False}, port=8301)
            self.assertNotIn('ELASTIC_KV', env)
            self.assertIn('--kv', run.call_args.args[0])

    def test_running_peer_protects_the_total_and_minimums(self):
        self.add()
        primary = manage.DEFAULT | {'elasticKV': True, 'kvShared': 28, 'kvMinimum': 22}
        manage.save_profile(8300, primary, primary)
        self.running.side_effect = lambda port: port == 8300
        with patch.object(manage, 'startup', return_value=([], {}, self.root)):
            with self.assertRaisesRegex(ValueError, '端口 8300 正使用 28 GiB'):
                manage.start(primary | {'kvShared': 24, 'kvMinimum': 2}, port=8301)
            with self.assertRaisesRegex(ValueError, '最低保留量之和'):
                manage.start(primary | {'kvMinimum': 8}, port=8301)
        with self.assertRaisesRegex(ValueError, '最低保留须不超过'):
            manage.elastic_limits(primary | {'kvMaximum': 20})

    def test_reported_lease_accepts_engine_extent_rounding(self):
        lease = {'extent_gib': 0.5078, 'min_gib': 2.031, 'max_gib': 27.93,
                 'shared': {'budget_gib': 28}}
        self.assertTrue(manage.elastic_lease_matches({'elastic': True, 'lease': lease}, 28, 2, None))
        self.assertFalse(manage.elastic_lease_matches({'elastic': True, 'lease': lease}, 29, 2, None))
        self.assertFalse(manage.elastic_lease_matches({'elastic': True, 'lease': lease}, 28, 4, None))
        self.assertFalse(manage.elastic_lease_matches({'elastic': True, 'lease': lease}, 28, 2, 12))

    def test_zero_minimum_is_saved_and_passed_to_the_engine(self):
        target = self.checkpoint('dense')
        manage.atomic_json(target / 'config.json', {'model_type': 'qwen3_8'})
        self.save(8300, model=str(target), elasticKV=True, kvShared=28, kvMinimum=0)
        settings = manage.profile_state(8300)['settings']
        self.assertEqual(settings['kvMinimum'], 0)
        self.assertEqual(manage.elastic_limits(settings), (28, 0, None))
        preview = subprocess.CompletedProcess([], 0, f'model     {target}\nengine    ./build/inferd MTP=0\n', '')
        runner = self.root / 'run.sh'
        with patch.object(manage, 'launch_paths', return_value=(runner, runner, '0.5.6')), \
             patch.object(manage, 'run', return_value=preview) as run:
            command, env, _ = manage.startup(settings)
            options = run.call_args.args[0]
            self.assertEqual(options[options.index('--kv-min') + 1], 0)
            self.assertEqual(command[4], 0)
            self.assertEqual(env['KV_MIN_GIB'], '0')
            with patch('sys.stdin', io.StringIO(json.dumps(settings))):
                self.assertIn('保留一个分配块', manage.main('preview')['message'])
        with self.assertRaisesRegex(ValueError, '0–1024'):
            self.save(8300, elasticKV=True, kvMinimum=-1)

    def test_zero_minimum_requires_one_reported_extent(self):
        lease = {'extent_gib': 0.2856, 'max_gib': 27.99, 'shared': {'budget_gib': 28}}
        for actual, accepted in ((0.286, True), (0.0, False), (0.571, False), (2.0, False), (None, False)):
            memory = {'elastic': True, 'lease': lease | {'min_gib': actual}}
            self.assertEqual(manage.elastic_lease_matches(memory, 28, 0, None), accepted)

    def test_preview_and_spill_namespace(self):
        target = self.checkpoint('dense')
        disk = self.root / 'disk'
        disk.mkdir()
        draft = manage.DEFAULT | {'model': str(target), 'spillPath': str(disk)}
        preview = subprocess.CompletedProcess([], 0, f'model     {target}\nengine    MTP=0\n', '')
        with patch.object(manage, 'run', return_value=preview) as run:
            command, env, _ = manage.startup(draft, port=8301)
        self.assertIn(8301, run.call_args.args[0])
        self.assertEqual(command[1], 8301)
        self.assertEqual(env['SPILL_DIR'], str(disk / 'inferd-8301'))
        self.assertEqual(manage.spill_directory(draft, 8300), disk)
        self.assertFalse((disk / 'inferd-8301').exists())

    def test_kv_precision_reaches_preview_and_runner(self):
        self.add()
        target = self.checkpoint('dense')
        preview = subprocess.CompletedProcess([], 0, f'model     {target}\nengine    MTP=0\n', '')
        with patch.object(manage, 'run', return_value=preview):
            for port, precision, flag, label in ((8300, '8-bit', '1', '8-bit'), (8301, 'bf16', '0', 'BF16')):
                values = manage.validate({'model': str(target), 'kvPrecision': precision})
                command, env, _ = manage.startup(values, port=port)
                self.assertEqual(command[1], port)
                self.assertEqual(env['KV8'], flag)
                self.assertEqual(env['KV4'], '0')
                with patch('sys.stdin', io.StringIO(json.dumps(values))):
                    self.assertIn(f'GiB · {label}', manage.main('preview', port)['message'])
            manage.atomic_json(target/'config.json', {'model_type': 'gemma4'})
            gemma = manage.validate({'model': str(target)})
            self.assertEqual(manage.startup(gemma)[1]['KV8'], '0')
        with self.assertRaisesRegex(ValueError, 'KV 缓存精度'):
            manage.validate({'kvPrecision': '4-bit'})

    def test_051_keeps_explicit_precision_and_selects_native_observer(self):
        target = self.checkpoint('dense')
        runner, panel = manage.RUNNER, self.root / 'panel.sh'
        panel.touch()
        preview = subprocess.CompletedProcess([], 0, f'model     {target}\nengine    ./build/inferd MTP=0\n', '')
        values = manage.validate({'model': str(target), 'kvPrecision': '8-bit', 'step': 4096})
        with patch.multiple(manage, CURRENT_RUNNER=runner, PREFILL_RUNNER=panel), \
             patch.object(manage, 'run', return_value=preview) as run:
            command, env, _ = manage.startup(values, port=8301)
        self.assertEqual(command[0], panel)
        self.assertIn('--context', run.call_args.args[0])
        self.assertEqual({key: env[key] for key in ('KV8', 'PREFILL_STEP', 'INFERD_PANEL_ENGINE_VERSION',
                                                    'INFERD_PANEL_PREFILL')},
                         {'KV8': '1', 'PREFILL_STEP': '4096', 'INFERD_PANEL_ENGINE_VERSION': '0.5.1',
                          'INFERD_PANEL_PREFILL': '1'})
        self.assertEqual(env['INFERD_PRESET'], 'legacy')
        self.assertNotIn('PREFILL_PRIO', env)

    def test_flash_schedule_defaults_and_explicit_overrides(self):
        flash = self.checkpoint('renamed-flash')
        manage.atomic_json(flash / 'config.json', {'text_config': {'model_type': 'qwen4_exp_text'}})
        preview = subprocess.CompletedProcess([], 0, f'model     {flash}\nengine    ./build/inferd MTP=1\n', '')
        knobs = ('INFERD_PRESET', 'KV8', 'PREFILL_STEP', 'PREFILL_PRIO', 'ATTN_IQ')
        with patch.object(manage, 'CURRENT_RUNNER', manage.RUNNER), \
             patch.object(manage, 'run', return_value=preview) as run:
            for model in ('flash-next', str(flash)):
                values = manage.validate({'model': model})
                command, env, _ = manage.startup(values)
                self.assertEqual(command[3], 2048)
                self.assertEqual(tuple(env[key] for key in knobs), ('exact', '1', '8192', '0', '0'))
                self.assertEqual(run.call_args.args[1]['INFERD_PRESET'], 'exact')
                self.assertNotIn('QSA_INDEXER_BUDGET', env)
            custom = values | {'preset': 'fast', 'kvPrecision': 'bf16', 'prefillStep': 4096, 'prefillPrio': 4}
            _, env, _ = manage.startup(custom)
            self.assertEqual(tuple(env.get(key) for key in knobs), ('fast', '0', '4096', '4', None))
            _, env, _ = manage.startup(values, original=True)
            self.assertEqual(tuple(env.get(key) for key in knobs), ('legacy', '1', '2048', None, None))
            _, env, _ = manage.startup(values | {'preset': 'exact', 'prefillStep': 8192, 'prefillPrio': 0},
                                       original=True)
            self.assertEqual(tuple(env.get(key) for key in knobs), ('exact', '1', '8192', '0', '0'))

    def test_schedule_rejects_out_of_range_values(self):
        for field, value in (('preset', 'unknown'), ('prefillStep', 0), ('prefillStep', 16384),
                             ('prefillPrio', -1), ('prefillPrio', 65), ('prefillPrio', False)):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                manage.validate({field: value})

    def test_053_uses_its_own_panel_and_can_restore_051(self):
        flash = self.checkpoint('flash-new')
        manage.atomic_json(flash / 'config.json', {'text_config': {
            'model_type': 'qwen4_exp_text', 'indexer_head_dim': 128, 'indexer_compress_ratio': 4}})
        upgraded = self.root / 'inferd-053'
        upgraded.mkdir()
        runner = upgraded / 'run.sh'
        runner.touch()
        panel = upgraded / 'panel' / 'run.sh'
        panel.parent.mkdir()
        preview = subprocess.CompletedProcess([], 0, f'model     {flash}\nengine    ./build/inferd MTP=1\n', '')
        values = manage.validate({'model': str(flash), 'qsaBudget': 8192})
        with patch.multiple(manage, CURRENT_RUNNER=manage.RUNNER, RUNNER_053=runner, PANEL_053=panel), \
             patch.object(manage, 'run', return_value=preview):
            self.assertEqual(manage.launch_paths()[2], '0.5.1')
            panel.touch()
            with self.assertRaisesRegex(ValueError, '支持 QSA'):
                manage.startup(values)
            marker = panel.parent / 'build' / 'QSA-BUDGET-8192'
            marker.parent.mkdir()
            marker.touch()
            command, env, _ = manage.startup(values)
            self.assertEqual(command[0], panel)
            self.assertEqual(env['QSA_INDEXER_BUDGET'], '8192')
            self.assertEqual(env['INFERD_PANEL_ENGINE_VERSION'], '0.5.3')
            command, env, _ = manage.startup(values | {'qsaBudget': None}, original=True, version='0.5.1')
            self.assertEqual(command[0], manage.CURRENT_RUNNER)
            self.assertEqual(env['INFERD_PANEL_ENGINE_VERSION'], '0.5.1')

    def test_055_requires_the_matching_panel_and_can_restore_053(self):
        old_runner, old_panel = self.root / 'old-run.sh', self.root / 'old-panel.sh'
        new_runner, new_panel = self.root / 'new-run.sh', self.root / 'new-panel.sh'
        for path in (old_runner, old_panel, new_runner):
            path.touch()
        with patch.multiple(manage, RUNNER_053=old_runner, PANEL_053=old_panel,
                            RUNNER_055=new_runner, PANEL_055=new_panel):
            self.assertEqual(manage.launch_paths(), (old_runner, old_panel, '0.5.3'))
            new_panel.touch()
            self.assertEqual(manage.launch_paths(), (new_runner, new_panel, '0.5.5'))
            self.assertEqual(manage.launch_paths('0.5.3'), (old_runner, old_panel, '0.5.3'))

    def test_apply_records_kv_precision_only_for_selected_port(self):
        self.add()
        target = self.checkpoint('dense')
        previous = manage.profile_state(8300)['settings']
        manage.save_profile(8300, previous, previous)
        values = manage.validate({'model': str(target), 'kvPrecision': 'bf16'})
        preview = subprocess.CompletedProcess([], 0, f'model     {target}\nengine    MTP=0\n', '')
        started = subprocess.CompletedProcess([], 0, 'inferd: bf16 KV', '')
        self.read.side_effect = [{'data': [{'root': target.name, 'max_model_len': values['context']}]},
                                 {'online': True}]
        with patch.object(manage, 'run', side_effect=[preview, started]) as run, \
             patch.object(manage, 'sync_zcode', return_value=''):
            manage.start(values, port=8301)
        self.assertEqual(run.call_args.args[0][1], 8301)
        self.assertEqual(run.call_args.args[1]['KV8'], '0')
        self.assertEqual(manage.profile_state(8301)['applied']['kvPrecision'], 'bf16')
        self.assertEqual(manage.profile_state(8300)['applied']['kvPrecision'], '8-bit')

    def test_qsa_budget_requires_matching_checkpoint_and_engine(self):
        flash = self.checkpoint('renamed-checkpoint')
        manage.atomic_json(flash / 'config.json', {'text_config': {
            'model_type': 'qwen4_exp_text', 'indexer_head_dim': 128, 'indexer_compress_ratio': 4}})
        dense = self.checkpoint('27b')

        def dry_run(model):
            return subprocess.CompletedProcess([], 0, f'model     {model}\nengine    ./build/inferd MTP=0\n', '')

        for invalid in (True, '4096', 4096.0, 0, 2049, 8191, 16384):
            with self.assertRaisesRegex(ValueError, 'QSA 注意力预算'):
                manage.validate({'qsaBudget': invalid})

        override = manage.validate({'model': str(flash), 'qsaBudget': 4096})
        with patch.object(manage, 'CURRENT_RUNNER', manage.RUNNER), \
             patch.object(manage, 'run', return_value=dry_run(flash)) as run:
            with self.assertRaisesRegex(ValueError, '先安装'):
                manage.startup(override)
            manage.CURRENT_QSA_PANEL.touch()
            command, env, _ = manage.startup(override, port=8301)
            self.assertEqual(command[:2], [manage.CURRENT_QSA_PANEL, 8301])
            self.assertEqual(env['QSA_INDEXER_BUDGET'], '4096')
            _, env, _ = manage.startup(override | {'qsaBudget': 2048})
            self.assertEqual(env['QSA_INDEXER_BUDGET'], '2048')
            _, env, _ = manage.startup(override | {'qsaBudget': None})
            self.assertNotIn('QSA_INDEXER_BUDGET', env)
            self.assertEqual(manage.qsa_budget_limit(), 4096)
            expanded = override | {'qsaBudget': 8192}
            with self.assertRaisesRegex(ValueError, '重新编译'):
                manage.startup(expanded)
            marker = manage.CURRENT_QSA_PANEL.parent / 'build/QSA-BUDGET-8192'
            marker.parent.mkdir()
            marker.touch()
            self.assertEqual(manage.qsa_budget_limit(), 8192)
            _, env, _ = manage.startup(expanded)
            self.assertEqual(env['QSA_INDEXER_BUDGET'], '8192')
            run.return_value = dry_run(dense)
            with self.assertRaisesRegex(ValueError, '仅适用于'):
                manage.startup(override | {'model': str(dense)})

    def test_qsa_start_checks_native_value_and_keeps_other_ports_unchanged(self):
        self.add()
        flash = self.checkpoint('flash')
        manage.atomic_json(flash / 'config.json', {'model_type': 'qwen4_exp_text',
                           'indexer_compress_ratio': 4, 'indexer_head_dim': 128})
        manage.CURRENT_QSA_PANEL.touch()
        marker = manage.CURRENT_QSA_PANEL.parent / 'build/QSA-BUDGET-8192'
        marker.parent.mkdir()
        marker.touch()
        values = manage.validate({'model': str(flash), 'qsaBudget': 8192})
        preview = subprocess.CompletedProcess([], 0, f'model     {flash}\nengine    ./build/inferd MTP=0\n', '')
        wrong = subprocess.CompletedProcess([], 0, 'inferd: QSA indexer budget: 2048 tokens (checkpoint)\n', '')
        right = subprocess.CompletedProcess([], 0, 'inferd: QSA indexer budget: 8192 tokens (override)\n', '')
        stopped = subprocess.CompletedProcess([], 0, '', '')
        self.read.side_effect = [{'data': [{'root': flash.name, 'max_model_len': values['context']}]},
                                 {'online': True, 'native_prefill': True}]
        with patch.object(manage, 'CURRENT_RUNNER', manage.RUNNER), \
             patch.object(manage, 'run', side_effect=[preview, wrong, stopped, preview, right]) as run:
            with self.assertRaisesRegex(RuntimeError, '预算与配置不符'):
                manage.start(values, port=8301)
            self.assertEqual(run.call_args.args[0][1:], ['stop', 8301])
            self.assertIsNone(manage.profile_state(8301)['applied'])
            manage.start(values, port=8301)
        self.assertEqual(manage.profile_state(8301)['applied']['qsaBudget'], 8192)
        self.assertIsNone(manage.profile_state(8300)['settings']['qsaBudget'])

    def test_qsa_setting_does_not_inherit_parent_value(self):
        with patch.dict(manage.os.environ, {'QSA_INDEXER_BUDGET': '4096'}), \
             patch.object(manage.subprocess, 'run') as subprocess_run:
            manage.run(['preview'])
            self.assertNotIn('QSA_INDEXER_BUDGET', subprocess_run.call_args.kwargs['env'])
            manage.run(['start'], {'QSA_INDEXER_BUDGET': '2048'})
            self.assertEqual(subprocess_run.call_args.kwargs['env']['QSA_INDEXER_BUDGET'], '2048')

    def test_zcode_port_routes_with_identical_model_ids_and_unrelated_settings(self):
        self.add()
        primary, model = self.zcode_template()
        self.running.return_value = True
        self.read.return_value = {'data': [{'id': 'flash', 'max_model_len': 32768}]}
        self.probe.return_value = {'supports_images': False}
        manage.sync_zcode(8301)
        first = self.provider.read_bytes()
        manage.sync_zcode(8301)
        self.assertEqual(first, self.provider.read_bytes())
        self.assertEqual(len(list(self.root.glob('provider_config.json.bak-inferd-panel-*'))), 1)
        cfg = json.loads(first)['config']
        p0, p1 = cfg['providerConfigRules']['providerRules']
        m0, m1 = cfg['modelConfigRules']['providerModelRules']
        self.assertEqual(p0, primary)
        self.assertEqual(m0, model)
        self.assertEqual(p1['providerId'], 'inferd-local-8301')
        self.assertEqual(p1['config']['api']['baseUrl'], 'http://127.0.0.1:8301/v1')
        self.assertEqual(p1['config']['access']['apiKey'], 'unused')
        self.assertEqual(p1['config']['personalModelIds'], ['flash'])
        self.assertEqual(m1['config']['properties']['contextWindow'], 32768)
        self.assertFalse(m1['config']['properties']['inputFormat']['supportsImage'])
        self.assertEqual(m1['providerId'], 'inferd-local-8301')
        self.read.assert_called_with('/v1/models', port=8301)
        self.read.return_value = {'data': [{'id': 'dense', 'max_model_len': 32768}]}
        manage.sync_zcode(8301)
        cfg = json.loads(self.provider.read_bytes())['config']
        self.assertEqual(cfg['providerConfigRules']['providerRules'][1]['config']['personalModelIds'], ['dense'])
        self.assertEqual(len(cfg['modelConfigRules']['providerModelRules']), 3)

    def test_zcode_provider_collision_leaves_config_untouched(self):
        self.zcode_template()
        doc = json.loads(self.provider.read_bytes())
        providers = doc['config']['providerConfigRules']['providerRules']
        providers.append({'providerId': 'inferd-local-8301',
                          'config': {'api': {'baseUrl': 'http://127.0.0.1:9999/v1'}}})
        manage.atomic_json(self.provider, doc)
        original = self.provider.read_bytes()
        self.running.return_value = True
        self.read.return_value = {'data': [{'id': 'flash', 'max_model_len': 32768}]}
        with self.assertRaisesRegex(ValueError, '地址.*不符'):
            manage.sync_zcode(8301)
        self.assertEqual(original, self.provider.read_bytes())

    def test_zcode_glm_sync_replaces_qwen_reasoning_options(self):
        self.add()
        self.zcode_template()
        self.running.return_value = True
        self.read.return_value = {'data': [{'id': 'glm', 'max_model_len': 20480}]}
        self.probe.return_value = {'engine_kind': 'glm5f', 'supports_images': False}
        manage.sync_zcode(8301)
        model_rules = manage.load(self.provider, {})['config']['modelConfigRules']['providerModelRules']
        glm = next(rule['config'] for rule in model_rules if rule['modelId'] == 'glm')
        self.assertEqual(glm['optionSpecs']['reasoningLevel']['values'], ['low', 'high', 'xhigh'])
        self.assertEqual(glm['properties']['contextWindow'], 20480)
        self.assertFalse(glm['properties']['inputFormat']['supportsImage'])

    def test_27b_mtp_head_is_not_supported_by_installed_engine(self):
        target = self.checkpoint('dense')
        manage.atomic_json(target/'config.json', {'text_config': {'model_type': 'qwen3_5_text',
                                                                  'mtp_num_hidden_layers': 1}})
        values = manage.DEFAULT | {'model': str(target), 'draftMode':'mtp'}
        preview = subprocess.CompletedProcess([], 0, f'model     {target}\nengine    DRAFT= MTP=0\n', '')
        with patch.object(manage, 'run', return_value=preview):
            with self.assertRaisesRegex(ValueError, '不加载内置 MTP'):
                manage.startup(values, port=8301)
            _, env, _ = manage.startup(values, original=True, port=8301)
        self.assertEqual(env['MTP'], '0')

    def test_recovers_own_frontend_with_dead_engine(self):
        self.add()
        self.listening.return_value = True
        own = subprocess.CompletedProcess([], 3, 'front end 63000  (saved process)\ninferd    not running\n', '')
        stopped = subprocess.CompletedProcess([], 0, '', '')
        self.probe.return_value = {'online': False, 'requests': [], 'active_http': 0}
        with patch.object(manage, 'run', side_effect=[own, stopped]) as run:
            self.assertIn('已停止', manage.main('stop', 8301)['message'])
        self.assertEqual([call.args[0][1:] for call in run.call_args_list], [['status', 8301], ['stop', 8301]])
        self.probe.return_value = {'online': False, 'requests': [], 'active_http': 1}
        with patch.object(manage, 'run', return_value=own), self.assertRaises(manage.Busy):
            manage.stale_frontend(8301)
        foreign = subprocess.CompletedProcess([], 3, own.stdout + 'other     pid 9 holds the port\n', '')
        with patch.object(manage, 'run', return_value=foreign):
            self.assertFalse(manage.stale_frontend(8301, force=True))

    def test_stop_drains_selected_endpoint_and_preserves_siblings(self):
        self.add()
        self.running.side_effect = lambda port: port == 8301
        self.probe.return_value = {'ok': True}
        with patch.object(manage, 'run', return_value=subprocess.CompletedProcess([], 0, '', '')) as run:
            manage.main('stop', 8301)
        drain, resume = self.read.call_args_list
        self.assertEqual((drain.args[0], resume.args[0]), ('/_inferd_panel/drain', '/_inferd_panel/resume'))
        self.assertEqual(drain.kwargs['headers'], resume.kwargs['headers'])
        self.assertEqual((drain.kwargs['port'], resume.kwargs['port']), (8301, 8301))
        self.assertEqual(run.call_args.args[0][1:], ['stop', 8301])
        self.read.side_effect = HTTPError('http://127.0.0.1:8301', 409, 'busy', {}, None)
        with patch.object(manage, 'run') as run, self.assertRaises(manage.Busy):
            manage.main('stop', 8301)
        run.assert_not_called()

    def test_drain_timeout_releases_same_lease_and_does_not_stop_engine(self):
        self.running.return_value = True
        self.probe.return_value = {'ok': True}
        self.read.side_effect = [TimeoutError('排空应答超时'), {'ok': True}]
        with patch.object(manage, 'run') as run, self.assertRaises(TimeoutError):
            manage.main('stop')
        run.assert_not_called()
        drain, resume = self.read.call_args_list
        self.assertEqual((drain.args[0], resume.args[0]), ('/_inferd_panel/drain', '/_inferd_panel/resume'))
        self.assertEqual(drain.kwargs['headers'], resume.kwargs['headers'])

    def test_failed_profile_save_keeps_settings_applied_and_shared_total(self):
        self.state.mkdir()
        old = manage.DEFAULT | {'elasticKV': True, 'kvShared': 24, 'model': '27b'}
        manage.save_profile(8300, old, old)
        new = old | {'kvShared': 28, 'model': 'flash-next'}
        before = (self.state / 'profiles.json').read_bytes()
        with patch.object(manage.os, 'fsync', side_effect=OSError('模拟写盘失败')), self.assertRaises(OSError):
            manage.save_profile(8300, new, new)
        self.assertEqual((self.state / 'profiles.json').read_bytes(), before)
        self.assertEqual({p.name for p in self.state.iterdir()}, {'profiles.json'})

    def test_force_stop_skips_drain_and_passes_short_grace_for_one_port(self):
        self.add()
        self.running.side_effect = lambda port: port == 8301
        result = subprocess.CompletedProcess([], 0, '', '')
        with patch.object(manage, 'run', return_value=result) as run:
            self.assertIn('已卸载', manage.main('force-stop', 8301)['message'])
        run.assert_called_once_with([manage.LAUNCHER, 'stop', 8301], {'STOP_WAIT': '1'})
        self.read.assert_not_called()

    def test_force_stop_rejects_foreign_listener(self):
        self.add()
        self.listening.return_value = True
        unowned = subprocess.CompletedProcess([], 3, 'other     pid 800 holds the port\n', '')
        with patch.object(manage, 'run', return_value=unowned) as run:
            with self.assertRaisesRegex(ValueError, '不属于'):
                manage.main('force-stop', 8301)
        run.assert_called_once_with([manage.LAUNCHER, 'status', 8301], timeout=6)

    def test_failed_secondary_start_only_stops_its_port(self):
        self.add()
        target = self.checkpoint('dense')
        command = [target / 'run.sh', 8301]
        env = {'DRAFT': '', 'SPILL_DIR': '', 'INFERD_PANEL_PREFILL': '0'}
        self.read.return_value = {'data': [{'root': 'wrong', 'max_model_len': 32768}]}
        with patch.object(manage, 'startup', return_value=(command, env, target)), \
             patch.object(manage, 'run', return_value=subprocess.CompletedProcess([], 0, '', '')) as run:
            with self.assertRaisesRegex(RuntimeError, '模型或上下文'):
                manage.start(manage.profile_state(8301)['settings'], port=8301)
        self.assertEqual([call.args[0][1:] for call in run.call_args_list], [[8301], ['stop', 8301]])
        self.assertIsNone(manage.profile_state(8301)['applied'])

    def test_restart_failure_restores_same_port_and_settings(self):
        self.add()
        target = self.checkpoint('dense')
        previous = manage.profile_state(8301)['settings']
        manage.save_profile(8301, previous, previous)
        requested = previous | {'kv': 6}
        self.running.side_effect = lambda port: port == 8301
        env = {'DRAFT': '', 'SPILL_DIR': '', 'INFERD_PANEL_PREFILL': '0'}
        command = [target / 'run.sh', 8301]
        bad = subprocess.CompletedProcess([], 1, '', 'fixture load error')
        okay = subprocess.CompletedProcess([], 0, '', '')
        with patch.object(manage, 'startup', side_effect=[(command, env.copy(), target),
                                                        (command, env.copy(), target)]) as startup, \
             patch.object(manage, 'run', side_effect=[bad, okay]) as run, \
             patch.object(manage, 'quiet') as quiet:
            with self.assertRaisesRegex(RuntimeError, 'fixture load error'):
                manage.start(requested, port=8301)
        quiet.assert_called_once_with(8301)
        self.assertEqual([call.args[0][1] for call in run.call_args_list], [8301, 8301])
        startup.assert_called_with(previous, original=True, port=8301)
        self.assertEqual(manage.profile_state(8301)['applied'], previous)

    def test_low_memory_rejects_new_instance_before_launch(self):
        self.add()
        self.running.side_effect = lambda port: port == 8300
        target = self.checkpoint('dense')
        (target / 'model.safetensors').write_bytes(b'fixture')
        values = manage.profile_state(8301)['settings']
        memory = subprocess.CompletedProcess([], 0, str(32 << 30), '')
        pressure = subprocess.CompletedProcess([], 0, 'System-wide memory free percentage: 5%', '')
        with patch.object(manage, 'run', side_effect=[memory, pressure]):
            with self.assertRaisesRegex(ValueError, '另一个实例已在运行'):
                manage.start_memory_check(target, {'DRAFT': ''}, values, 8301)


if __name__ == '__main__':
    unittest.main()
