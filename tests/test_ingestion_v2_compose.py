"""Validate the opt-in worker wiring using Compose's actual merge and interpolation engine."""
import ast
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKERS = {
    'ingestion-listing-worker': ('ingestion-listing', 1, 1, 1),
    'ingestion-admission-worker': ('ingestion-admission', 1, 1, 2),
    'ingestion-download-worker': ('ingestion-download', 2, 1, 2),
    'ingestion-cpu-worker': ('ingestion-cpu', 2, 2, 4),
    'ingestion-layout-worker': ('ingestion-layout', 1, 2, 4),
}


def compose(override=False, profiles=()):
    command = ['docker', 'compose', '--env-file', os.devnull,
               '--project-name', 'dentro-config-contract', '-f', str(ROOT / 'compose.yaml')]
    if override:
        command += ['-f', str(ROOT / 'deploy/ingestion-v2.override.yaml')]
    for profile in profiles:
        command += ['--profile', profile]
    # Dummy values isolate config validation from the operator's credentials and host paths.
    environment = {key: value for key, value in os.environ.items() if not key.startswith(('DENTRO_', 'DATABASE_URL', 'POSTGRES_PASSWORD'))}
    environment.update(DATABASE_URL='postgresql://fixture@db/fixture', POSTGRES_PASSWORD='fixture',
        DENTRO_IMAGE='dentro-runtime:fixture', DENTRO_EXTRACTION_IMAGE='dentro-documents:fixture',
        DENTRO_GPU_ADMISSION_DIR='/tmp/dentro-compose-fixture', DENTRO_MODEL_STORAGE='/tmp/dentro-model-fixture')
    output = subprocess.run(command + ['config', '--format', 'json'], env=environment, capture_output=True, text=True, check=True)
    return json.loads(output.stdout)


@unittest.skipUnless(shutil.which('docker'), 'Docker Compose CLI is required for merged configuration tests')
class IngestionComposeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = compose(profiles=('*',))
        cls.merged = compose(True, ('*',))
        cls.opt_in = compose(True, ('ingestion-v2',))

    def test_existing_service_and_volume_definitions_remain_identical(self):
        self.assertEqual(set(self.merged['services']) - set(self.base['services']), set(WORKERS))
        for name, service in self.base['services'].items():
            self.assertEqual(self.merged['services'][name], service, name)
        self.assertEqual(self.merged['volumes'], self.base['volumes'])
        self.assertEqual(self.merged.get('networks'), self.base.get('networks'))

    def test_default_profile_does_not_enable_new_consumers_or_gpu_profiles(self):
        default = compose(True)
        self.assertTrue(set(WORKERS).isdisjoint(default['services']))
        self.assertTrue(set(WORKERS) <= set(self.opt_in['services']))
        self.assertTrue({'model', 'inference', 'model-init', 'browser-worker', 'document-model-init'}.isdisjoint(self.opt_in['services']))

    def test_commands_resource_limits_and_worker_cli_modes_agree(self):
        tree = ast.parse((ROOT / 'backend/app/worker.py').read_text())
        modes = next(ast.literal_eval(node.value.value) for node in ast.walk(tree)
            if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == 'kinds' for target in node.targets)
            and isinstance(node.value, ast.Subscript))
        for name, (mode, concurrency, cpus, gib) in WORKERS.items():
            service = self.merged['services'][name]
            self.assertIn(mode, modes)
            self.assertEqual(service['command'], ['python', '-m', 'app.worker', '--kind', mode, '--concurrency', str(concurrency)])
            self.assertEqual(float(service['cpus']), cpus)
            self.assertEqual(int(service['mem_limit']), gib * 1024 ** 3)
            self.assertEqual(service['profiles'], ['ingestion-v2'])
            self.assertEqual(service['stop_grace_period'], '2m30s')

    def test_only_shared_archive_and_existing_read_only_layout_models_are_mounted(self):
        for name in WORKERS:
            service = self.merged['services'][name]
            archives = [volume for volume in service['volumes'] if volume['target'] == '/data']
            self.assertEqual(len(archives), 1)
            self.assertEqual(archives[0]['source'], 'app_data')
            self.assertFalse(archives[0].get('read_only', False))
            self.assertEqual(service['environment']['DENTRO_DATA_DIR'], '/data')
        layout = self.merged['services']['ingestion-layout-worker']
        self.assertEqual(layout['image'], 'dentro-documents:fixture')
        models, = [volume for volume in layout['volumes'] if volume['target'] == '/models']
        self.assertEqual(models['source'], 'extraction_models')
        self.assertTrue(models['read_only'])
        self.assertEqual(layout['environment']['DOCLING_ARTIFACTS_PATH'], models['target'])

    def test_all_new_workers_are_cpu_only_with_no_network_listener_or_build(self):
        for name in WORKERS:
            service = self.merged['services'][name]
            self.assertFalse(set(service) & {'ports', 'devices', 'gpus', 'build', 'privileged'})
            self.assertNotIn('resources', service.get('deploy', {}))
            environment = service['environment']
            self.assertEqual(environment['DENTRO_AGENT_ENABLED'], '0')
            self.assertEqual(environment['CUDA_VISIBLE_DEVICES'], '')
            self.assertEqual(environment['NVIDIA_VISIBLE_DEVICES'], 'void')
            self.assertEqual(environment['DENTRO_LAYOUT_DEVICE'], 'cpu')
            self.assertEqual(environment['HF_HUB_OFFLINE'], '1')
