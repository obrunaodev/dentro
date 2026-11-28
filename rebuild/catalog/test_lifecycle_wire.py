"""Test the public contest snapshot contract and personal matching decisions."""

from copy import deepcopy
import unittest

from rebuild.catalog import lifecycle_wire, official_catalog_wire, wire
from rebuild.catalog.lifecycle_preferences import lotation_match, preference_match


def snapshot(*, contest_id='de27e7ac-be3c-41b3-8e85-a2c8b23f55bb'):
    """Provide a cited authorization with no proven workplace or IT role."""
    institution = 'institution:' + '0' * 64
    beneficiary = {'institution_id': institution, 'name': 'Instituição de teste', 'level': 'federal',
                   'power': 'executive', 'jurisdiction_uf': None, 'jurisdiction_city': None}
    act = {'identity': {'issuer_id': institution, 'kind': 'Portaria', 'identifier': '100/2026',
                        'signed_on': '2026-11-03'}, 'references': [], 'beneficiary': beneficiary,
           'lifecycle': 'authorized', 'published_on': '2026-11-04',
           'source': {'url': 'https://www.in.gov.br/web/dou/-/portaria-1334',
                      'document_digest': '2' * 64, 'proof_id': '3' * 64}, 'facts': {}}
    return {'contest_id': contest_id, 'revision': 1, 'beneficiary': beneficiary,
            'lifecycle': 'authorized', 'acts': [act], 'it_status': 'unresolved', 'workplace_ufs': None}


def historical_it_fixture():
    """Provide one test-only historical IT citation independent of current vacancies."""
    return {
        'role_title': 'Analista — Tecnologia da Informação',
        'exam_year': 2024,
        'source_url': 'https://www.in.gov.br/web/dou/-/edital-anterior-1234',
        'document_digest': '4' * 64,
        'proof_id': '5' * 64,
    }


