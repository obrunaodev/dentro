"""Replay real official roster and HTTPS profile evidence without writing authority state."""

import base64
from copy import deepcopy
import gzip
from pathlib import Path
from unittest import TestCase

from rebuild.institutions.directory_capture import policies
from rebuild.institutions.directory_html import ListingError, enumerate_listing
from rebuild.institutions.normalize import normalize
from rebuild.institutions.source import decode
from rebuild.core.encoding import canonical, digest


_EVIDENCE = Path(__file__).resolve().parents[2]/'docs/verification/dentro-rebuild/evidence/cgu-registry-20261118'
_LEGACY = 'http://www.gov.br/cgu/pt-br/'
_PROFILE = 'https://www.gov.br/cgu/pt-br'
_NAME = 'Controladoria-Geral da União'


class CguRegistryTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.registry = decode((_EVIDENCE/'registry.json').read_bytes())
        cls.capture = decode(gzip.decompress((_EVIDENCE/'capture.json.gz').read_bytes()))
        cls.snapshot = normalize(cls.capture,cls.registry)
        cls.record, = cls.snapshot['records']
        cls.directory = policies()['gov-br-executive-directory']
        cls.roster = cls.snapshot['documents']['roster']['text']
        cls.members = enumerate_listing(cls.roster,cls.directory)
        cls.member, = [item for item in cls.members if item['name']==_NAME]

    def test_real_directory_and_profile_preserve_distinct_exact_ids(self):
        self.assertEqual(len(self.members),40)
        self.assertEqual(self.member['native_id'],_LEGACY)
        self.assertEqual((self.record['name'],self.record['native_id']),(_NAME,_PROFILE))
        self.assertNotEqual(self.member['institution_id'],self.record['institution_id'])
        self.assertEqual((self.record['government_level'],self.record['power']),('federal','executive'))
        self.assertIsNone(self.record['jurisdiction_id'])
        self.assertEqual(self.record['discovery_status'],'unqualified_seed')

    def test_roster_refuses_unaccounted_links_and_wrong_portal_host(self):
        for markup in (f'<a href="{_LEGACY}">{_NAME}</a><a href="https://www.gov.br/sibling">Outro</a>',
                       '<a href="https://unrelated.gov.br/cgu/pt-br">'+_NAME+'</a>'):
            original = f'<a href="{_LEGACY}" target="_blank">{_NAME}</a>'
            changed = self.roster.replace(original,markup)
            self.assertNotEqual(changed,self.roster)
            with self.subTest(markup=markup), self.assertRaises(ListingError):
                enumerate_listing(changed,self.directory)

    def test_seed_requires_the_exact_separate_https_capture_and_bytes(self):
        for change in ('wrong_path','different_body','missing_capture','not_opted_in','wrong_key'):
            capture,registry = deepcopy(self.capture),deepcopy(self.registry)
            alias = next(item for item in capture['documents'] if item['source_key']=='legacy-upgrade')
            spec = next(item for item in registry['sources'] if item['key']=='legacy-upgrade')
            member, = registry['records'][0]['locator']['membership']
            if change=='wrong_path':
                alias['url'] = spec['url'] = _PROFILE+'/sibling'
            elif change=='different_body':
                raw = base64.b64decode(alias['raw_base64'])+b'\n'
                alias.update(raw_base64=base64.b64encode(raw).decode(),sha256=digest(raw))
            elif change=='missing_capture':
                capture['documents'].remove(alias)
            elif change=='not_opted_in':
                del member['https_upgrade_source_key']
            else:
                member['https_upgrade_source_key'] = 'profile'
            capture['registry_sha256'] = digest(canonical(registry))
            with self.subTest(change=change), self.assertRaises(ValueError):
                normalize(capture,registry)

    def test_template_base_must_be_unique_pinned_and_inside_profile(self):
        base = self.registry['records'][0]['locator']['profile_base_url']
        markup = f'<base href="{base}" />'.encode()
        for substitute in (b'',markup*2,b'<base href="https://www.gov.br/other/" />',
                           b'<base href="https://unrelated.gov.br/cgu/pt-br/" />'):
            capture = deepcopy(self.capture)
            for page in (doc for doc in capture['documents'] if doc['source_key']!='roster'):
                raw = base64.b64decode(page['raw_base64']).replace(markup,substitute)
                page.update(raw_base64=base64.b64encode(raw).decode(),sha256=digest(raw))
            with self.subTest(substitute=substitute),self.assertRaisesRegex(ValueError,'base policy'):
                normalize(capture,self.registry)
