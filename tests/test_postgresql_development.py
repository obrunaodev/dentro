"""Validate local PostgreSQL isolation without starting any services."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which('docker'), 'Docker Compose is required')
class PostgreSQLDevelopmentTest(unittest.TestCase):
    def config(self, project, **values):
        environment={key:value for key,value in os.environ.items() if not key.startswith('DENTRO_POSTGRES_')}
        environment.update(DENTRO_POSTGRES_PASSWORD='configuration-only',**values)
        result=subprocess.run(['docker','compose','--env-file',os.devnull,'-p',project,'-f',
            str(Path(__file__).resolve().parents[1]/'compose.postgres.yaml'),'config','--format','json'],
            env=environment,capture_output=True,text=True,check=True,timeout=20)
        return json.loads(result.stdout)

    def test_local_database_is_loopback_only_and_persistent(self):
        config=self.config('dentro-development-config')
        self.assertEqual(set(config['services']),{'postgres'})
        service=config['services']['postgres']
        self.assertEqual(service['image'],'postgres:16-alpine')
        self.assertEqual(service['ports'][0]['host_ip'],'127.0.0.1')
        self.assertEqual(service['ports'][0]['published'],'55432')
        self.assertEqual(service['volumes'][0]['type'],'volume')
        self.assertEqual(service['environment']['POSTGRES_INITDB_ARGS'],'--data-checksums')

    def test_test_instance_has_a_distinct_volume_database_and_port(self):
        development=self.config('dentro-development-config')
        tests=self.config('dentro-tests-config',DENTRO_POSTGRES_DATABASE='dentro_test',DENTRO_POSTGRES_PORT='55433')
        self.assertNotEqual(development['volumes']['postgres_data']['name'],tests['volumes']['postgres_data']['name'])
        self.assertEqual(tests['services']['postgres']['environment']['POSTGRES_DB'],'dentro_test')
        self.assertEqual(tests['services']['postgres']['ports'][0]['published'],'55433')