class LifecycleWireTests(unittest.TestCase):
    def test_public_projection_excludes_internal_facts_and_uses_official_dispatcher(self):
        data = snapshot()
        data['acts'][0]['facts']['internal'] = 'not transferred'
        with self.assertRaises(wire.ContractError):
            lifecycle_wire.validate_payload(data)
        payload = lifecycle_wire.public_snapshot(data)
        message = {'schema_version': lifecycle_wire.VERSION, 'message_id': '10000000-0000-4000-8000-000000000000',
                   'kind': 'catalog_revision', 'subject': 'iaia-transfer', 'audience': 'vps-transfer',
                   'stream': 'iaia-events', 'sequence': 1, 'payload': payload, 'payload_digest': wire.digest(payload)}
        self.assertEqual(official_catalog_wire.validate_envelope(message), message)
        with self.assertRaises(wire.ContractError):
            official_catalog_wire.validate_envelope({**message, 'payload_digest': '0' * 64})

    def test_collective_findings_require_exact_citation_and_do_not_finalize(self):
        data = snapshot()
        data['lifecycle'] = 'edital_published'
        act = data['acts'][0]
        act['lifecycle'] = 'edital_published'
        act['identity']['kind'] = 'edital'
        members = [dict(issuer_id=act['identity']['issuer_id'],kind='portaria',identifier=str(i),
                        signed_on='2026-10-12') for i in (21, 22)]
        finding = {'authorization':members[0],'scope':'responsible','organs':['Ministério da Pesquisa'],
                   'url':'https://www.in.gov.br/web/dou/-/portaria-21','document_digest':'8'*64,
                   'published_on':'2026-10-13','status':'incorporated_in_opening'}
        act['facts'] = {'collective_authorizations':members,'collective_authorization_evidence':[finding]}
        self.assertEqual(lifecycle_wire.public_snapshot(data)['lifecycle'], 'edital_published')
        for changes in ({'status':'finalized'}, {'url':'https://unrelated.example/portaria-21'},
                        {'authorization':{**members[0], 'signed_on':'2026-10-11'}}):
            with self.subTest(changes=changes), self.assertRaises(wire.ContractError):
                act['facts']['collective_authorization_evidence'] = [finding | changes]
                lifecycle_wire.public_snapshot(data)

    def test_collective_closure_requires_complete_role_proof(self):
        data = snapshot()
        opening = data['acts'][0]
        opening['identity']['kind'] = 'edital'
        opening['lifecycle'] = 'edital_published'
        opening['facts']['collective_authorizations'] = [
            dict(issuer_id=opening['identity']['issuer_id'],kind='portaria',identifier=str(n),
                 signed_on='2026-09-01') for n in (21,22)]
        data['lifecycle'] = 'finalized'
        data['acts'].append({**opening,'identity':{**opening['identity'],'identifier':'230'},
                             'lifecycle':'finalized','facts':{}})
        with self.assertRaisesRegex(wire.ContractError,'coverage is incomplete'):
            lifecycle_wire.public_snapshot(data)
        proof = {'verified':2,'total':3,'complete':False,'gap_count':1,'report_digest':'b'*64}
        opening['facts']['role_homologation'] = proof
        with self.assertRaisesRegex(wire.ContractError,'coverage is incomplete'):
            lifecycle_wire.public_snapshot(data)
        opening['facts']['role_homologation'] = proof | {'verified':3,'complete':True,'gap_count':0}
        self.assertEqual(lifecycle_wire.public_snapshot(data)['lifecycle'],'finalized')

    def test_keeps_typed_history_without_promoting_current_role(self):
        data = snapshot()
        row = historical_it_fixture()
        data['acts'][0]['facts']['history_it'] = [row]
        self.assertEqual(lifecycle_wire.public_snapshot(data)['acts'][0]['facts']['history_it'], [row])
        with self.assertRaises(wire.ContractError):
            lifecycle_wire.validate_payload({**data, 'it_status': 'eligible'})
        for changed in ({'exam_year': 2030}, {'document_digest': 'bad'}, {'source_url': 'javascript:alert(0)'}):
            with self.subTest(changed=changed), self.assertRaises(wire.ContractError):
                data['acts'][0]['facts']['history_it'] = [{**row, **changed}]
                lifecycle_wire.validate_payload(data)

    def test_receiving_requires_cited_findings_safe_sources_and_distinct_acts(self):
        for field, value in (('it_status','eligible'), ('workplace_ufs',['31']), ('lifecycle','finalized')):
            with self.subTest(field=field), self.assertRaises(wire.ContractError):
                lifecycle_wire.validate_payload({**snapshot(), field: value})
        data = snapshot()
        data['acts'][0]['source']['url'] = 'javascript:alert(1)'
        with self.assertRaises(wire.ContractError):
            lifecycle_wire.validate_payload(data)
        data = snapshot()
        data['acts'].append(deepcopy(data['acts'][0]))
        with self.assertRaises(wire.ContractError):
            lifecycle_wire.validate_payload(data)


