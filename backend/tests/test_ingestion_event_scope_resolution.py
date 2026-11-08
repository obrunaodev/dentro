import unittest

from app.ingestion_event_scope_resolution import resolve_role_scopes


class EventScopeResolutionTest(unittest.TestCase):
    def event(self, passage):
        return {'type': 'finalized', 'scope': 'unresolved', 'subjects': [],
                'evidence': [{'source_url': 'https://publisher.example.org/final.pdf', 'page': 1, 'passage': passage}]}

    def roles(self):
        return [{'id': 'administrative', 'title': 'Técnico administrativo',
                 'evidence': [{'source_url': 'https://publisher.example.org/opening.pdf', 'page': 3,
                               'passage': 'Cargo: Técnico administrativo'}]}]

    def test_exact_other_page_role_title_resolves_with_its_evidence(self):
        event = self.event('Homologo o resultado final apenas para o cargo de Tecnico administrativo.')
        resolved, = resolve_role_scopes([event], self.roles())
        self.assertEqual(resolved['scope'], 'roles')
        self.assertEqual(resolved['subjects'], ['administrative'])
        self.assertEqual(resolved['evidence'], event['evidence'])
        self.assertEqual(resolved['scope_evidence'], self.roles()[0]['evidence'])

    def test_missing_current_title_cannot_resolve_an_event(self):
        event = self.event('Homologo o resultado final apenas para o cargo de Tecnico administrativo.')
        self.assertEqual(resolve_role_scopes([event], []), [event])

    def test_unknown_second_role_and_local_restrictions_remain_unresolved(self):
        for passage in ('Para o cargo de Analista e para o cargo de Tecnico administrativo.',
                        'Para os cargos de Analista e Tecnico administrativo.',
                        'Para o cargo de Tecnico administrativo e Analista.',
                        'Para Analista e para o cargo de Tecnico administrativo.',
                        'Para Analista, para o cargo de Tecnico administrativo.',
                        'Na unidade Norte, apenas para o cargo de Tecnico administrativo.',
                        'No bloco B, apenas para o cargo de Tecnico administrativo.',
                        'Para o cargo de Tecnico administrativo do campus Norte.'):
            with self.subTest(passage=passage):
                event = self.event(passage)
                self.assertEqual(resolve_role_scopes([event], self.roles()), [event])

    def test_ambiguous_identities_do_not_become_one_role(self):
        roles = self.roles()
        roles.append({**roles[0], 'id': 'other-identity'})
        event = self.event('Homologo apenas para o cargo de Tecnico administrativo.')
        self.assertEqual(resolve_role_scopes([event], roles), [event])

    def test_coded_list_requires_all_unique_owned_roles(self):
        roles = [{'id': 'a', 'title': 'Analista de Sistemas / Área I 204', 'evidence': [{'page': 3}]},
                 {'id': 'b', 'title': 'Analista de Sistemas / Área II 205', 'evidence': [{'page': 3}]}]
        event = self.event('Homologou os cargos nas especialidades de Analista de Sistemas – Cód. 204 e Analista de Sistemas – Cód. 205.')
        result, = resolve_role_scopes([event], roles)
        self.assertEqual(result['subjects'], ['a', 'b'])
        self.assertEqual(result['scope'], 'roles')
        self.assertEqual(len(result['scope_evidence']), 2)
        self.assertEqual(resolve_role_scopes([event], roles[:1]), [event])
        self.assertEqual(resolve_role_scopes([event], roles + [{**roles[0], 'id': 'duplicate'}]), [event])
        local = self.event(event['evidence'][0]['passage'] + ' Somente no município da sede.')
        self.assertEqual(resolve_role_scopes([local], roles), [local])
        excluded = self.event(event['evidence'][0]['passage'] + ' Exceto o código 205.')
        self.assertEqual(resolve_role_scopes([excluded], roles), [excluded])

    def test_coded_heading_does_not_contaminate_operative_list(self):
        roles = [{'id': 'a', 'title': 'Analista de Sistemas / Área I 204', 'evidence': [{'page': 3}]},
                 {'id': 'b', 'title': 'Analista de Sistemas / Área II 205', 'evidence': [{'page': 3}]}]
        event = self.event('Cód. 205 – Analista de Sistemas. A comissão homologou os resultados finais dos certames '
                           'de Analista de Sistemas – Cód. 204 e Analista de Sistemas – Cód. 205.')
        result, = resolve_role_scopes([event], roles)
        self.assertEqual(result['subjects'], ['a', 'b'])
