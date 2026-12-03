from contextlib import redirect_stdout
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from rebuild.infra import swap_release
from rebuild.infra.swap_release import create_args, replacement, shown, spec


def inspected(**host):
    """A docker inspect document shaped like a compose-started worker."""
    info = {
        'Id': 'abcdef1234567890', 'Name': '/dentro-worker-1', 'Image': 'sha256:image',
        'Config': {'Entrypoint': ['python', '-B', '-m'], 'Cmd': ['rebuild.listings.daily', 'run'],
                   'User': '1000:1000', 'WorkingDir': '/opt/dentro', 'Env': ['A=1', 'DSN=host=db port=5432'],
                   'Labels': {'com.docker.compose.service': 'worker'}},
        'HostConfig': {'Tmpfs': {'/tmp': 'rw,size=64m'}, 'ReadonlyRootfs': True, 'CapDrop': ['ALL'],
                       'SecurityOpt': ['no-new-privileges:true'], 'NanoCpus': 750000000, 'Memory': 402653184,
                       'MemorySwap': 805306368, 'PidsLimit': 64,
                       'RestartPolicy': {'Name': 'unless-stopped', 'MaximumRetryCount': 0},
                       'LogConfig': {'Type': 'json-file', 'Config': {'max-size': '10m'}}, 'ShmSize': 67108864},
        'Mounts': [
            {'Type': 'bind', 'Source': '/home/x/old', 'Destination': '/opt/dentro', 'RW': False},
            {'Type': 'bind', 'Source': '/home/x/patch.py', 'Destination': '/opt/dentro/rebuild/a.py', 'RW': False},
            {'Type': 'bind', 'Source': '/home/x/evidence', 'Destination': '/evidence', 'RW': True},
        ],
        'NetworkSettings': {'Networks': {'db': {'Aliases': ['worker', 'abcdef123456']},
                                         'egress': {'Aliases': ['worker']}}},
    }
    info['HostConfig'].update(host)
    return info


