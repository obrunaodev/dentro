"""Exercise institution boundaries with explicitly synthetic source records."""
import base64
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

from rebuild.institutions.normalize import ENUMS, EvidenceHTML, normalize
from rebuild.institutions.source import decode, fetch
from rebuild.core.encoding import canonical, digest
from rebuild.core.urls import source_url


def selector(tag, attrs, value='text'):
    return {'tag': tag, 'attrs': attrs, 'value': value, 'occurrence': 0}


def fixture():
    registry = {'schema_version': 1, 'sources': [{'key': 'synthetic', 'url': 'https://directory.example.gov.br/list',
        'format': 'html', 'decoding': 'utf-8', 'provider': 'synthetic-directory'}],
        'provider_authority': [{'provider': 'synthetic-directory', 'basis': 'Synthetic test fixture only'}], 'records': []}
    for suffix in ('a', 'b'):
        registry['records'].append({'provider': 'synthetic-directory',
            'native_id': 'https://directory.example.gov.br/records/' + suffix, 'identity_kind': 'record_uri',
            'source_key': 'synthetic', 'locator': {'format': 'html', 'name': selector('a', {'href': '/records/' + suffix}),
                'identity_attribute': 'href', 'proofs': []}, 'attributes': {field: 'unknown' for field in ENUMS},
            'jurisdiction_id': None, 'jurisdiction_basis': 'not_asserted', 'classification_evidence': [],
            'provenance_kind': 'directory_member', 'discovery_status': 'unqualified_seed'})
    raw = b'<html><body><a href="/records/a">Synthetic same name</a><a href="/records/b">Synthetic same name</a></body></html>'
    capture = {'schema_version': 1, 'registry_sha256': digest(canonical(registry)), 'documents': [
        {'source_key': 'synthetic', 'url': registry['sources'][0]['url'], 'sha256': digest(raw),
         'raw_base64': base64.b64encode(raw).decode(), 'content_type': 'text/html; charset=utf-8',
         'retrieved_at': datetime.now(timezone.utc).isoformat(), 'etag': None, 'last_modified': None}]}
    return capture, registry


def revised(capture, registry, raw=None):
    result = deepcopy(capture)
    result['registry_sha256'] = digest(canonical(registry))
    if raw is not None:
        result['documents'][0]['raw_base64'] = base64.b64encode(raw).decode()
        result['documents'][0]['sha256'] = digest(raw)
    return result


def canonical_profile_fixture(profile_html, *, directory_html=None, target='https://directory.example.gov.br/records/a'):
    capture, registry = fixture()
    registry['records'] = registry['records'][:1]
    registry['sources'][0]['url'] = capture['documents'][0]['url'] = target
    row = registry['records'][0]
    row['native_id'] = target
    row['locator'] = {'format': 'html', 'name': selector('h1', {'class': 'title'}),
                      'canonical_link': True, 'proofs': [],
                      'membership': [{'source_key': 'directory', 'selector': selector('a', {})}]}
    directory = dict(registry['sources'][0], key='directory', url='https://directory.example.gov.br/list')
    registry['sources'].append(directory)
    raw = directory_html or ('<html><body><a href="/records/a">Institute A</a></body></html>').encode()
    capture['documents'].append(dict(capture['documents'][0], source_key=directory['key'], url=directory['url'],
                                     raw_base64=base64.b64encode(raw).decode(), sha256=digest(raw)))
    return revised(capture, registry, profile_html.encode()), registry


def profile_html(links, *, body='<h1 class="title">Institute A</h1>'):
    return f'<html><head>{links}</head><body>{body}</body></html>'


