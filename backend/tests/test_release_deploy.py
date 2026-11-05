import copy
import hashlib
import importlib.util
import json
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('deploy', Path(__file__).resolve().parents[2] / 'deploy/maintenance/dentro_release_deploy.py')
deploy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deploy)
REVISION = 'a' * 40


def container(service='api', repository='dentro-runtime', running=True):
    return {'Name': '/dentro-' + service + '-1', 'Image': 'sha256:' + '1' * 64,
        'Config': {'Image': repository + ':previous', 'Env': ['KEY=value'], 'Cmd': ['python', '-m', 'app.main'],
                   'Labels': {'com.docker.compose.project': 'dentro', 'com.docker.compose.service': service}},
        'HostConfig': {'Runtime': 'runc', 'Devices': [], 'DeviceRequests': [], 'Memory': 1024, 'NanoCpus': 1000000000},
        'Mounts': [], 'State': {'Running': running, 'Pid': 123 if running else 0, 'Status': 'running' if running else 'exited'}}


class DeploymentTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)

    def write(self, name, value):
        (self.root / name).write_text(json.dumps(value))

    def plan(self):
        self.write('plan.json', {'revision': REVISION, 'release': '/release',
            'services': ['api', 'semantic-search', 'browser-worker', 'scheduler', 'collection-worker'],
            'families': {'api': 'runtime', 'semantic-search': 'documents', 'browser-worker': 'browser', 'scheduler': 'runtime', 'collection-worker': 'runtime'}, 'targets': ['/dentro-api-1']})
        self.write('base-command.private.json', ['docker', 'compose', '-p', 'dentro'])

    def make_tested_release(self):
        release = self.root / 'release'
        (release / 'backend').mkdir(parents=True)
        (release / 'backend/main.py').write_text('print(1)')
        manifest = {'revision': REVISION, 'files': deploy.source_manifest(release)}
        encoded = json.dumps(manifest).encode()
        (release / 'backend-manifest.json').write_bytes(encoded)
        return release, hashlib.sha256(encoded).hexdigest()

    def stage(self):
        self.plan()
        before = [container('api'), container('browser-worker', 'dentro-browser'), container('semantic-search', 'dentro-documents'),
                  container('scheduler'), container('collection-worker')]
        plan = json.loads((self.root / 'plan.json').read_text())
        plan['targets'] = [row['Name'] for row in before]
        self.write('plan.json', plan)
        self.write('containers-before.private.json', before)
        baseline = {name: {'count': 1, 'digest': 'same'} for name in ('users', 'documents', 'saved', 'user_region_preferences', 'user_collection_sources', 'registry_sources')}
        baseline['catalog'] = [1, 1]
        self.write('application-before.private.json', baseline)
        inactive = {'routes': [], 'jobs': 0, 'workspaces': 0}
        self.write('activation-before.json', inactive)
        for name in ('writers-stopped.json', 'schema-applied.json', 'staged-rollout.json'):
            self.write(name, {'revision': REVISION, **({'schema_version': 36} if name == 'schema-applied.json' else {})})
        self.write('verified-images.json', {kind: {'id': 'sha256:' + '2' * 64} for kind in ('runtime', 'documents', 'browser')})
        observed = copy.deepcopy(before)
        for item in observed:
            service = item['Config']['Labels']['com.docker.compose.service']
            if service in ('api', 'browser-worker', 'semantic-search'):
                item['Image'] = 'sha256:' + '2' * 64
                item['Config']['Image'] = item['Image']
                item['Config']['Labels']['org.dentro.runtime-family'] = plan['families'][service]
            else:
                item['State']['Running'] = False
                item['State']['Pid'] = 0
        return observed, baseline, inactive

    def test_launcher_allows_only_explicit_captured_cpu_up_without_shell(self):
        command = ['docker', 'compose', '-p', 'dentro', '-f', '/private/pinned.yaml']
        body = deploy.launcher_body(['api', 'preparation-worker'], command)
        with patch('sys.argv', ['dentro-compose', 'up', 'preparation-worker']), patch.object(deploy.subprocess, 'run') as io:
            exec(compile(body, '<launcher>', 'exec'), {})
        io.assert_called_once_with(command + ['up', '-d', '--no-deps', '--no-build', '--pull', 'never', 'preparation-worker'], check=True)
        for args in ([], ['up'], ['up', 'inference'], ['restart', 'api'], ['up', '--build']):
            with patch('sys.argv', ['dentro-compose', *args]), patch.object(deploy.subprocess, 'run') as io:
                with self.assertRaises(SystemExit):
                    exec(compile(body, '<launcher>', 'exec'), {})
                io.assert_not_called()
        for services in (['inference'], ['api', 'api'], [{}]):
            with self.assertRaises(ValueError):
                deploy.launcher_body(services, command)

    def test_launcher_install_retains_prior_file_and_restores_only_own_hash(self):
        self.plan()
        launcher = self.root / 'dentro-compose'
        launcher.write_bytes(b'previous launcher')
        launcher.chmod(0o750)
        deploy.install_launcher(self.root, launcher)
        self.assertEqual(launcher.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.root / 'launcher-before.private').read_bytes(), b'previous launcher')
        receipt = json.loads((self.root / 'launcher-installed.json').read_text())
        self.assertEqual(receipt['sha256'], hashlib.sha256(launcher.read_bytes()).hexdigest())
        installed = launcher.read_bytes()
        launcher.write_bytes(b'external change')
        with self.assertRaisesRegex(RuntimeError, 'Launcher changed'):
            deploy.restore_launcher(self.root)
        launcher.write_bytes(installed)
        deploy.restore_launcher(self.root)
        self.assertEqual(launcher.read_bytes(), b'previous launcher')
        self.assertEqual(launcher.stat().st_mode & 0o777, 0o750)

    def test_launcher_precheck_rejects_stale_temporary_and_final_verify_detects_drift(self):
        self.plan()
        launcher = self.root / 'dentro-compose'
        temporary = self.root / 'dentro-compose.deploy.tmp'
        temporary.write_bytes(b'stale input')
        with self.assertRaisesRegex(RuntimeError, 'Launcher path'):
            deploy.precheck_launcher(self.root, launcher)
        temporary.rename(self.root / 'retained-stale-input')
        deploy.precheck_launcher(self.root, launcher)
        deploy.install_launcher(self.root, launcher)
        deploy.verify_launcher(self.root)
        launcher.write_bytes(b'changed')
        with self.assertRaisesRegex(RuntimeError, 'Durable launcher differs'):
            deploy.verify_launcher(self.root)

    def test_new_launcher_rollback_retains_disabled_file_without_deleting(self):
        self.plan()
        launcher = self.root / 'dentro-compose'
        deploy.install_launcher(self.root, launcher)
        body = launcher.read_bytes()
        deploy.restore_launcher(self.root)
        self.assertFalse(launcher.exists())
        self.assertEqual((self.root / 'launcher-retained.disabled').read_bytes(), body)

    def test_compose_replica_count_preserves_four_workers_and_rejects_drift(self):
        workers = []
        for index in range(1, 5):
            worker = container('preparation-worker')
            worker['Name'] = '/dentro-preparation-worker-' + str(index)
            workers.append(worker)
        deploy.require_replica_count({'deploy': {'replicas': 4}}, workers, 'preparation-worker')
        for planned in ({}, {'deploy': {'replicas': 3}}, {'deploy': {'replicas': True}}):
            with self.assertRaisesRegex(RuntimeError, 'Compose replica count differs'):
                deploy.require_replica_count(planned, workers, 'preparation-worker')

    def test_missing_staged_container_reports_named_error(self):
        observed, _, _ = self.stage()
        observed = [item for item in observed if item['Name'] != '/dentro-api-1']
        with patch.object(deploy, 'require_stage_prerequisites'), patch.object(deploy, 'inventory', return_value=observed):
            with self.assertRaisesRegex(RuntimeError, 'Updated service is not running: /dentro-api-1'):
                deploy.verify(self.root, REVISION)

    def test_manifest_requires_out_of_band_hash_commit_and_exact_arrived_bytes(self):
        release, digest = self.make_tested_release()
        expected = deploy.source_manifest(release)
        self.assertEqual(deploy.tested_manifest(release, REVISION, digest), expected)
        for revision, supplied in ((REVISION, None), (REVISION, '0' * 64), ('b' * 40, digest)):
            with self.subTest(revision=revision, supplied=supplied), self.assertRaises((ValueError, RuntimeError)):
                deploy.tested_manifest(release, revision, supplied)
        (release / 'backend/main.py').write_text('print(2)')
        with self.assertRaises(RuntimeError):
            deploy.tested_manifest(release, REVISION, digest)

    def test_repeated_deployment_recognizes_pinned_image_ids_from_family_labels(self):
        rows = []
        for family, service, digit in (('runtime', 'api', '1'), ('documents', 'cpu-layout-worker', '2'), ('browser', 'browser-worker', '3')):
            item = container(service)
            item['Image'] = 'sha256:' + digit * 64
            item['Config']['Image'] = item['Image']
            item['Config']['Labels']['org.dentro.runtime-family'] = family
            rows.append(item)
            self.assertEqual(deploy.image_family(item), family)
        families = deploy.dependency_images(rows, ['api', 'cpu-layout-worker', 'browser-worker'])
        self.assertEqual(families, {family: 'sha256:' + digit * 64 for family, digit in (('runtime', '1'), ('documents', '2'), ('browser', '3'))})
        rows[0]['Config']['Labels']['org.dentro.runtime-family'] = 'unknown'
        with self.assertRaises(ValueError):
            deploy.dependency_images(rows, ['api', 'cpu-layout-worker', 'browser-worker'])

    def test_prepare_repeat_deployment_from_pinned_ids_keeps_family_and_old_images(self):
        release, digest = self.make_tested_release()
        state = self.root / 'maintenance'
        before = []
        for family, service, digit in (('runtime', 'api', '1'), ('runtime', 'scheduler', '1'),
                                       ('documents', 'cpu-layout-worker', '2'), ('browser', 'browser-worker', '3')):
            item = container(service)
            item['Image'] = 'sha256:' + digit * 64
            item['Config']['Image'] = item['Image']
            item['Config']['Labels'].update({'org.dentro.runtime-family': family,
                'com.docker.compose.project.config_files': '/observed/compose.yaml'})
            before.append(item)
        composed = {'services': {item['Config']['Labels']['com.docker.compose.service']: {
            'environment': {'KEY': 'value'}, 'command': item['Config']['Cmd'], 'mem_limit': 1024, 'cpus': 1} for item in before}}
        original_read = Path.read_text
        def read(path, *args, **kwargs):
            return 'PRIVATE_FIXTURE=value' if str(path) == '/home/iaia/dentro/.env' else original_read(path, *args, **kwargs)
        with patch.object(deploy, 'inventory', return_value=before), patch.object(deploy, 'activation_state', return_value={'routes': [], 'jobs': 0, 'workspaces': 0}), patch.object(deploy, 'output', return_value=json.dumps(composed)), patch.object(deploy, 'run'), patch.object(Path, 'read_text', read):
            deploy.prepare(state, release, REVISION, digest)
        plan = json.loads((state / 'plan.json').read_text())
        self.assertEqual(plan['families'], {'api': 'runtime', 'scheduler': 'runtime', 'cpu-layout-worker': 'documents', 'browser-worker': 'browser'})
        self.assertEqual(plan['manifest_sha256'], digest)
        rollback = json.loads((state / 'rollback.override.private.json').read_text())
        self.assertEqual(rollback['services']['api']['image'], before[0]['Image'])
        self.assertIn('org.dentro.runtime-family: '+json.dumps('runtime'), (state / 'rollback.override.private.yaml').read_text())

    def test_rollout_cannot_run_before_stop_and_schema_receipts(self):
        self.plan()
        with patch.object(deploy, 'run') as io:
            with self.assertRaises(FileNotFoundError):
                deploy.rollout(self.root)
        io.assert_not_called()

    def test_stale_stop_receipt_cannot_hide_running_writer_from_schema_or_rollout(self):
        observed, baseline, inactive = self.stage()
        (self.root / 'staged-rollout.json').unlink()
        observed[-1]['State']['Running'] = True
        with patch.object(deploy, 'inventory', return_value=observed), patch.object(deploy, 'run') as io:
            for action in (lambda: deploy.schema(self.root, REVISION), lambda: deploy.rollout(self.root)):
                with self.assertRaises(RuntimeError):
                    action()
        io.assert_not_called()

    def test_resume_rechecks_current_registry_and_stopped_writer_not_cached_acceptance(self):
        observed, baseline, inactive = self.stage()
        self.write('verification.json', {'phase': 'staged'})
        changed = copy.deepcopy(baseline)
        changed['registry_sources']['digest'] = 'changed protocol'
        with patch.object(deploy, 'inventory', return_value=observed), patch.object(deploy, 'database_state', return_value=changed), patch.object(deploy, 'run') as io:
            with self.assertRaises(RuntimeError):
                deploy.resume(self.root)
        io.assert_not_called()
        self.assertFalse((self.root / 'writers-resumed.json').exists())
        observed[-1]['State']['Running'] = True
        with patch.object(deploy, 'inventory', return_value=observed), patch.object(deploy, 'run') as io:
            with self.assertRaises(RuntimeError):
                deploy.resume(self.root)
        io.assert_not_called()

    def test_resume_rejects_already_resumed_or_rolled_back_window(self):
        self.stage()
        self.write('writers-resumed.json', {'at': 1})
        with patch.object(deploy, 'run') as io:
            with self.assertRaises(RuntimeError):
                deploy.resume(self.root)
        io.assert_not_called()

    def test_manifest_hashes_exact_source_and_ignores_only_python_cache(self):
        backend = self.root / 'backend'
        backend.mkdir()
        (backend / 'main.py').write_bytes(b'print(1)')
        (backend / '__pycache__').mkdir()
        (backend / '__pycache__/main.pyc').write_bytes(b'cache')
        self.assertEqual(deploy.source_manifest(self.root), {'backend/main.py': hashlib.sha256(b'print(1)').hexdigest()})
        (backend / 'linked.py').symlink_to(backend / 'main.py')
        with self.assertRaises(ValueError):
            deploy.source_manifest(self.root)

    def test_activation_guard_rejects_routes_jobs_workspaces_and_unknown_modes(self):
        baseline = {'routes': [], 'jobs': 0, 'workspaces': 0}
        deploy.require_inactive(baseline)
        for changed in ({**baseline, 'routes': [{'mode': 'v2'}]}, {**baseline, 'jobs': 1},
                        {**baseline, 'workspaces': 1}, {**baseline, 'routes': [{'mode': 'unexpected'}]},
                        {**baseline, 'jobs': False}):
            with self.subTest(changed=changed), self.assertRaises(RuntimeError):
                deploy.require_inactive(changed)

    def test_protected_state_pid_image_environment_and_gpu_configuration_are_fenced(self):
        before = container('inference')
        deploy.require_protected_unchanged(before, copy.deepcopy(before))
        for key, value in [('Pid', 124), ('Running', False), ('Paused', True)]:
            changed = copy.deepcopy(before)
            changed['State'][key] = value
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                deploy.require_protected_unchanged(before, changed)
        for key, value in [('Runtime', 'nvidia'), ('Devices', [{'PathOnHost': '/dev/nvidia0'}]), ('Memory', 2048)]:
            changed = copy.deepcopy(before)
            changed['HostConfig'][key] = value
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                deploy.require_protected_unchanged(before, changed)
        for key in ('Image', 'Config', 'Mounts'):
            changed = copy.deepcopy(before)
            changed[key] = [] if key == 'Mounts' else 'changed'
            if key == 'Mounts':
                changed[key] = [{'Source': '/another'}]
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                deploy.require_protected_unchanged(before, changed)

    def test_mount_order_is_ignored_but_binding_changes_still_fail(self):
        before = container('inference')
        before['Mounts'] = [{'Type': 'bind', 'Source': '/models', 'Destination': '/models', 'RW': False},
                            {'Type': 'volume', 'Name': 'app_data', 'Destination': '/app/data', 'RW': True}]
        after = copy.deepcopy(before)
        after['Mounts'].reverse()
        deploy.require_protected_unchanged(before, after)
        after['Mounts'][0]['RW'] = False
        with self.assertRaisesRegex(RuntimeError, 'Protected container'):
            deploy.require_protected_unchanged(before, after)

    def test_dependency_images_require_all_families_and_uniform_immutable_ids(self):
        rows = [container('api'), container('cpu-layout-worker', 'dentro-documents'), container('browser-worker', 'dentro-browser')]
        services = [row['Config']['Labels']['com.docker.compose.service'] for row in rows]
        self.assertEqual(set(deploy.dependency_images(rows, services)), {'runtime', 'documents', 'browser'})
        stopped = container('api', running=False)
        stopped['Image'] = 'sha256:' + '9' * 64
        self.assertEqual(deploy.dependency_images([*rows, stopped], services), deploy.dependency_images(rows, services))
        duplicate = container('api')
        duplicate['Image'] = 'sha256:' + '2' * 64
        with self.assertRaises(RuntimeError):
            deploy.dependency_images([*rows, duplicate], services)
        with self.assertRaises(RuntimeError):
            deploy.dependency_images(rows[:-1], services)

    def test_backup_integrity_rejects_same_length_mutation(self):
        path = self.root / 'database-before.dump'
        path.write_bytes(b'original')
        self.write('backup.json', {'bytes': 8, 'sha256': hashlib.sha256(b'original').hexdigest(), 'restore_list_verified': True})
        deploy.verified_backup(self.root)
        path.write_bytes(b'mutated!')
        with self.assertRaises(RuntimeError):
            deploy.verified_backup(self.root)

    def test_build_uses_frozen_dependency_ids_and_replaces_code_without_packages(self):
        bases = {kind: 'sha256:' + digit * 64 for kind, digit in [('runtime', '1'), ('documents', '2'), ('browser', '3')]}
        self.write('dependency-images.private.json', bases)
        release, digest = self.make_tested_release()
        self.write('plan.json', {'manifest_sha256': digest})
        with patch.object(deploy, 'run') as io, patch.object(deploy, 'output', side_effect=lambda args: json.dumps([{'Id': next(value for value in bases.values() if value.endswith(args[-1].split(':')[-1])), 'Config': {'User': '10001:10001' if 'browser' in args[-1] else ''}}])):
            deploy.build(self.root, release, REVISION)
        commands = [call.args[0] for call in io.call_args_list]
        self.assertEqual(sum(cmd[:3] == ['docker', 'image', 'tag'] for cmd in commands), 3)
        self.assertTrue(all('--pull=false' in cmd for cmd in commands if cmd[:2] == ['docker', 'build']))
        text = (self.root / 'runtime.Dockerfile').read_text()
        self.assertIn('FROM dentro-dependency-runtime:' + '1' * 64, text)
        self.assertIn("shutil.rmtree('/app/backend')", text)
        self.assertIn('COPY backend/ /app/backend/', text)
        self.assertNotIn('pip install', text)
        self.assertIn('USER 0\nRUN', text)
        self.assertIn('USER 0\nLABEL', text)
        self.assertIn('USER 10001:10001\nLABEL', (self.root / 'browser.Dockerfile').read_text())

    def test_image_verification_checks_all_expected_and_unexpected_files_offline(self):
        self.write('source-manifest.json', {'backend/a.py': 'digest'})
        bases = {kind: 'sha256:' + digit * 64 for kind, digit in [('runtime', '1'), ('documents', '2'), ('browser', '3')]}
        self.write('dependency-images.private.json', bases)
        self.write('images.override.private.json', {'services': {'api': {'image': 'dentro-runtime:' + REVISION[:7], 'command': [], 'environment': {}}}})
        self.write('plan.json', {'families': {'api': 'runtime'}})
        def inspected(args):
            kind = next((name for name, value in bases.items() if value == args[-1]), None)
            if kind is None:
                kind = args[-1].split(':')[0].removeprefix('dentro-')
            return json.dumps([{'Id': 'sha256:' + '1' * 64, 'Config': {'User': '10001:10001' if kind == 'browser' else '', 'Labels': {'org.opencontainers.image.revision': REVISION, 'org.dentro.runtime-family': kind}}}])
        with patch.object(deploy, 'output', side_effect=inspected), patch.object(deploy.subprocess, 'run', return_value=SimpleNamespace(stdout=json.dumps({'files': 1, 'mismatches': [], 'unexpected': []}))) as io:
            deploy.verify_images(self.root, REVISION)
            deploy.verify_images(self.root, REVISION)
        self.assertTrue((self.root / 'verified-images.json').is_file())
        for call in io.call_args_list:
            command = call.args[0]
            self.assertIn('none', command)
            self.assertIn('runc', command)
            self.assertIn('--read-only', command)
            self.assertNotIn('--gpus', command)
            self.assertNotIn('--volumes-from', command)
        def wrong_user(args):
            details = json.loads(inspected(args))
            if args[-1].startswith('dentro-browser:'):
                details[0]['Config']['User'] = '0'
            return json.dumps(details)
        with patch.object(deploy, 'output', side_effect=wrong_user), patch.object(deploy.subprocess, 'run', return_value=SimpleNamespace(stdout=json.dumps({'files': 1, 'mismatches': [], 'unexpected': []}))):
            with self.assertRaisesRegex(RuntimeError, 'Candidate image user differs'):
                deploy.verify_images(self.root, REVISION)
        (self.root / 'verified-images.json').unlink()
        with patch.object(deploy, 'output', side_effect=inspected), patch.object(deploy.subprocess, 'run', return_value=SimpleNamespace(stdout=json.dumps({'files': 2, 'mismatches': [], 'unexpected': ['backend/stale.py']}))):
            with self.assertRaises(RuntimeError):
                deploy.verify_images(self.root, REVISION)
        self.assertFalse((self.root / 'verified-images.json').exists())

    def test_stop_requires_verified_full_backup_before_any_docker_change(self):
        self.plan()
        with patch.object(deploy, 'precheck_launcher'), patch.object(deploy, 'run') as io:
            with self.assertRaises(FileNotFoundError):
                deploy.stop(self.root)
        io.assert_not_called()

    def test_staged_rollout_does_not_resume_writers_or_gpu_services(self):
        observed, baseline, inactive = self.stage()
        (self.root / 'staged-rollout.json').unlink()
        with patch.object(deploy, 'inventory', return_value=observed), patch.object(deploy, 'database_state', return_value=baseline), patch.object(deploy, 'activation_state', return_value=inactive), patch.object(deploy, 'run') as io:
            deploy.rollout(self.root)
        commands = [call.args[0] for call in io.call_args_list]
        self.assertEqual(len(commands), 2)
        for command in commands:
            self.assertIn('--no-deps', command)
            self.assertIn('--no-build', command)
            self.assertIn('never', command)
            self.assertNotIn('scheduler', command)
            self.assertNotIn('collection-worker', command)
            self.assertNotIn('inference', command)

    def test_rollback_rejects_resumed_writers_before_database_io(self):
        self.write('writers-resumed.json', {'at': 1})
        with patch.object(deploy, 'database_state') as io:
            with self.assertRaises(RuntimeError):
                deploy.require_rollback_window(self.root)
        io.assert_not_called()

    def test_rollback_rejects_registry_protocol_changes(self):
        self.write('application-before.private.json', {'registry_sources': {'count': 1, 'digest': 'old'}})
        with patch.object(deploy, 'database_state', return_value={'registry_sources': {'count': 1, 'digest': 'new'}}):
            with self.assertRaises(RuntimeError):
                deploy.require_rollback_window(self.root)

    def test_resume_marks_rollback_closed_even_when_first_worker_start_fails(self):
        observed, baseline, inactive = self.stage()
        self.write('verification.json', {'phase': 'staged'})
        def readiness(command, **options):
            return SimpleNamespace(returncode=0, stdout=json.dumps({'status': 'ok', 'storage': 'postgresql'} if 'dentro-api-1' in command else {'status': 'ok', 'device': 'cpu'}))
        with patch.object(deploy, 'inventory', return_value=observed), patch.object(deploy, 'database_state', return_value=baseline), patch.object(deploy, 'activation_state', return_value=inactive), patch.object(deploy.subprocess, 'run', side_effect=readiness), patch.object(deploy, 'run', side_effect=RuntimeError('Docker boundary failed')):
            with self.assertRaises(RuntimeError):
                deploy.resume(self.root)
        self.assertTrue((self.root / 'writers-resumed.json').is_file())

    def test_resume_rejects_unverified_stage_before_docker(self):
        observed, baseline, inactive = self.stage()
        self.write('verification.json', {'phase': 'resumed'})
        with patch.object(deploy, 'inventory', return_value=observed), patch.object(deploy, 'database_state', return_value=baseline), patch.object(deploy, 'activation_state', return_value=inactive), patch.object(deploy, 'run') as io:
            with self.assertRaises((RuntimeError, FileNotFoundError)):
                deploy.resume(self.root)
        io.assert_not_called()

    def test_health_probes_only_documented_cpu_readiness_routes(self):
        self.plan()
        def reply(command, **options):
            api = 'dentro-api-1' in command
            return SimpleNamespace(returncode=0, stdout=json.dumps({'status': 'ok', 'storage': 'postgresql'} if api else {'status': 'ok', 'device': 'cpu'}))
        with patch.object(deploy.subprocess, 'run', side_effect=reply) as io:
            deploy.health_checks(self.root)
        self.assertEqual(io.call_count, 3)
        self.assertTrue(all('inference' not in ' '.join(call.args[0]) for call in io.call_args_list))

    def test_backup_streams_custom_dump_and_checks_restore_list_with_private_file(self):
        def boundary(command, **options):
            if 'pg_dump' in command:
                options['stdout'].write(b'custom backup fixture')
            elif 'pg_restore' in command:
                self.assertEqual(options['stdin'].read(), b'custom backup fixture')
                options['stdout'].write(b'validated archive table of contents')
        with patch.object(deploy, 'run', side_effect=boundary):
            deploy.backup(self.root)
        receipt = deploy.verified_backup(self.root)
        self.assertTrue(receipt['restore_list_verified'])
        self.assertEqual(stat.S_IMODE((self.root / 'database-before.dump').stat().st_mode), 0o600)

    def test_schema_requires_stopped_writers_before_docker(self):
        with patch.object(deploy, 'run') as io:
            with self.assertRaises((RuntimeError, FileNotFoundError)):
                deploy.schema(self.root, REVISION)
        io.assert_not_called()


if __name__ == '__main__':
    unittest.main()
