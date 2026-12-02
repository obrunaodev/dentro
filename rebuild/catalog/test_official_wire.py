"""Exercise the v2 official packet with retained DOU source metadata and bounded mutations."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import unittest

from rebuild.catalog import official_catalog_wire, official_wire, wire


_EVIDENCE = Path(__file__).resolve().parents[2] / (
    'docs/verification/dentro-rebuild/evidence/c41-event-route')
_DOCUMENTS = json.loads((_EVIDENCE / 'manifest.json').read_bytes())['documents']
_CONTEST = 'c31bfd09-dadc-4421-abd2-86e72533ed2d'
_OFFERING = 'a25ee71d-fb17-48ba-8a3e-82ff6c68683b'
_ACT = 'e09a95b3-2e93-4584-986f-7317d5130aec'
_OPENING_REVIEW = 'd9513dbf135c5373751ac8a5710eadf7d979c00881ddc4ac94418a4660b568a7'
_HOMOLOGATION = '91eed284-6637-4c65-a21a-9048c66d06a7'
_MESSAGE = '00000000-0000-4000-8000-000000000002'
_TARGET = '00000000-0000-4000-8000-000000000003'
_SUCCESSOR = '00000000-0000-4000-8000-000000000004'
_SOURCE_PROVENANCE = {
    'diary-opening': ('b308d09f625109e72a8daabc21da2db0f2e0a5d98c96cfff1b3fb15c230f7ae2',
                      '1893bfc8a00a34fed2d5f8a5e36659940586e04217693d5f64e6c6c00cb2d28e',
                      'a6073ca2bec4263c956468d335ac3e3dfe86a72e3d4fd6551b3ac461d89273e9'),
    'diary': ('514cf2e56cb9edb5d182ed1a3d239ccc7f4c7a3e9cefa56c2dfa71bbd32cdb52',
              '952b4ddd936997b0aa276ebd3144e7deaeb77cc540af527ba5ddf50021e1178e',
              '9ce965a9f67902058bae8e47267ecde3fd59ebac027b579b9db1c795d75f4e27'),
}


def _source(document, published, page):
    receipt = _DOCUMENTS[document]
    origin, binding, qualification = _SOURCE_PROVENANCE[document]
    return {
        'kind': 'diario_oficial_da_uniao',
        'document_digest': receipt['sha256'],
        'origin_id': origin,
        'receipt_binding': binding,
        'qualification_id': qualification,
        'received_at': receipt['retrieved_at'].replace('+00:00', 'Z'),
        'published_on': published,
        'section': 3,
        'printed_page': page,
        'source_url': receipt['url'],
    }


def _proof(review_id, start, stop):
    return {
        'review_proof_id': review_id, 'physical_page': 1, 'start': start, 'stop': stop,
        'candidate_id': '878337264dfb6f7c216c60ba9ebf29138d42d7bb1f6903e58bec5f72995ed62c',
        'decision_id': '0a34c8f4c682eab45d6c3ecadb6de241de33d8165e1a3598dd55df7a621d53f4',
        'decision_digest': 'a67f1b99b454c1b770795cf39ac2e5837587dbb5e289766423219f53a7800b44',
    }


def _reference():
    return {
        'variant': 'reference',
        'contest_id': _CONTEST,
        'revision': 1,
        'source_checked_at': '2026-11-17T00:00:00.000000Z',
        'effective_scope': {'kind': 'offering', 'act_id': _ACT, 'offering_id': _OFFERING},
        'source': _source('diary-opening', '2024-10-11', 149),
        'opening': {'kind': 'opening', 'number': 1, 'signed_on': '2024-10-10',
                    'issuer_id': 'institution:2fd06473c298fc49ec83e2c51c3a6cd8bad2853352a0598e863792bc6dd0f136',
                    'act_date_evidence': 'printed_heading', 'proof': _proof(_OPENING_REVIEW, 910, 1094)},
        # A structural fixture cannot certify the current offering review ID for this receipt.
        'offering': {'code': 2, 'title': 'Analista Judiciário', 'area': 'Apoio Especializado',
                     'specialty': 'Análise de Dados', 'proof': _proof('5' * 64, 1472, 1485)},
        'view': {'tier': 'historical_reference', 'lifecycle': 'verification_pending',
                 'it_status': 'unresolved', 'territorial_match': 'unresolved',
                 'workplace': None, 'selection_eligible': False},
    }


def _multipage_reference(kind='diario_oficial_da_uniao'):
    payload = _reference()
    publication, url = {
        'diario_oficial_da_uniao': ('591277541', 'https://www.in.gov.br/web/dou/-/edital/suplemento-591277541'),
        'jornal_minas_gerais': ('diary-20241011-123',
                               'https://www.jornalminasgerais.mg.gov.br/api/v1/Jornal/ObterEdicaoPorDataPublicacao?dataPublicacao=2024-10-11'),
        'dom_belo_horizonte': ('123', 'https://dom-web.pbh.gov.br/visualizacao/ato/123'),
    }[kind]
    source = {key: value for key, value in payload['source'].items() if key not in ('section', 'printed_page')}
    source.update(kind=kind, publication_id=publication, source_url=url, page_count=24)
    payload['source'] = source
    manifest = wire.digest(source)
    payload['opening'].update(edition_year=2024, act_date_evidence='printed_declaration')
    payload['opening']['proof'].update(physical_page=2, source_manifest_digest=manifest)
    payload['offering']['proof'].update(physical_page=10, start=17, stop=32, source_manifest_digest=manifest,
                                       candidate_id='0' * 64, decision_id='1' * 64, decision_digest='2' * 64)
    return payload


def _envelope(payload):
    return {'schema_version': '2.0.0', 'message_id': _MESSAGE, 'kind': 'catalog_revision',
            'subject': 'iaia-transfer', 'audience': 'vps-transfer', 'stream': 'iaia-events',
            'sequence': 1, 'payload_digest': wire.digest(payload), 'payload': payload}


def _retraction():
    return {'variant': 'withdrawal', 'contest_id': _CONTEST, 'revision': 2,
            'source_checked_at': '2026-11-17T00:00:00.000000Z',
            'effective_scope': {'kind': 'contest', 'act_id': _ACT},
            'source': _source('diary-opening', '2024-10-11', 149),
            'proof': _proof(_OPENING_REVIEW, 910, 1094), 'reason': 'amendment_unresolved'}


def _authority_hold(reference, kind='review_withdrawn'):
    proof = reference['offering']['proof'] if kind == 'review_withdrawn' else reference['opening']['proof']
    payload = {key: reference[key] for key in ('contest_id', 'effective_scope', 'source', 'source_checked_at')}
    return {**payload, 'variant': 'withdrawal', 'reason': 'authority_hold',
            'revision': reference['revision'] + 1, 'proof': proof,
            'cause': {'kind': kind, 'reference_revision': reference['revision'],
                      'reference_payload_digest': wire.digest(reference)}}


class OfficialWireTests(unittest.TestCase):
    def _reject_payload_mutations(self, payload, mutations):
        for path, value in mutations:
            with self.subTest(path=path, value=value):
                updated = deepcopy(payload)
                node = updated
                keys = path.split('.')
                for key in keys[:-1]:
                    node = node[key]
                node[keys[-1]] = value
                with self.assertRaises(wire.ContractError):
                    official_wire.validate_envelope(_envelope(updated))

    def test_retained_opening_and_cargo_round_trip(self):
        payload = _reference()
        message = _envelope(payload)
        decoded = official_wire.decode_envelope(wire.canonical(message))['payload']
        self.assertEqual(decoded, payload)
        source, opening = decoded['source'], decoded['opening']
        body = (_EVIDENCE / 'diary-opening.bin').read_bytes()
        self.assertEqual(sha256(body).hexdigest(), source['document_digest'])
        self.assertEqual((opening['proof']['physical_page'], source['printed_page']), (1, 149))
        self.assertEqual((opening['number'], opening['signed_on'], source['published_on']), (1, '2024-10-10', '2024-10-11'))
        self.assertEqual(source['received_at'], '2026-11-16T23:08:53.989165Z')
        self.assertEqual(decoded['effective_scope'], {'kind': 'offering', 'act_id': _ACT, 'offering_id': _OFFERING})
        self.assertEqual((decoded['offering']['proof']['start'], decoded['offering']['proof']['stop']), (1472, 1485))

    def test_area_free_reference_is_only_accepted_on_its_exact_version(self):
        payload = _reference()
        payload['offering']['area'] = None
        message = {**_envelope(payload),'schema_version':official_wire.AREA_FREE_VERSION}
        self.assertEqual(official_catalog_wire.validate_envelope(message),message)
        with self.assertRaises(wire.ContractError):
            official_catalog_wire.validate_envelope(_envelope(payload))
        for area in ('','Área inexistente',False,0):
            with self.subTest(area=area), self.assertRaises(wire.ContractError):
                changed = deepcopy(payload)
                changed['offering']['area'] = area
                official_catalog_wire.validate_envelope({**_envelope(changed),'schema_version':message['schema_version']})
        with self.assertRaises(wire.ContractError):
            official_catalog_wire.validate_envelope({**_envelope(_retraction()),'schema_version':message['schema_version']})

    def test_multipage_reference_accepts_exact_source_kinds_and_optional_printed_fields(self):
        version = official_wire.MULTIPAGE_VERSION
        for kind in ('diario_oficial_da_uniao', 'jornal_minas_gerais', 'dom_belo_horizonte'):
            with self.subTest(kind=kind):
                payload = _multipage_reference(kind)
                self.assertEqual(official_wire.reference_version(payload), version)
                self.assertEqual(official_wire.validate_reference_payload(payload, version), payload)
                payload['offering'].update(code=None, area=None, specialty=None)
                message = {**_envelope(payload), 'schema_version': version}
                self.assertEqual(official_catalog_wire.validate_envelope(message), message)
                for older in set(official_catalog_wire.VERSIONS) - {version}:
                    with self.assertRaises(wire.ContractError):
                        official_catalog_wire.validate_envelope({**message, 'schema_version': older})

    def test_multipage_accepts_exact_printed_edition_year_without_inventing_a_signed_day(self):
        payload = _multipage_reference()
        payload['opening'].update(signed_on=None, act_date_evidence='printed_edition_year', edition_year=2023)
        version = official_wire.MULTIPAGE_VERSION
        message = {**_envelope(payload), 'schema_version': version}
        decoded = official_catalog_wire.validate_envelope(wire.load_wire(wire.canonical(message)))
        self.assertEqual(decoded, message)
        self.assertIsNone(decoded['payload']['opening']['signed_on'])

        for changes in (
            {'edition_year': 2025}, {'edition_year': 1899}, {'edition_year': False}, {'edition_year': '2024'},
            {'act_date_evidence': 'printed_heading'}, {'act_date_evidence': 'printed_declaration'},
            {'signed_on': '2023-10-10'}, {'signed_on': '2024-10-10', 'act_date_evidence': 'printed_declaration'},
            {'edition_year': 2024, 'signed_on': '2024-10-12', 'act_date_evidence': 'printed_declaration'},
        ):
            with self.subTest(changes=changes), self.assertRaises(wire.ContractError):
                changed = {**payload, 'opening': {**payload['opening'], **changes}}
                official_wire.validate_reference_payload(changed, version)
        for key in ('edition_year', 'signed_on'):
            with self.subTest(missing=key), self.assertRaises(wire.ContractError):
                changed = deepcopy(payload)
                del changed['opening'][key]
                official_wire.validate_reference_payload(changed, version)

    def test_multipage_rejects_unbound_reviews_or_unconstrained_payloads(self):
        payload = _multipage_reference()
        version = official_wire.MULTIPAGE_VERSION
        for section, key, value in (
            ('source', 'kind', 'private'), ('source', 'page_count', 2001), ('source', 'page_count', 9),
            ('source', 'published_on', '2024-10-12'), ('source', 'origin_id', 'f' * 64),
            ('opening', 'act_date_evidence', 'publication_date'),
            ('opening.proof', 'source_manifest_digest', 'f' * 64), ('opening.proof', 'physical_page', 11),
            ('offering.proof', 'review_proof_id', _OPENING_REVIEW), ('offering.proof', 'physical_page', 2),
            ('offering.proof', 'candidate_id', payload['opening']['proof']['candidate_id']),
            ('offering.proof', 'stop', 17), ('offering', 'code', False), ('offering', 'specialty', ''),
            ('view', 'selection_eligible', True),
        ):
            with self.subTest(section=section, key=key), self.assertRaises(wire.ContractError):
                changed = deepcopy(payload)
                target = changed
                for parent in section.split('.'):
                    target = target[parent]
                target[key] = value
                official_catalog_wire.validate_envelope({**_envelope(changed), 'schema_version': version})
        for legacy in (_reference(), _retraction()):
            with self.assertRaises(wire.ContractError):
                official_catalog_wire.validate_envelope({**_envelope(legacy), 'schema_version': version})

    def test_an_inlabs_listed_dou_edital_cites_its_first_printed_page(self):
        viewer = ('https://pesquisa.in.gov.br/imprensa/servlet/INPDFViewer?captchafield=firstAccess'
                  '&data={day}&jornal={journal}&pagina={page}')
        exact = viewer.format(day='11%2F10%2F2024', journal=530, page=38)

        def payload(publication, locator):
            reference = _multipage_reference()
            reference['source'].update(publication_id=publication, source_url=locator)
            for claim in ('opening', 'offering'):
                reference[claim]['proof']['source_manifest_digest'] = wire.digest(reference['source'])
            return reference

        accepted = payload('inlabs-23350309', exact)
        self.assertEqual(official_wire.validate_multipage_payload(accepted), accepted)
        for publication, locator in (
            ('inlabs-23350309', viewer.format(day='12%2F10%2F2024', journal=530, page=38)),
            ('inlabs-23350309', viewer.format(day='11%2F10%2F2024', journal=515, page=38)),
            ('inlabs-23350309', viewer.format(day='11%2F10%2F2024', journal=530, page=0)),
            ('inlabs-23350309', exact + '&x=1'),
            ('23350309', exact),
            ('inlabs-23350309', 'https://www.in.gov.br/web/dou/-/edital-23350309'),
        ):
            with self.subTest(publication=publication, locator=locator), self.assertRaises(wire.ContractError):
                official_wire.validate_multipage_payload(payload(publication, locator))

    def test_multipage_rejects_fabricated_official_locators_even_with_bound_manifest(self):
        for kind, locator in (
            ('diario_oficial_da_uniao', 'https://www.in.gov.br:443/web/dou/-/edital-591277541'),
            ('diario_oficial_da_uniao', 'https://www.in.gov.br/web/dou/-/edital/%2e%2e/ato-591277541'),
            ('diario_oficial_da_uniao', 'https://www.in.gov.br/web/dou/-/edital-123'),
            ('diario_oficial_da_uniao', 'https://www.in.gov.br/web/dou/-/edital-591277541#ato'),
            ('dom_belo_horizonte', 'https://dom-web.pbh.gov.br/visualizacao/ato/124'),
            ('dom_belo_horizonte', 'https://dom-web.pbh.gov.br@other.invalid/visualizacao/ato/123'),
            ('jornal_minas_gerais', 'https://www.jornalminasgerais.mg.gov.br/api/v1/Jornal/ObterEdicaoPorDataPublicacao?dataPublicacao=2024-10-12'),
            ('jornal_minas_gerais', 'https://www.jornalminasgerais.mg.gov.br/api/v1/Jornal/ObterEdicaoPorId/123?token=a'),
        ):
            with self.subTest(kind=kind, locator=locator), self.assertRaises(wire.ContractError):
                payload = _multipage_reference(kind)
                payload['source']['source_url'] = locator
                for claim in ('opening', 'offering'):
                    payload[claim]['proof']['source_manifest_digest'] = wire.digest(payload['source'])
                official_wire.validate_multipage_payload(payload)

    def test_schema_accepts_data_driven_reviewed_metadata(self):
        payload = _reference()
        payload['source'].update({'section': 2, 'printed_page': 275, 'published_on': '2025-02-28',
                                  'document_digest': '9' * 64,
                                  'source_url': payload['source']['source_url'].replace(
                                      '11%2F10%2F2024&jornal=530&pagina=149', '28%2F02%2F2025&jornal=529&pagina=275')})
        payload['opening'].update({'issuer_id': 'institution:' + '9' * 64,
                                   'number': 8, 'signed_on': '2025-02-27', 'proof': _proof('6' * 64, 5, 43)})
        payload['offering'].update({'code': 7, 'title': 'Técnico', 'area': 'Apoio',
                                    'specialty': 'Estatística', 'proof': _proof('7' * 64, 538, 548)})
        self.assertEqual(official_wire.validate_payload(payload), payload)

    def test_official_homologation_is_outside_opening_variant(self):
        payload = _reference()
        homologation = _source('diary', '2025-07-31', 212)
        self.assertNotEqual(payload['source']['document_digest'], homologation['document_digest'])
        self.assertEqual(sha256((_EVIDENCE / 'diary.bin').read_bytes()).hexdigest(), homologation['document_digest'])
        payload['source'] = homologation
        self.assertNotEqual(payload['effective_scope']['act_id'], _HOMOLOGATION)
        payload['effective_scope']['act_id'] = _HOMOLOGATION
        payload['opening'].update({'kind': 'homologation', 'number': 14, 'signed_on': '2025-07-30'})
        with self.assertRaises(wire.ContractError):
            official_wire.validate_envelope(_envelope(payload))

    def test_rejects_active_preference_and_unresolved_safety_bypass(self):
        self._reject_payload_mutations(_reference(), (
            ('view.tier', 'active'), ('view.lifecycle', 'registration_open'),
            ('view.it_status', 'confirmed'), ('view.territorial_match', 'confirmed'),
            ('view.workplace', 'Belo Horizonte'), ('view.selection_eligible', True),
            ('view.selection_eligible', 0), ('view.selection_eligible', 0.0),
            ('view.preference_match', True), ('view', None), ('facts', []), ('offering.admission', 'confirmed'),
        ))

    def test_rejects_unbound_source_or_proof_metadata(self):
        self._reject_payload_mutations(_reference(), (
            ('source.document_digest', 'A' * 64), ('source.qualification_id', None),
            ('source.origin_id', 'x' * 64), ('source.receipt_binding', 'a' * 63),
            ('source.printed_page', 1), ('source.section', 2),
            ('source.source_url', _DOCUMENTS['diary-opening']['url'] + '&token=private'),
            ('source.kind', 'private'), ('source.kind', 'event_attachment'),
            ('source.published_on', '2024-02-30'),
            ('source.received_at', '2026-11-16T23:08:53.989165+00:00'),
            ('source.received_at', '2024-10-10T23:59:59.999999Z'),
            ('source_checked_at', '2026-11-16T23:08:53.989164Z'),
            ('opening.signed_on', '2024-10-12'), ('opening.signed_on', '2024-11-31'),
            ('opening.act_date_evidence', 'verified_signature'),
            ('offering.proof.physical_page', 149), ('offering.proof.start', 1093),
            ('offering.proof.stop', 1472), ('offering.proof.candidate_id', '4' * 64),
            ('offering.proof.decision_id', '4' * 64), ('offering.proof.decision_digest', '4' * 64),
            ('offering.proof.review_proof_id', _OPENING_REVIEW), ('offering.proof.stop', 12_001),
            ('opening.proof.native_text', 'raw PDF wording'),
        ))

    def test_rejects_out_of_bounds_and_wrong_scalar_types(self):
        self._reject_payload_mutations(_reference(), (
            ('contest_id', 'contest-fixture'), ('effective_scope.act_id', _CONTEST),
            ('effective_scope.offering_id', _ACT), ('effective_scope.offering_id', None),
            ('effective_scope.kind', 'contest'), ('revision', True), ('revision', 2**53),
            ('source.printed_page', 100_001), ('source.section', 4),
            ('opening.issuer_id', 'https://issuer.example'), ('opening.number', 0),
            ('opening.number', 1.0), ('offering.code', 10_000),
            ('offering.title', 'A' * 97), ('offering.title', 'A\nB'),
            ('offering.title', 'A\ud800B'), ('offering.title', 'A\u202eB'),
            ('offering.area', 'A '), ('offering.specialty', 'https://private.example'),
        ))

    def test_bounded_input_and_exact_envelope(self):
        message = _envelope(_reference())
        raw = wire.canonical(message)
        size_limit = wire.MAX_WIRE_BYTES
        self.assertEqual(official_wire.decode_envelope(raw.ljust(size_limit)), message)
        malformed = [raw.ljust(size_limit + 1), raw.replace(b'"kind":', b'"kind":"catalog_revision","kind":', 1),
                     raw.replace(b'"sequence":1', b'"sequence":Infinity'), b'{"sequence":' + b'9' * 5000 + b'}',
                     b'\xff', b'[' * 2000, b'[]', raw.decode()]
        for bad in malformed:
            with self.assertRaises(wire.ContractError):
                official_wire.decode_envelope(bad)
        for key, value in [
            ('schema_version', '1.0.0'), ('schema_version', '2.1.0'),
            ('subject', 'vps-transfer'), ('stream', 'vps-commands'),
            ('payload_digest', '0' * 64), ('seq', 1), ('sequence', False), ('kind', 'refresh'),
        ]:
            with self.subTest(key=key, value=value), self.assertRaises(wire.ContractError):
                official_wire.validate_envelope({**message, key: value})

    def test_v1_and_v2_fail_closed_at_each_others_entry_point(self):
        official = _envelope(_reference())
        synthetic = json.loads(Path(__file__).with_name('synthetic.json').read_bytes())['payload']
        legacy = {**_envelope(synthetic), 'schema_version': '1.0.0'}
        self.assertEqual(wire.validate_envelope(legacy), legacy)
        with self.assertRaises(wire.ContractError):
            official_wire.decode_envelope(wire.canonical(legacy))
        with self.assertRaises(wire.ContractError):
            wire.validate_envelope(official)
        with self.assertRaises(wire.ContractError):
            official_wire.validate_envelope({**legacy, 'schema_version': '2.0.0'})

    def test_supports_offering_withdrawal_and_contest_withdrawal(self):
        payload = _retraction()
        for scope in (payload['effective_scope'], _reference()['effective_scope']):
            payload['effective_scope'] = scope
            message = _envelope(payload)
            self.assertEqual(official_wire.decode_envelope(wire.canonical(message)), message)
        self._reject_payload_mutations(payload, (
            ('effective_scope.kind', 'contest'), ('effective_scope.offering_id', _CONTEST),
            ('reason', 'retired'), ('offering', {}), ('facts', []), ('proof.stop', 910),
        ))

    def test_supports_typed_contest_identity_corrections(self):
        payload = _retraction()
        del payload['reason']
        payload['variant'] = 'identity_correction'
        changes = (
            {'kind': 'alias', 'canonical_contest_id': _TARGET},
            {'kind': 'merge', 'surviving_contest_id': _TARGET},
            {'kind': 'split', 'successor_contest_ids': [_TARGET, _SUCCESSOR]},
        )
        for change in changes:
            with self.subTest(change=change):
                payload['change'] = change
                message = _envelope(payload)
                self.assertEqual(official_wire.decode_envelope(wire.canonical(message)), message)
        self._reject_payload_mutations(payload, (
            ('variant', 'current'), ('change.kind', 'rename'),
            ('change.successor_contest_ids', [_TARGET]), ('change.successor_contest_ids', [_TARGET, _TARGET]),
            ('change.successor_contest_ids', [_CONTEST, _SUCCESSOR]), ('change.successor_contest_ids', [_ACT, _TARGET]),
            ('change.successor_contest_ids', [_TARGET] * 9), ('change.surviving_contest_id', _TARGET),
            ('effective_scope', _reference()['effective_scope']), ('reroute_private_selection', True),
        ))
