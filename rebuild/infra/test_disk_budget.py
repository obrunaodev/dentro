"""Check disk sizing with real local fixtures and isolated counter edge cases."""
from dataclasses import replace
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from rebuild.infra import disk_budget as budget


def space(bytes_, inodes):
    return {'bytes': bytes_, 'inodes': inodes}


def reserve(measured_at):
    return {'measured_at': measured_at, 'overlap_peak': space(200, 20), 'floor': space(100, 5),
            'replay_days': 3, 'backup_days': 7,
            'replay_daily_growth': space(10, 2), 'backup_daily_growth': space(2, 1)}


class DiskBudgetTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.file = self.root / 'policy.json'
        self.device = self.root.stat().st_dev
        self.now = int(time.time())
        self.raw = {'schema_version': 1, 'sample_max_age_seconds': 10, 'policy_max_age_seconds': 100,
                    'paths': {}, 'devices': {str(self.device): reserve(self.now)}, 'quotas': {}}
        for role in budget.ROLES:
            path = self.root / role
            path.mkdir()
            self.raw['paths'][role] = {'directory': str(path), 'device': self.device, 'quotas': []}

    def _quota(self, roles, available, *, name='project', sampled_at=None):
        for role in roles:
            self.raw['paths'][role]['quotas'].append(name)
        self.raw['quotas'][name] = {
            'sampled_at': self.now if sampled_at is None else sampled_at,
            'available': available, 'reserve': reserve(self.now),
        }

    def _evidence(self, policy, available):
        return budget.Sample(self.now, policy.locations, {self.device: available})

    def _check_cli(self):
        return subprocess.run(
            [sys.executable, '-B', budget.__file__, '--policy', str(self.file)],
            capture_output=True, text=True, check=False, timeout=8,
        )

    def test_actual_file_and_statvfs_group_shared_device_and_follow_wal_symlink(self):
        wal = self.root / 'wal-link'
        wal.symlink_to(self.root / 'postgres_wal', target_is_directory=True)
        self.raw['paths']['postgres_wal']['directory'] = str(wal)
        self.file.write_text(json.dumps(self.raw), encoding='utf-8')
        policy = budget.load_policy(self.file)
        sample = budget.sample(policy)
        self.assertEqual(set(sample.devices), {self.device})
        available = sample.devices[self.device]
        filesystem = os.statvfs(self.root)
        self.assertLessEqual(available.bytes, filesystem.f_blocks * filesystem.f_frsize)
        self.assertEqual(available.bytes % filesystem.f_frsize, 0)
        self.assertLessEqual(available.inodes, filesystem.f_files)
        report = budget.evaluate(policy, sample, now=int(time.time()))
        self.assertEqual(len(report['checks']), 1)
        self.assertEqual(report['checks'][0]['roles'], list(budget.ROLES))
        self.assertEqual(report['checks'][0]['required'], space(344, 38))

    def test_cli_outputs_role_only_evidence_and_holds_on_missing_directory(self):
        self.file.write_text(json.dumps(self.raw), encoding='utf-8')
        result = self._check_cli()
        self.assertEqual(result.stderr, '')
        report = json.loads(result.stdout)
        self.assertEqual(result.returncode, 0 if report['optional_admissions'] else 1)
        self.assertEqual(report['checks'][0]['roles'], list(budget.ROLES))
        self.assertNotIn(str(self.root), result.stdout)
        (self.root / 'backup_scratch').rmdir()
        result = self._check_cli()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout), {
            'optional_admissions': False, 'role': 'backup_scratch', 'status': 'path_unavailable',
        })

    def test_real_unix_socket_is_neither_policy_nor_storage_directory(self):
        address = self.root / 's'
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(str(address))
            server.listen()
            with self.assertRaises((OSError, ValueError)):
                budget.load_policy(address)
            self.raw['paths']['postgres_wal']['directory'] = str(address)
            with self.assertRaises(budget.StorageUnavailable) as raised:
                budget.sample(budget.parse_policy(self.raw))
        self.assertEqual(raised.exception.args, ('postgres_wal', 'path_unavailable'))

    def test_file_boundary_rejects_symlink_fifo_oversize_and_duplicate_keys(self):
        self.file.write_text(json.dumps(self.raw), encoding='utf-8')
        link = self.root / 'link'
        link.symlink_to(self.file)
        with self.assertRaises(OSError):
            budget.load_policy(link)
        fifo = self.root / 'fifo'
        os.mkfifo(fifo)
        with self.assertRaises(ValueError):
            budget.load_policy(fifo)
        for content in (b' ' * (budget.MAX_CONFIG_BYTES + 1), b'{"paths":{},"paths":{}}', b'\xff'):
            self.file.write_bytes(content)
            with self.assertRaises(ValueError):
                budget.load_policy(self.file)

    def test_real_device_mismatch_holds(self):
        wrong_device = self.device + 1
        self.raw['paths']['postgres_wal']['device'] = wrong_device
        self.raw['devices'][str(wrong_device)] = reserve(self.now)
        with self.assertRaises(budget.StorageUnavailable) as raised:
            budget.sample(budget.parse_policy(self.raw))
        self.assertEqual(raised.exception.args, ('postgres_wal', 'device_mismatch'))

    def test_shared_device_uses_minimum_available_even_if_roles_report_different_counters(self):
        measurements = [
            SimpleNamespace(f_flag=0, f_frsize=16, f_bavail=blocks, f_blocks=100,
                            f_favail=inodes, f_files=100)
            for blocks, inodes in ((50, 80), (20, 80), (40, 60), (30, 70))
        ]
        with patch.object(budget.os, 'fstatvfs', side_effect=measurements):
            sample = budget.sample(budget.parse_policy(self.raw))
        self.assertEqual(sample.devices, {self.device: budget.Space(320, 60)})

    def test_read_only_and_unknown_inode_filesystems_hold(self):
        base = {'f_flag': 0, 'f_frsize': 16, 'f_bavail': 50, 'f_blocks': 100,
                'f_favail': 50, 'f_files': 100}
        cases = [({'f_flag': os.ST_RDONLY}, 'read_only_mount'),
                 ({'f_favail': -1}, 'unusable_filesystem_counters'),
                 ({'f_files': 0, 'f_favail': 0}, 'unusable_filesystem_counters')]
        policy = budget.parse_policy(self.raw)
        for fields, reason in cases:
            with self.subTest(reason=reason), patch.object(budget.os, 'fstatvfs',
                                                          return_value=SimpleNamespace(**(base | fields))):
                with self.assertRaises(budget.StorageUnavailable) as raised:
                    budget.sample(policy)
                self.assertEqual(raised.exception.args, ('postgres_data', reason))

    def test_strict_headroom_applies_to_bytes_inodes_and_all_quota_domains(self):
        self._quota(('postgres_data', 'postgres_wal'), space(350, 38))
        policy = budget.parse_policy(self.raw)
        evidence = self._evidence(policy, budget.Space(10000, 1000))
        report = budget.evaluate(policy, evidence, now=self.now)
        self.assertFalse(report['optional_admissions'])
        self.assertEqual([check['status'] for check in report['checks']],
                         ['headroom_available', 'insufficient_headroom'])
        self.assertEqual(report['checks'][1]['roles'], ['postgres_data', 'postgres_wal'])
        self.raw['quotas']['project']['available'] = space(345, 39)
        policy = budget.parse_policy(self.raw)
        self.assertTrue(budget.evaluate(policy, evidence, now=self.now)['optional_admissions'])
        evidence = self._evidence(policy, budget.Space(344, 1000))
        self.assertFalse(budget.evaluate(policy, evidence, now=self.now)['optional_admissions'])

    def test_remaining_quota_domains_are_checked_independently_on_one_device(self):
        self._quota(('postgres_data', 'postgres_wal'), space(345, 39))
        self._quota(('postgres_wal', 'docker_storage'), space(325, 39), name='docker-project')
        policy = budget.parse_policy(self.raw)
        report = budget.evaluate(policy, self._evidence(policy, budget.Space(2000, 200)), now=self.now)
        self.assertFalse(report['optional_admissions'])
        self.assertEqual([(check['id'], check['status']) for check in report['checks'][1:]],
                         [('docker-project', 'insufficient_headroom'), ('project', 'headroom_available')])

    def test_missing_stale_future_and_changed_storage_samples_hold(self):
        policy = budget.parse_policy(self.raw)
        evidence = self._evidence(policy, budget.Space(345, 39))
        self.assertEqual(budget.evaluate(policy, None, now=self.now)['status'], 'missing_sample')
        self.assertTrue(budget.evaluate(policy, evidence, now=self.now + 10)['optional_admissions'])
        for now in (self.now + 11, self.now - 1):
            self.assertEqual(budget.evaluate(policy, evidence, now=now)['status'], 'stale_sample')
        for partial in (replace(evidence, devices={}), replace(evidence, locations=evidence.locations[:1])):
            self.assertEqual(budget.evaluate(policy, partial, now=self.now)['status'], 'sample_topology_mismatch')
        self.raw['paths']['backup_scratch']['directory'] = str(self.root / 'other-directory')
        changed = budget.parse_policy(self.raw)
        self.assertEqual(budget.evaluate(changed, evidence, now=self.now)['status'], 'sample_topology_mismatch')

    def test_stale_reserve_policy_and_quota_sample_hold_even_with_free_space(self):
        self._quota(('postgres_data',), space(900, 100), sampled_at=self.now - 11)
        self.raw['devices'][str(self.device)]['measured_at'] = self.now - 101
        policy = budget.parse_policy(self.raw)
        report = budget.evaluate(policy, self._evidence(policy, budget.Space(1000, 1000)), now=self.now)
        self.assertFalse(report['optional_admissions'])
        self.assertEqual([check['status'] for check in report['checks']],
                         ['stale_reserve_evidence', 'stale_quota_evidence'])

    def test_unbounded_unknown_and_missing_policy_values_are_rejected(self):
        before = json.dumps(self.raw)
        for key, value in (('schema_version', True), ('sample_max_age_seconds', 0),
                           ('policy_max_age_seconds', float('inf')), ('quotas', {'invented': {}}),
                           ('paths', {}), ('devices', {})):
            raw = json.loads(before)
            raw[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                budget.parse_policy(raw)
        self.raw['devices'][str(self.device)]['replay_daily_growth'] = space(budget.MAX_COUNT, 1)
        with self.assertRaises(ValueError):
            budget.parse_policy(self.raw)

    def test_multiple_real_device_policies_must_cover_roles_and_quota_boundaries(self):
        separate = self.device + 1
        self.raw['paths']['backup_scratch']['device'] = separate
        self.raw['devices'][str(separate)] = reserve(self.now)
        policy = budget.parse_policy(self.raw)
        evidence = budget.Sample(self.now, policy.locations,
                                 {self.device: budget.Space(500, 50), separate: budget.Space(345, 39)})
        report = budget.evaluate(policy, evidence, now=self.now)
        self.assertTrue(report['optional_admissions'])
        self.assertEqual([row['roles'] for row in report['checks']],
                         [list(budget.ROLES[:3]), ['backup_scratch']])
        self._quota(('docker_storage', 'backup_scratch'), space(900, 90))
        with self.assertRaises(ValueError):
            budget.parse_policy(self.raw)


if __name__ == '__main__':
    unittest.main()
