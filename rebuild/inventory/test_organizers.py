"""Protect the organizer research format and its exact-host lookup."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from rebuild.inventory.organizers import SEEDS, load, route_leads


class OrganizerInventoryTests(TestCase):
    def test_official_examples_cover_all_ufs(self):
        baseline = Path(__file__).resolve().parents[2] / 'backend/reference_data/official_sources.json'
        states = {item['sigla'] for item in json.loads(baseline.read_bytes())['states']}
        records = load()
        observed = {proof.get('jurisdiction') for row in records.values() for proof in row['evidence']
                    if proof['kind'] == 'official_contest_record'}
        self.assertTrue(states <= observed)
        self.assertIn('federal', observed)

    def test_route_lookup_preserves_event_scope_and_access_hold(self):
        records = load()
        event, = route_leads(records, 'WWW.VUNESP.COM.BR')
        self.assertEqual(event['route_kind'], 'contest_event')
        self.assertEqual(event['route_access'], 'blocked_on_iaia')
        self.assertEqual(route_leads(records, 'www.vunesp.com.br.example.org'), [])

    def test_rejects_duplicate_seed_ids(self):
        raw = json.loads(SEEDS.read_bytes())
        raw['organizers'].append(raw['organizers'][0])
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'organizers.json'
            path.write_text(json.dumps(raw))
            with self.assertRaisesRegex(ValueError, 'duplicate organizer ID'):
                load(path)