class SwapRelease(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.release = str(Path(self.folder.name))
        Path(self.release, 'rebuild').mkdir()

    def tearDown(self):
        self.folder.cleanup()

    def test_replacement_changes_only_the_release_mount_and_drops_overlays(self):
        current = spec(inspected())
        target = replacement(current, self.release, keep=[])
        self.assertEqual([m for m in target['mounts'] if m[2].startswith('/opt/dentro')],
                         [('bind', self.release, '/opt/dentro', False)])
        self.assertIn(('bind', '/home/x/evidence', '/evidence', True), target['mounts'])
        self.assertIn(('dentro.release', self.release), target['labels'])
        self.assertEqual({k for k in current if current[k] != target[k]}, {'mounts', 'labels'})

    def test_a_kept_overlay_survives(self):
        target = replacement(spec(inspected()), self.release, keep=['/opt/dentro/rebuild/a.py'])
        self.assertIn(('bind', '/home/x/patch.py', '/opt/dentro/rebuild/a.py', False), target['mounts'])

    def test_a_new_input_mount_and_arguments_are_added_read_only(self):
        current = spec(inspected())
        target = replacement(current, self.release, keep=[], added=[(self.release, '/inlabs')],
                             args=['--inlabs-bodies', '/inlabs'])
        self.assertIn(('bind', self.release, '/inlabs', False), target['mounts'])
        self.assertEqual(target['argv'], current['argv'] + ['--inlabs-bodies', '/inlabs'])
        self.assertEqual({k for k in current if current[k] != target[k]}, {'mounts', 'labels', 'argv'})
        for destination in ('/evidence', '/opt/dentro/x', 'relative'):
            with self.subTest(destination=destination), self.assertRaises(SystemExit):
                replacement(current, self.release, keep=[], added=[(self.release, destination)])
        with self.assertRaises(SystemExit):
            replacement(current, self.release, keep=[], added=[('/no/such/folder', '/inlabs')])

    def test_a_file_overlay_keeps_the_code_tree_and_its_overlays(self):
        patch_file = Path(self.release, 'official_wire.py')
        patch_file.write_text('')
        current = spec(inspected())
        for destination in ('/opt/dentro/rebuild/catalog/official_wire.py', '/opt/catalog/official_wire.py'):
            with self.subTest(destination=destination):
                target = replacement(current, None, keep=[], overlays=[(str(patch_file), destination)])
                self.assertEqual(sorted(set(target['mounts']) - set(current['mounts'])),
                                 [('bind', str(patch_file), destination, False)])
                self.assertIn(('dentro.overlay:' + destination, str(patch_file)), target['labels'])
                self.assertNotIn('dentro.release', dict(target['labels']))
                self.assertEqual({k for k in current if current[k] != target[k]}, {'mounts', 'labels'})
        without_tree = inspected()
        without_tree['Mounts'] = without_tree['Mounts'][2:]
        target = replacement(spec(without_tree), None, keep=[], overlays=[(str(patch_file), '/opt/catalog/a.py')])
        self.assertIn(('bind', str(patch_file), '/opt/catalog/a.py', False), target['mounts'])
        for source, destination in ((self.release, '/opt/catalog/a.py'), ('/no/such.py', '/opt/catalog/a.py'),
                                    (str(patch_file), '/opt/dentro/rebuild/a.py'), (str(patch_file), 'relative')):
            with self.subTest(source=source, destination=destination), self.assertRaises(SystemExit):
                replacement(current, None, keep=[], overlays=[(source, destination)])

    def test_the_command_line_takes_each_option_as_a_pair(self):
        with patch.object(swap_release, 'plan') as planned:
            swap_release.main(['plan', 'w', '/r', '--add-mount', '/a:/b', '--add-arg', '--inlabs-bodies',
                               '--add-arg', '/b', '--keep-overlay', '/opt/dentro/x'])
        planned.assert_called_once_with('w', '/r', ['/opt/dentro/x'], [('/a', '/b')], ['--inlabs-bodies', '/b'], [])
        with patch.object(swap_release, 'plan') as planned:
            swap_release.main(['plan', 'w', '-', '--overlay', '/a.py:/opt/catalog/a.py'])
        planned.assert_called_once_with('w', None, [], [], [], [('/a.py', '/opt/catalog/a.py')])
        for bad in (['--add-arg'], ['--unknown', 'x'], ['--add-mount', 'no-colon'], ['--overlay', 'no-colon']):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                swap_release.main(['plan', 'w', '/r', *bad])

    def test_unsupported_settings_and_bad_releases_are_refused(self):
        for setting in ({'Privileged': True}, {'DeviceRequests': [{'Driver': 'nvidia'}]},
                        {'PortBindings': {'80/tcp': [{}]}}):
            with self.subTest(setting=setting), self.assertRaises(SystemExit):
                spec(inspected(**setting))
        with self.assertRaises(SystemExit):
            replacement(spec(inspected()), '/no/such/release', keep=[])
        writable = inspected()
        writable['Mounts'][0]['RW'] = True
        with self.assertRaises(SystemExit):
            replacement(spec(writable), self.release, keep=[])

    def test_container_id_alias_is_not_carried_over(self):
        self.assertEqual(spec(inspected())['networks'], [('db', ('worker',)), ('egress', ('worker',))])

    def test_create_arguments_reproduce_the_settings(self):
        target = replacement(spec(inspected()), self.release, keep=[])
        args = create_args('dentro-worker-1', target, '/tmp/env')
        self.assertEqual(args[args.index('--entrypoint') + 1], 'python')
        self.assertEqual(args[args.index('sha256:image') + 1:], ['-B', '-m', 'rebuild.listings.daily', 'run'])
        for flag in (['--read-only'], ['--cap-drop', 'ALL'], ['--security-opt', 'no-new-privileges:true'],
                     ['--cpus', '0.75'], ['--memory', '402653184'], ['--pids-limit', '64'],
                     ['--restart', 'unless-stopped'], ['--log-opt', 'max-size=10m'], ['--tmpfs', '/tmp:rw,size=64m'],
                     ['--network', 'db', '--network-alias', 'worker'], ['--user', '1000:1000'],
                     ['--mount', f'type=bind,src={self.release},dst=/opt/dentro,readonly'],
                     ['--mount', 'type=bind,src=/home/x/evidence,dst=/evidence']):
            with self.subTest(flag=flag):
                self.assertTrue(any(args[i:i + len(flag)] == flag for i in range(len(args))), flag)
        self.assertNotIn('/home/x/patch.py', ' '.join(args))

    def test_apply_refuses_a_container_already_on_the_release(self):
        info = inspected()
        info['State'] = {'Status': 'running'}
        info['Mounts'] = [{'Type': 'bind', 'Source': self.release, 'Destination': '/opt/dentro', 'RW': False},
                          info['Mounts'][2]]
        info['Config']['Labels']['dentro.release'] = self.release
        calls = []
        with patch.object(swap_release, 'inspect', return_value=info), \
                patch.object(swap_release, 'docker', side_effect=lambda *a, **k: calls.append(a)), \
                redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as refused:
            swap_release.apply('dentro-worker-1', self.release, keep=[])
        self.assertIn('already runs', str(refused.exception))
        self.assertEqual(calls, [])

    def test_environment_values_are_not_shown(self):
        printed = shown(spec(inspected()))
        self.assertEqual(printed['env'], ['A', 'DSN'])
        self.assertNotIn('5432', str(printed))


if __name__ == '__main__':
    unittest.main()
