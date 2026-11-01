import plistlib
from pathlib import Path
import unittest

from tools.install_dev_tunnel import tunnel_agent


class DevTunnelTest(unittest.TestCase):
    def test_service_is_restartable_and_uses_configured_loopback_ports(self):
        agent = tunnel_agent('operator@server.example', 18001, 18002, Path('/tmp/dentro-logs'))
        self.assertEqual(plistlib.loads(plistlib.dumps(agent)), agent)
        self.assertTrue(agent['KeepAlive'])
        self.assertTrue(agent['RunAtLoad'])
        arguments = agent['ProgramArguments']
        self.assertNotIn('-f', arguments)
        self.assertIn('127.0.0.1:18001:127.0.0.1:18002', arguments)
        self.assertEqual(arguments[-1], 'operator@server.example')
        for option in ('BatchMode=yes', 'ExitOnForwardFailure=yes', 'ConnectTimeout=10',
                       'ServerAliveInterval=15', 'ServerAliveCountMax=3'):
            self.assertIn(option, arguments)

    def test_invalid_external_configuration_is_rejected(self):
        for host in ('', '-unexpected-option', 'host with spaces', None):
            with self.subTest(host=host), self.assertRaises(ValueError):
                tunnel_agent(host, 18001, 18002, Path('/tmp/logs'))
        for port in (0, 65536, True, '18001'):
            with self.subTest(port=port), self.assertRaises(ValueError):
                tunnel_agent('server.example', port, 18002, Path('/tmp/logs'))
        with self.assertRaises(ValueError):
            tunnel_agent('server.example', 18001, 18002, Path('relative'))
