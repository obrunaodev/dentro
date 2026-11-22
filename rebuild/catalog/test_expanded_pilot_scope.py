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