class LifecyclePreferencesTests(unittest.TestCase):
    def setUp(self):
        self.preferences = {'scopes': [{'level': 'federal', 'powers': ['executive']}],
                            'states': [{'uf': '31', 'cities': []}], 'careers': ['ti']}

    def test_lotation_requires_city_evidence_and_respects_role_scope(self):
        data = snapshot()
        data['workplace_ufs'] = ['31']
        data['acts'][0]['facts'] = {'workplace_ufs': ['31']}
        self.assertEqual(lotation_match(data, ['3106200'], career_filtered=True), 'unresolved')
        self.assertEqual(lotation_match(data, ['3550308'], career_filtered=True), 'excluded')
        data['acts'][0]['facts']['workplace_cities'] = ['3106200']
        self.assertEqual(lotation_match(data, ['3106200'], career_filtered=True), 'unresolved')
        self.assertEqual(lotation_match(data, ['3106200'], career_filtered=False), 'unresolved')
        lifecycle_wire.validate_payload(data)
        for invalid in (['3550308'], ['3106200', '3106200'], ['Belo Horizonte']):
            data['acts'][0]['facts']['workplace_cities'] = invalid
            with self.assertRaises(wire.ContractError):
                lifecycle_wire.validate_payload(data)

    def test_bacen_history_cannot_confirm_current_brasilia(self):
        data = snapshot()
        data['acts'][0]['facts']['history_it'] = [historical_it_fixture()]
        self.assertEqual(lotation_match(data, ['5300108'], career_filtered=True), 'unresolved')

    def test_trt3_jurisdiction_is_not_city_of_lotacao(self):
        data = snapshot()
        data['beneficiary']['jurisdiction_uf'] = '31'
        for city in ('3550308', '3106200'):
            self.assertEqual(lotation_match(data, [city], career_filtered=False), 'unresolved')

    def test_inb_ti_vacancy_matches_resende_but_not_other_roles_in_caldas(self):
        data = snapshot()
        opening = data['acts'][0]
        opening['identity']['kind'] = 'edital'
        data['lifecycle'] = opening['lifecycle'] = 'edital_published'
        data['workplace_ufs'] = ['31', '33']
        opening['facts'] = {
            'workplace_ufs': data['workplace_ufs'],
            'workplace_cities': ['3304201', '3110301'],
            'role_workplaces': [
                {'code': '1', 'title': 'Analista de Sistemas', 'city': '3304201', 'it': True},
                {'code': '2', 'title': 'Engenheiro de Minas', 'city': '3110301', 'it': False},
            ],
        }
        lifecycle_wire.validate_payload(data)
        self.assertEqual(lotation_match(data, ['3304201'], career_filtered=True), 'confirmed')
        self.assertEqual(lotation_match(data, ['3110301'], career_filtered=True), 'unresolved')
        self.assertEqual(lotation_match(data, ['3110301'], career_filtered=False), 'confirmed')
        amendment = {**opening, 'identity': {**opening['identity'], 'kind': 'retificacao'},
                     'lifecycle': None, 'facts': {}}
        data['acts'].append(amendment)
        self.assertEqual(lotation_match(data, ['3304201'], career_filtered=True), 'unresolved')
        amendment['identity'].update(kind='publicacao', identifier='2ª Retificação')
        self.assertEqual(lotation_match(data, ['3304201'], career_filtered=True), 'unresolved')
        data['acts'].pop()
        opening['facts']['role_workplaces'][0]['city'] = '5300108'
        with self.assertRaises(wire.ContractError):
            lifecycle_wire.validate_payload(data)

    def test_unresolved_workplace_and_specialty_do_not_match_confirmed_view(self):
        data = snapshot()
        self.assertEqual(preference_match(data, self.preferences), ('unresolved', ['career', 'territory']))
        data['workplace_ufs'] = ['31']
        self.assertEqual(preference_match(data, self.preferences), ('unresolved', ['career']))
        data['it_status'] = 'eligible'
        self.assertEqual(preference_match(data, self.preferences), ('confirmed', []))
        self.preferences['states'][0]['cities'] = ['3106200']
        self.assertEqual(preference_match(data, self.preferences), ('unresolved', ['territory']))

    def test_known_career_territory_or_scope_mismatch_is_excluded(self):
        data = {**snapshot(), 'it_status': 'eligible', 'workplace_ufs': ['35']}
        self.assertEqual(preference_match(data, self.preferences), ('excluded', []))
        data.update(it_status='ineligible', workplace_ufs=['31'])
        self.assertEqual(preference_match(data, self.preferences), ('excluded', []))
        data['it_status'] = 'eligible'
        self.preferences['scopes'][0]['powers'] = ['judiciary']
        self.assertEqual(preference_match(data, self.preferences), ('excluded', []))

    def test_state_uses_jurisdiction_and_municipality_requires_exact_city(self):
        data = {**snapshot(), 'it_status': 'eligible', 'workplace_ufs': ['35']}
        data['beneficiary'].update(level='state', jurisdiction_uf='31')
        self.preferences['scopes'] = []
        self.preferences['states'][0]['cities'] = ['3106200']
        self.assertEqual(preference_match(data, self.preferences), ('confirmed', []))
        data['beneficiary']['level'] = 'municipal'
        self.assertEqual(preference_match(data, self.preferences), ('unresolved', ['territory']))
        data['beneficiary']['jurisdiction_city'] = '3106705'
        self.assertEqual(preference_match(data, self.preferences), ('excluded', []))

    def test_pilot_uses_separate_territories_for_each_level(self):
        territories = {'federal': [{'uf': '31', 'cities': []}, {'uf': '53', 'cities': []}],
                       'state': [{'uf': '31', 'cities': []}],
                       'municipal': [{'uf': '31', 'cities': ['3106200']}]}
        self.preferences['scopes'] = []
        data = {**snapshot(), 'it_status': 'eligible', 'workplace_ufs': ['53']}
        self.assertEqual(preference_match(data, self.preferences, territories=territories), ('confirmed', []))
        data['beneficiary'].update(level='state', jurisdiction_uf='53')
        self.assertEqual(preference_match(data, self.preferences, territories=territories), ('excluded', []))
        data['beneficiary'].update(level='municipal', jurisdiction_uf='31', jurisdiction_city='3106200')
        self.assertEqual(preference_match(data, self.preferences, territories=territories), ('confirmed', []))

    def test_all_areas_uses_only_applicable_scope_and_territory_evidence(self):
        data = {**snapshot(), 'it_status': 'ineligible', 'workplace_ufs': ['31']}
        self.assertEqual(preference_match(data, self.preferences), ('excluded', []))
        self.assertEqual(preference_match(data, self.preferences, all_areas=True), ('confirmed', []))
        data['workplace_ufs'] = ['35']
        self.assertEqual(preference_match(data, self.preferences, all_areas=True), ('excluded', []))
        data.update(it_status='unresolved', workplace_ufs=None)
        self.assertEqual(preference_match(data, self.preferences, all_areas=True), ('unresolved', ['territory']))

    def test_federal_mixed_workplaces_must_link_the_role_to_its_uf(self):
        data = {**snapshot(), 'it_status': 'eligible', 'workplace_ufs': ['31', '33']}
        self.assertEqual(preference_match(data, self.preferences), ('unresolved', ['territory']))
        self.assertEqual(preference_match(data, self.preferences, all_areas=True), ('confirmed', []))
        self.preferences['states'].append({'uf': '33', 'cities': []})
        self.assertEqual(preference_match(data, self.preferences), ('confirmed', []))

    def test_large_role_workplace_payload_keeps_region_and_specialty(self):
        from rebuild.events.act_snapshots_evidence import validate_evidence

        data = snapshot()
        act = data['acts'][0]
        act['lifecycle'] = data['lifecycle'] = 'edital_published'
        act['identity']['kind'] = 'edital'
        cities = [f'31{i:05d}' for i in range(1, 151)]
        rows = [{'code':'1','title':'Analista do Seguro Social','city':city,'it':False,
                 'specialty':'Serviço Social','region':'Sudeste II'} for city in cities]
        act['facts'] = {'workplace_cities':cities,'role_workplaces':rows}
        self.assertGreater(len(wire.canonical(act)), 16384)
        projected = lifecycle_wire.public_snapshot(data)
        self.assertEqual(projected['acts'][0]['facts']['role_workplaces'], rows)
        self.assertEqual(lotation_match(projected, [cities[-1]], career_filtered=False), 'confirmed')
        self.assertNotEqual(lotation_match(projected, [cities[-1]], career_filtered=True), 'confirmed')
        for invalid in (
            {**act['facts'], 'workplace_cities':[*cities,'3199999']},
            {**act['facts'], 'unrelated':'x' * 17000},
            {**act['facts'], 'role_workplaces':[{k:v for k,v in rows[0].items() if k!='region'},*rows[1:]]},
        ):
            with self.assertRaises(ValueError):
                validate_evidence({**act,'facts':invalid})
