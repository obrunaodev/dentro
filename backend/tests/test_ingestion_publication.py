import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.catalog_eligibility import catalog_eligibility
from app.regions import region_match


class PublicationScopeTest(unittest.TestCase):
    def item(self):
        today = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
        roles = [{'id': code, 'title': 'Analista de TI', 'is_it': True, 'regime': 'statutory',
            'workplaces': [{'state': code, 'basis': 'explicit_role_workplace'}]} for code in ('AA', 'BB')]
        events = []
        for code, deadline in (('AA', (today - timedelta(days=30)).isoformat()), ('BB', (today + timedelta(days=30)).isoformat())):
            for kind, value in (('registration_opening', (today - timedelta(days=60)).isoformat()), ('registration_deadline', deadline)):
                events.append({'type': kind, 'value': value, 'scope': 'roles', 'subjects': [code],
                    'published_at': (today - timedelta(days=90)).isoformat(), 'effective_at': None,
                    'evidence': [{'source_url': 'https://official.example/edital.pdf', 'page': 1, 'passage': value}]})
        return {'id': 'fixture', 'status': 'published', 'workplace': 'AA/BB',
            'details': {'ingestion_version': 2, 'geography': {'jurisdiction': 'federal', 'state': 'AA'}, 'branch': 'executive'},
            'lifecycle': {'ingestion_version': 2, 'roles': roles, 'events': events,
                'workspace': {'kind': 'edition', 'identity_state': 'confirmed', 'institution_id': 'fixture',
                              'original_published_at': (today - timedelta(days=90)).isoformat()}}}

    def preferences(self, code):
        return {'configured': True, 'scopes': ['federal'], 'branches': ['executive'],
            'states': [{'code': code, 'name': 'Fixture state', 'cities': []}]}

    def test_federal_match_uses_current_roles_and_never_the_agency_address(self):
        item = self.item()
        self.assertTrue(catalog_eligibility(item)['eligible'])
        self.assertFalse(region_match(item, self.preferences('AA'))['matches'])
        self.assertTrue(region_match(item, self.preferences('BB'))['matches'])
