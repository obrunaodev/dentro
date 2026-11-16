import copy
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('finalize', Path(__file__).resolve().parents[2] / 'tools/st16_resume3_finalize.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ResumeFinalizeTests(unittest.TestCase):
    def test_only_the_named_read_only_retry_is_accepted(self):
        info = {'State': {'Running': False}, 'Image': module.IMAGE,
                'HostConfig': {'NetworkMode': 'none', 'NanoCpus': 500000000,
                               'Memory': 134217728, 'ReadonlyRootfs': True},
                'Config': {'Cmd': ['pg_amcheck', '-h', '/socket', '-U', 'dentro', '-d', 'dentro',
                                   '--verbose', '--heapallindexed', '-i', module.TARGET],
                           'Env': ['PGOPTIONS=-c default_transaction_read_only=on']},
                'Mounts': [{'Type': 'bind', 'Source': str(module.ROOT/'socket'), 'Destination': '/socket'},
                           {'Type': 'volume', 'Destination': '/var/lib/postgresql/data'}]}
        plan = {'pending_objects': [{'kind': 'other', 'entry': {'pattern': str(i)}} for i in range(419)]}
        plan['pending_objects'][418] = {'kind': 'index', 'entry': {'pattern': module.TARGET}}
        self.assertEqual(module.validate(info, plan), 418)
        for section, key, value in [('State', 'Running', True), ('HostConfig', 'NetworkMode', 'bridge'),
                                    ('Config', 'Env', []), ('Config', 'Cmd', ['pg_amcheck'])]:
            altered = copy.deepcopy(info)
            altered[section][key] = value
            with self.assertRaises(ValueError):
                module.validate(altered, plan)


if __name__ == '__main__':
    unittest.main()