class CanonicalProfileTests(unittest.TestCase):
    canonical = '<link rel="canonical" href="https://directory.example.gov.br/records/a" />'

    def test_separate_heading_and_canonical_link_keep_the_exact_provider_key(self):
        for link in (self.canonical, self.canonical.replace(' />', '>')):
            capture, registry = canonical_profile_fixture(profile_html(link))
            result = normalize(capture, registry)
            row, = result['records']
            expected = digest(b'synthetic-directory\0https://directory.example.gov.br/records/a')
            self.assertEqual((row['institution_id'], row['name']), ('institution:' + expected, 'Institute A'))
            capture['documents'][0]['retrieved_at'] = (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat()
            self.assertEqual(normalize(capture, registry)['snapshot_digest'], result['snapshot_digest'])

    def test_requires_one_canonical_link_in_head_without_ambiguity_or_base(self):
        for links in ('', self.canonical * 2, '<base href="https://unrelated.gov.br/">' + self.canonical,
                      self.canonical.replace('rel="canonical"', 'rel="canonical" rel="alternate"'),
                      self.canonical.replace('rel="canonical"', 'rel="canonical alternate"'),
                      self.canonical.replace('href=', 'href="/wrong" href='),
                      '</head><head>' + self.canonical,
                      '<template>' + self.canonical + '</template>'):
            capture, registry = canonical_profile_fixture(profile_html(links))
            with self.subTest(links=links), self.assertRaisesRegex(ValueError, 'canonical link'):
                normalize(capture, registry)
        capture, registry = canonical_profile_fixture(
            profile_html('', body=self.canonical + '<h1 class="title">Institute A</h1>'))
        with self.assertRaisesRegex(ValueError, 'canonical link'):
            normalize(capture, registry)

    def test_canonical_is_exact_absolute_clean_capture_uri(self):
        canonical_url = 'https://directory.example.gov.br/records/a'
        for href in ('/records/a', '//directory.example.gov.br/records/a', 'http://directory.example.gov.br/records/a',
                     'https://other.gov.br/records/a', 'https://directory.example.gov.br/records/b',
                     canonical_url + '/', canonical_url + '#', canonical_url + '?ref=direct'):
            capture, registry = canonical_profile_fixture(profile_html(self.canonical.replace(canonical_url, href)))
            with self.subTest(href=href), self.assertRaisesRegex(ValueError, 'exact captured HTTPS profile URI'):
                normalize(capture, registry)
        queried = canonical_url + '?ref=direct'
        capture, registry = canonical_profile_fixture(
            profile_html(self.canonical.replace(canonical_url, queried)), target=queried)
        with self.assertRaisesRegex(ValueError, 'exact captured HTTPS profile URI'):
            normalize(capture, registry)

    def test_directory_and_profile_must_agree_on_exact_record(self):
        for raw in (b'<html><body><a href="/records/b">Institute A</a></body></html>',
                    b'<html><body><a href="/records/a">Institute B</a></body></html>',
                    b'<html><head><base href="https://other.gov.br/"></head><body>'
                    b'<a href="/records/a">Institute A</a></body></html>'):
            capture, registry = canonical_profile_fixture(profile_html(self.canonical), directory_html=raw)
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, 'membership'):
                normalize(capture, registry)
        duplicate_heading = '<h1 class="title">Institute A</h1><h1 class="title">Institute B</h1>'
        capture, registry = canonical_profile_fixture(profile_html(self.canonical, body=duplicate_heading))
        with self.assertRaisesRegex(ValueError, 'locator absent or ambiguous'):
            normalize(capture, registry)

    def test_canonical_opt_in_cannot_remove_required_membership_or_override_legacy_locator(self):
        for invalid in ({'membership': []}, {'canonical_link': 1}, {'identity_attribute': 'href'},
                        {'name': selector('a', {'href': '/records/a'})}):
            capture, registry = canonical_profile_fixture(profile_html(self.canonical))
            registry['records'][0]['locator'].update(invalid)
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'Canonical profile evidence'):
                normalize(revised(capture, registry), registry)


