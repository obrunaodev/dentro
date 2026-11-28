"""Verify SIORG response integrity at the normal C1 directory import boundary."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import unittest

from rebuild.institutions.directory_capture import policies
from rebuild.institutions.directory_siorg import ORIGIN
from rebuild.institutions.directory_store import interpret
from rebuild.core.encoding import digest
from rebuild.institutions.test_directories import fixture_packet


def _row(code, name, *, kind='entidade', sphere=1, power=1):
    native = ORIGIN + '/id/unidade-organizacional/' + str(code)
    return {'nome': name, 'codigoUnidade': native, 'codigoOrgaoEntidade': native,
            'codigoTipoUnidade': ORIGIN + '/id/tipo-unidade/' + kind,
            'codigoEsfera': ORIGIN + '/id/esfera/' + str(sphere),
            'codigoPoder': ORIGIN + '/id/poder/' + str(power),
            'dataInicialVersaoConsulta': '2023-09-18', 'dataFinalVersaoConsulta': None}


class SiorgDirectoryTests(unittest.TestCase):
    def setUp(self):
        self.policy = policies()['siorg-federal-executive']
        self.data = {'servico': {'codigoErro': 0, 'ticket': None}, 'unidades': [
            _row(123, 'Instituto Federal de Exemplo '), _row(234, 'Ministério de Exemplo', kind='orgao'),
            _row(345, 'Outro Poder', kind='orgao', power=2),
            _row(456, 'Outra Esfera', kind='orgao', sphere=2),
        ]}

    def _read(self, data, *, content_type='application/json;charset=UTF-8'):
        packet = fixture_packet(self.policy, json.dumps(data), datetime.now(timezone.utc) - timedelta(seconds=1))
        packet['document']['content_type'] = content_type
        return interpret(packet, self.policy)

    def test_actual_import_interpreter_selects_federal_executive_and_preserves_native_ids(self):
        raw, receipt, rows, issue = self._read(self.data)
        self.assertIsNone(issue)
        self.assertEqual(digest(raw), receipt['sha256'])
        self.assertEqual({row['name']: set(row['families']) for row in rows}, {
            'Instituto Federal de Exemplo': {'indirect_employer'}, 'Ministério de Exemplo': {'executive_unit'}})
        original = next(row for row in rows if row['native_id'].endswith('/123'))
        for entry in self.data['unidades']:
            if entry['codigoUnidade'] == original['native_id']:
                entry['nome'] = 'Instituto Federal de Exemplo Renomeado'
        self.data['unidades'].reverse()
        changed = next(row for row in self._read(self.data)[2] if row['native_id'] == original['native_id'])
        self.assertEqual(changed['institution_id'], original['institution_id'])
        self.assertNotEqual(changed['name'], original['name'])

    def test_failed_ticket_empty_or_paginated_roster_is_unresolved(self):
        for value in ({'servico': {'codigoErro': 119, 'ticket': None}, 'unidades': None},
                      {**self.data, 'servico': {'codigoErro': 0, 'ticket': 'pending'}},
                      {**self.data, 'unidades': []}, {**self.data, 'next': 'page 2'}):
            with self.subTest(value=value):
                _, _, rows, issue = self._read(value)
                self.assertEqual(rows, [])
                self.assertIn('SIORG', issue)

    def test_duplicate_untrusted_or_inactive_native_uri_is_rejected(self):
        for change in (self.data['unidades'][0],
                       _row(987, 'Encerrado') | {'dataFinalVersaoConsulta': '2024-06-18'},
                       _row(987, 'Espelho') | {'codigoUnidade': 'https://example.gov.br/987'},
                       _row(987, 'Códigos diferentes') | {'codigoOrgaoEntidade': self.data['unidades'][0]['codigoUnidade']}):
            with self.subTest(change=change):
                broken = deepcopy(self.data)
                broken['unidades'].append(change)
                _, _, rows, issue = self._read(broken)
                self.assertEqual(rows, [])
                self.assertIn('SIORG', issue)

    def test_c1_does_not_accept_html_for_siorg(self):
        _, _, rows, issue = self._read(self.data, content_type='text/html')
        self.assertEqual(rows, [])
        self.assertEqual(issue, 'Expected a source JSON document')


if __name__ == '__main__':
    unittest.main()
