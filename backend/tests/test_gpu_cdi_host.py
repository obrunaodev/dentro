import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('gpu_cdi_host', Path(__file__).resolve().parents[2] / 'tools/gpu_cdi_host.py')
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)


class CDIConfigurationTest(unittest.TestCase):
    def test_existing_runtime_and_features_are_preserved_without_mutating_input(self):
        original = {'runtimes': {'nvidia': {'path': 'nvidia-container-runtime'}},
                    'features': {'other-feature': False}, 'exec-opts': ['native.cgroupdriver=systemd']}
        result = host.cdi_configuration(original)
        self.assertEqual(result['runtimes'], original['runtimes'])
        self.assertEqual(result['exec-opts'], original['exec-opts'])
        self.assertEqual(result['features'], {'other-feature': False, 'cdi': True})
        self.assertTrue(result['live-restore'])
        self.assertNotIn('cdi', original['features'])

    def test_absent_features_are_added(self):
        self.assertEqual(host.cdi_configuration({}), {'features': {'cdi': True}, 'live-restore': True,
                         'cdi-spec-dirs': ['/etc/cdi', '/var/run/cdi']})

    def test_invalid_external_configuration_is_rejected(self):
        for value in ([], None, {'features': []}, {'features': None}, {'cdi-spec-dirs': None}, {'cdi-spec-dirs': ['relative']}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                host.cdi_configuration(value)

    def test_live_restore_waits_for_the_asynchronous_daemon_reload(self):
        with patch('subprocess.check_output', side_effect=['false', 'false', 'true']) as output:
            host.wait_live_restore()
        self.assertEqual(output.call_count, 3)

    def test_missing_live_restore_still_prevents_restart(self):
        with patch('subprocess.check_output', return_value='false'):
            with self.assertRaisesRegex(RuntimeError, 'Docker was not restarted'):
                host.wait_live_restore(timeout=.01)

    def test_drain_keeps_other_projects_and_stopped_workers_untouched(self):
        states = {'/dentro-model-1': {'running': True, 'gpu': True, 'project': 'dentro'},
                  '/dentro-vision-worker-1': {'running': True, 'gpu': False, 'project': 'dentro'},
                  '/cisca-ocr': {'running': True, 'gpu': False, 'project': None},
                  '/bh-map-qwen-worker': {'running': False, 'gpu': True, 'project': 'maps'},
                  '/dentro-extraction-cpu-1-1': {'running': False, 'gpu': False, 'project': 'dentro'}}
        self.assertEqual(host._maintenance_targets(states), ['/dentro-vision-worker-1', '/dentro-model-1'])

    def test_an_active_foreign_gpu_workload_blocks_maintenance(self):
        with self.assertRaisesRegex(ValueError, 'Another project'):
            host._maintenance_targets({'/maps': {'running': True, 'gpu': True, 'project': 'maps'}})

    def test_gpu_inventory_detects_legacy_explicit_and_runtime_requests(self):
        for settings, environment in (
            ({'Runtime': 'runc', 'DeviceRequests': [{'Driver': 'nvidia'}]}, []),
            ({'Runtime': 'runc', 'Devices': [{'PathOnHost': '/dev/nvidia0'}]}, []),
            ({'Runtime': 'nvidia'}, ['NVIDIA_VISIBLE_DEVICES=all']),
        ):
            with self.subTest(settings=settings):
                self.assertTrue(host._requests_gpu({'HostConfig': settings, 'Config': {'Env': environment}}))
        self.assertFalse(host._requests_gpu({'HostConfig': {'Runtime': 'runc'}, 'Config': {'Env': []}}))
