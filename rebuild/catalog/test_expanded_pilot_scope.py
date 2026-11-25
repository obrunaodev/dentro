from unittest import TestCase

from rebuild.catalog.catalog_browse import pilot_settings
from rebuild.catalog.lifecycle_preferences import preference_match


class ExpandedPilotScopeTests(TestCase):
    def test_df_and_sao_paulo_are_visible_at_their_exact_levels(self):
        preferences, territories, _ = pilot_settings()
        for level,uf,city,expected in (
            ('state','53',None,'confirmed'),
            ('state','31',None,'confirmed'),
            ('municipal','35','3550308','confirmed'),
            ('municipal','31','3106200','confirmed'),
            ('municipal','35','3509502','excluded'),
            ('state','35',None,'excluded'),
        ):
            beneficiary = dict(level=level,power='executive',jurisdiction_uf=uf,jurisdiction_city=city)
            result,_ = preference_match(dict(beneficiary=beneficiary,it_status='unresolved',workplace_ufs=None),
                                        preferences,territories=territories,all_areas=True)
            self.assertEqual(result,expected)

    def test_maceio_expands_only_the_municipal_territory(self):
        preferences, territories, labels = pilot_settings()
        municipal = next(row for row in labels if row['label'] == 'Municipal')
        self.assertIn('Maceió', municipal['value'])
        for level, city, all_areas, expected in (
            ('municipal', '2704302', True, 'confirmed'),
            ('municipal', '2704302', False, 'excluded'),
            ('municipal', '2700300', True, 'excluded'),
            ('state', None, True, 'excluded'),
        ):
            with self.subTest(level=level, city=city, all_areas=all_areas):
                payload = {
                    'beneficiary': dict(level=level, power='executive', jurisdiction_uf='27', jurisdiction_city=city),
                    'it_status': 'ineligible', 'workplace_ufs': None,
                }
                match, _ = preference_match(payload, preferences, territories=territories, all_areas=all_areas)
                self.assertEqual(match, expected)
