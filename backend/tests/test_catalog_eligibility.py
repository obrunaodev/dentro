import unittest
from datetime import datetime

from app.catalog_eligibility import catalog_eligibility, visible_catalog
from app.lifecycle import lifecycle_for_observation

NOW = datetime.fromisoformat('2026-11-01T12:00:00-03:00')


class CatalogEligibilityTest(unittest.TestCase):
    def item(self, **facts):
        return {'id': 'contest', 'status': 'published', 'lifecycle': facts}

    def test_unknown_registration_is_not_an_active_opportunity(self):
        self.assertEqual(catalog_eligibility(self.item(), NOW)['reason'], 'registration_status_unknown')
        self.assertFalse(catalog_eligibility(self.item(), NOW)['eligible'])

    def test_authorized_future_and_open_are_eligible(self):
        cases = [{'id': 'authorization', 'status': 'authorized'},
                 self.item(registration_opens_at='2026-12-01T00:00:00-03:00'),
                 self.item(registration_opens_at='2026-10-01T00:00:00-03:00',
                           registration_closes_at='2026-11-30T23:59:59-03:00')]
        self.assertTrue(all(catalog_eligibility(item, NOW)['eligible'] for item in cases))

    def test_closed_and_finalized_are_retained_only_in_owned_views(self):
        closed = self.item(registration_closes_at='2026-10-31T23:59:59-03:00')
        final = {**self.item(finalization_confirmed=True), 'id': 'final'}
        items = [closed, final]
        self.assertEqual(visible_catalog(items, view='active', now=NOW), [])
        self.assertEqual([item['id'] for item in visible_catalog(items, ['contest'], 'followed', NOW)], ['contest'])
        self.assertEqual([item['id'] for item in visible_catalog(items, ['final'], 'history', NOW)], ['final'])
        self.assertEqual(visible_catalog(items, [], 'history', NOW), [])

    def test_conflicts_and_interruption_prevent_admission(self):
        for facts in ({'schedule_interrupted': True}, {'conflicts': ['registration_deadline']}):
            item = {**self.item(**facts), 'status': 'authorized'}
            self.assertFalse(catalog_eligibility(item, NOW)['eligible'])

    def test_reopening_uses_updated_dates_without_permanent_exclusion(self):
        closed = self.item(registration_closes_at='2026-10-31T23:59:59-03:00')
        self.assertFalse(catalog_eligibility(closed, NOW)['eligible'])
        closed['lifecycle'].update(registration_opens_at='2026-11-01T00:00:00-03:00',
                                   registration_closes_at='2026-11-30T23:59:59-03:00')
        self.assertTrue(catalog_eligibility(closed, NOW)['eligible'])

    def test_registration_homologation_does_not_finalize_concurso(self):
        opening = {'url': 'https://official.example/opening.pdf', 'pages': [
            {'page': 1, 'text': 'EDITAL 01/2026 DE ABERTURA. Concurso público.'}]}
        act = {'url': 'https://official.example/act.pdf', 'media_type': 'application/pdf', 'pages': [
            {'page': 1, 'text': 'EDITAL 01/2026. Homologo as inscrições do concurso público.'}]}
        facts = lifecycle_for_observation({'documents': [act]}, opening, 'published', now=NOW)
        self.assertFalse(facts['finalization_confirmed'])

    def test_cancelled_saved_contest_moves_to_history(self):
        item = self.item(schedule_interrupted=True, cancellation_confirmed=True)
        self.assertEqual(visible_catalog([item], ['contest'], 'followed', NOW), [])
        self.assertEqual([row['id'] for row in visible_catalog([item], ['contest'], 'history', NOW)], ['contest'])
