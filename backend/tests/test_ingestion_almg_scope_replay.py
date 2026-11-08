"""Check extracted official roles against a separately retained partial act."""
import gzip
import json
from pathlib import Path
import unittest

from app.ingestion_event_scope_resolution import resolve_role_scopes
from app.ingestion_events import extract_official_events
from app.ingestion_role_facts import extract_role_facts

ROOT = Path(__file__).resolve().parents[2]


class OfficialPartialScopeTest(unittest.TestCase):
    def test_official_opening_and_act_resolve_eleven_roles(self):
        pages = json.loads(gzip.decompress((ROOT / 'backend/tests/fixtures/almg-opening-layout-pages.json.gz').read_bytes()))
        reference = json.loads((ROOT / 'backend/reference_data/it_research.json').read_text())
        roles, previous = [], None
        for page in pages:
            document = {'url': 'https://mediaserver.almg.gov.br/acervo/728/543/1728543.pdf',
                        'sha256': '23e4a458d44f1c053f0ef2185965382f9f97b6b03ad50a07716192e38987d107', 'pages': [page]}
            roles.extend(extract_role_facts(document, reference, [{'code': 'MG', 'name': 'Minas Gerais'}],
                                            previous_page=previous, include_unconfirmed=True))
            previous = page
        receipt = json.loads((ROOT / 'docs/verification/ingestion-v2-c12-almg-homologation.json').read_text())
        act = {'url': receipt['url'], 'sha256': receipt['source_sha256'], 'pages': [
            {'page': receipt['page'], 'text': receipt['passage'], 'validation': {'accepted': True}}]}
        event, = extract_official_events(act, [], '2024-06-04')
        self.assertEqual(event['scope'], 'unresolved')
        scoped = [{'id': role['id'], 'title': role['title'], 'evidence': role['evidence']['title']} for role in roles]
        result, = resolve_role_scopes([event], scoped)
        titles = {role['title'] for role in roles if role['id'] in result['subjects']}
        self.assertEqual(result['scope'], 'roles')
        self.assertEqual(len(titles), 11)
        self.assertTrue(any(title.endswith(' 204') for title in titles))
        self.assertTrue(any(title.endswith(' 205') for title in titles))
        self.assertFalse(any(title.endswith(' 208') for title in titles))
        self.assertEqual(resolve_role_scopes([event], scoped[:2]), [event])