class InstitutionTests(unittest.TestCase):
    def test_homonyms_and_same_host_paths_keep_distinct_ids(self):
        capture, registry = fixture()
        rows = normalize(capture, registry)['records']
        self.assertEqual(len({row['institution_id'] for row in rows}), 2)
        self.assertEqual(len({row['name'] for row in rows}), 1)
        self.assertTrue(all(row['jurisdiction_id'] is None for row in rows))
        self.assertTrue(all(row['power'] == 'unknown' for row in rows))

    def test_rename_keeps_provider_identity(self):
        capture, registry = fixture()
        before = normalize(capture, registry)['records']
        raw = base64.b64decode(capture['documents'][0]['raw_base64']).replace(b'Synthetic same name', b'Synthetic renamed', 1)
        after = normalize(revised(capture, registry, raw), registry)['records']
        self.assertEqual([row['institution_id'] for row in before], [row['institution_id'] for row in after])
        self.assertEqual(sum(a['name'] != b['name'] for a, b in zip(before, after)), 1)

    def test_duplicate_native_ids_fail_even_with_different_labels(self):
        capture, registry = fixture()
        registry['records'].append(deepcopy(registry['records'][0]))
        with self.assertRaisesRegex(ValueError, 'Duplicate provider-native'):
            normalize(revised(capture, registry), registry)

    def test_scalar_identity_is_derived_from_source(self):
        capture, registry = fixture()
        registry['records'] = registry['records'][:1]
        row = registry['records'][0]
        row['native_id'], row['identity_kind'] = '123', 'native_code'
        row['locator']['identity'] = selector('body', {}, 'class')
        row['locator']['identity_pattern'] = r'(?:^|\s)page-id-([0-9]+)(?:\s|$)'
        raw = b'<html><body class="page-id-123"><a href="/records/a">Synthetic record</a></body></html>'
        normalize(revised(capture, registry, raw), registry)
        row['native_id'] = '456'
        with self.assertRaisesRegex(ValueError, 'identity differs'):
            normalize(revised(capture, registry, raw), registry)

    def test_structured_proof_rejects_boolean_for_integer_zero(self):
        capture, registry = fixture()
        registry['sources'][0]['format'] = 'json'
        registry['records'] = registry['records'][:1]
        row = registry['records'][0]
        row['native_id'], row['identity_kind'] = '123', 'native_code'
        row['locator'] = {'format': 'json', 'name': ['record', 'name'], 'identity': ['record', 'id'],
                          'proofs': [[['service', 'code'], 0]]}
        capture['documents'][0]['content_type'] = 'application/json'
        payload = {'record': {'id': '123', 'name': 'Synthetic structured record'}, 'service': {'code': 0}}
        normalize(revised(capture, registry, canonical(payload)), registry)
        payload['service']['code'] = False
        with self.assertRaisesRegex(ValueError, 'Provider classification proof mismatch'):
            normalize(revised(capture, registry, canonical(payload)), registry)

    def test_hash_source_membership_and_registry_revision(self):
        capture, registry = fixture()
        variants = [deepcopy(capture) for _ in range(4)]
        variants[0]['documents'][0]['sha256'] = '0' * 64
        variants[1]['documents'].append(deepcopy(variants[1]['documents'][0]))
        variants[2]['documents'] = []
        variants[3]['registry_sha256'] = '0' * 64
        for candidate in variants:
            with self.subTest(candidate=candidate.keys()), self.assertRaises(ValueError):
                normalize(candidate, registry)

    def test_unsafe_record_urls_rejected(self):
        unsafe = ['http://127.0.0.1/admin', 'https://[::1]/a', 'https://localhost/a',
                  'https://localhost.localdomain/a', 'https://user:password@example.gov.br/a',
                  'https://directory.example.gov.br:444/a', 'javascript:alert(1)', 'file:///tmp/a',
                  'data:text/html,a', 'https://169.254.169.254/a']
        for url in unsafe:
            capture, registry = fixture()
            registry['records'] = registry['records'][:1]
            row = registry['records'][0]
            row['native_id'] = url
            row['locator']['name']['attrs']['href'] = url
            raw = ('<html><body><a href="' + url + '">Synthetic record</a></body></html>').encode()
            with self.subTest(url=url), self.assertRaises(ValueError):
                normalize(revised(capture, registry, raw), registry)

    def test_malformed_and_truncated_html_rejected(self):
        pages = ['<html><body><a href="/a">row</a>', '<html><body></html></body>', '</body></html>',
                 '<html><body></body></body></html>', '<html><body>' + '<div>' * 65 + '</body></html>']
        for raw in pages:
            with self.subTest(raw=raw[:60]), self.assertRaises(ValueError):
                EvidenceHTML(raw)
        capture, registry = fixture()
        raw = b'<html><body><a href="/records/a" href="/records/a">Synthetic</a></body></html>'
        registry['records'] = registry['records'][:1]
        with self.assertRaisesRegex(ValueError, 'Ambiguous institution'):
            normalize(revised(capture, registry, raw), registry)

    def test_classification_requires_evidence_and_no_municipal_judiciary(self):
        capture, registry = fixture()
        row = registry['records'][0]
        row['attributes']['power'] = 'executive'
        with self.assertRaisesRegex(ValueError, 'lacks reviewed evidence'):
            normalize(revised(capture, registry), registry)
        row['attributes'].update(government_level='municipal', power='judiciary')
        with self.assertRaisesRegex(ValueError, 'Municipal judiciary'):
            normalize(revised(capture, registry), registry)
        row['attributes']['power'] = 'independent'
        with self.assertRaisesRegex(ValueError, 'classification'):
            normalize(revised(capture, registry), registry)

    def test_metadata_replay_does_not_change_content_identity(self):
        capture, registry = fixture()
        original = normalize(capture, registry)
        capture['documents'][0]['retrieved_at'] = (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat()
        replay = normalize(capture, registry)
        self.assertEqual(original['snapshot_digest'], replay['snapshot_digest'])
        self.assertEqual(original['records'], replay['records'])

    def test_provider_namespace_cannot_be_remapped(self):
        capture, registry = fixture()
        registry['provider_authority'].append({'provider': 'other-provider', 'basis': 'Synthetic fixture'})
        registry['records'][0]['provider'] = 'other-provider'
        with self.assertRaisesRegex(ValueError, 'differs from source namespace'):
            normalize(revised(capture, registry), registry)

    def test_cross_document_membership_binds_target_and_name(self):
        capture, registry = fixture()
        registry['records'] = registry['records'][:1]
        raw = b'<html><body><a href="https://directory.example.gov.br/list">Synthetic same name</a></body></html>'
        registry['sources'].append({'key': 'directory', 'url': 'https://directory.example.gov.br/directory',
            'format': 'html', 'decoding': 'utf-8', 'provider': 'synthetic-directory'})
        document = deepcopy(capture['documents'][0])
        document.update(source_key='directory', url=registry['sources'][-1]['url'],
                        raw_base64=base64.b64encode(raw).decode(), sha256=digest(raw))
        capture['documents'].append(document)
        registry['records'][0]['locator']['membership'] = [{'source_key': 'directory',
            'selector': selector('a', {'href': registry['sources'][0]['url']})}]
        normalize(revised(capture, registry), registry)
        for broken in (raw.replace(b'/list', b'/missing'), raw.replace(b'Synthetic same name', b'Different institution')):
            candidate = revised(capture, registry)
            candidate['documents'][-1].update(raw_base64=base64.b64encode(broken).decode(), sha256=digest(broken))
            with self.assertRaises(ValueError):
                normalize(candidate, registry)

    def test_transport_rejects_redirect_encoding_and_premature_eof(self):
        class Response:
            status = 200
            length = 5

            def getheader(self, name, default=None):
                return {'Content-Type': 'text/html'}.get(name, default)

            def read1(self, size):
                return b''

        response = Response()
        with patch('rebuild.institutions.source.PublicHTTPS') as transport:
            transport.return_value.getresponse.return_value = response
            with self.assertRaises(ValueError):
                fetch({'url': 'https://directory.example.gov.br/list'}, __import__('time').monotonic() + 10)
            self.assertTrue(transport.return_value.close.called)
            response.status = 302
            with self.assertRaisesRegex(ValueError, 'no redirect'):
                fetch({'url': 'https://directory.example.gov.br/list'}, __import__('time').monotonic() + 10)

    def test_schema_type_format_and_timestamps(self):
        capture, registry = fixture()
        for field, value in [('format', 'other'), ('decoding', 'utf-16')]:
            candidate = deepcopy(registry)
            candidate['sources'][0][field] = value
            with self.assertRaises(ValueError):
                normalize(revised(capture, candidate), candidate)
        capture['schema_version'] = True
        with self.assertRaises(ValueError):
            normalize(capture, registry)
        capture['schema_version'] = 1
        for timestamp in ['2026-11-16T18:00:00', (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()]:
            capture['documents'][0]['retrieved_at'] = timestamp
            with self.assertRaises(ValueError):
                normalize(capture, registry)
        with self.assertRaises(ValueError):
            decode(b'{"duplicate":1,"duplicate":2}')

    def test_public_source_urls_and_nonpublic_dns(self):
        for url in ['http://example.gov.br/', 'https://localhost/', 'https://10.0.0.1/', 'https://[::1]/']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                source_url(url)
        with patch('rebuild.institutions.source.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('127.0.0.1', 443))]):
            with self.assertRaisesRegex(ValueError, 'Nonpublic source'):
                fetch({'url': 'https://directory.example.gov.br/list'}, __import__('time').monotonic() + 10)


if __name__ == '__main__':
    unittest.main()
