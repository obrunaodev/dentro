"""Real container and same-origin acceptance probes; no mocked database."""
import json
import os
import subprocess
import unittest
from urllib.request import urlopen


class RuntimeTests(unittest.TestCase):
    def test_same_origin_postgresql_health(self):
        with urlopen('http://127.0.0.1:18122/api/health', timeout=8) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(json.load(response), {'status': 'ready', 'database': 'postgresql'})

    def test_browser_entry(self):
        with urlopen('http://127.0.0.1:18122/', timeout=5) as response:
            html = response.read().decode()
            self.assertIn('lang="pt-BR"', html)
            self.assertIn('/assets/', html)
            self.assertNotIn('DATABASE_', html)

    def test_missing_dsn_fails_startup(self):
        result = subprocess.run(['docker', 'run', '--rm', '--network', 'none',
                                 'dentro-rebuild-b12-api:local'],
                                capture_output=True, text=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('PostgreSQL configuration is required', result.stderr)

    def test_non_postgresql_dsn_fails_startup(self):
        result = subprocess.run(['docker', 'run', '--rm', '--network', 'none',
                                 '-e', 'DATABASE_DSN=sqlite:///tmp/fallback.db',
                                 '-e', 'DATABASE_PASSWORD_FILE=/missing',
                                 'dentro-rebuild-b12-api:local'],
                                capture_output=True, text=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Invalid PostgreSQL configuration', result.stderr)


    def test_reserved_dsn_option_fails_startup(self):
        result = subprocess.run(['docker', 'run', '--rm', '--network', 'none',
                                 '-e', 'DATABASE_DSN=host=127.0.0.1 port=5432 dbname=dentro_vps user=dentro_vps_app connect_timeout=99',
                                 '-e', 'DATABASE_PASSWORD_FILE=/etc/hostname',
                                 'dentro-rebuild-b12-api:local'],
                                capture_output=True, text=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Invalid PostgreSQL application identity', result.stderr)

    def test_unreachable_postgresql_fails_startup(self):
        result = subprocess.run(['docker', 'run', '--rm', '--network', 'none',
                                 '-e', 'DATABASE_DSN=host=127.0.0.1 port=5432 dbname=dentro_vps user=dentro_vps_app',
                                 '-e', 'DATABASE_PASSWORD_FILE=/run/secrets/vps_app_password',
                                 '-v', os.environ['VPS_APP_PASSWORD_FILE'] + ':/run/secrets/vps_app_password:ro',
                                 'dentro-rebuild-b12-api:local'],
                                capture_output=True, text=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('PostgreSQL is unavailable', result.stderr)
        self.assertNotIn('connection refused', result.stderr.lower())


if __name__ == '__main__':
    unittest.main()
