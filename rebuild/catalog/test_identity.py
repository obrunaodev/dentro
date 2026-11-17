"""Exercise exact mirror and authorization policy with synthetic source receipts."""

from dataclasses import replace
from datetime import date
import unittest
from uuid import UUID

from rebuild.catalog.act_assembly import ActBoundary, NativePage, NativeSource, assemble_acts
from rebuild.catalog.identity import ActIdentity, KnownAct, compare_mirror, link_authorization, match_existing_act


AUTHORIZATION_HEADING = tuple('PORTARIA/MGI Nº 5.505, DE 3 DE JULHO DE 2026'.split())
AUTHORITY = NativeSource('diary', '1' * 64, '2' * 64, '3' * 64, '4' * 64)
MIRROR = NativeSource('institution', '5' * 64, '6' * 64, '7' * 64, '8' * 64)
IDS = tuple(UUID(f'00000000-0000-4000-8000-{number:012d}') for number in range(1, 6))


def observed(source=AUTHORITY, *, page=1, edition='first', number='1', day=8, kind='opening', body=('TEXTO',), preface=()):
    caption = 'HOMOLOGAÇÃO' if kind == 'homologation' else 'EDITAL'
    heading = tuple(f'{caption} Nº {number}, DE {day} DE JULHO DE 2026'.split())
    if kind == 'authorization':
        heading = AUTHORIZATION_HEADING
        if body == ('TEXTO',):
            body = tuple('Art. 1º Fica autorizada a realização de concurso público.'.split())
    native = NativePage(page, '9' * 64, 'a' * 64, preface + heading + body + ('ENCERRAMENTO',))
    (assembled,) = assemble_acts(source, (native,), (ActBoundary(page, heading, page, ('ENCERRAMENTO',)),))
    issuer = 'mgi' if kind == 'authorization' else 'federal-employer'
    return ActIdentity(issuer, 'federal-employer', kind, number, date(2026, 7, day), edition, heading, assembled.act)


class IdentityTests(unittest.TestCase):
    def test_full_scoped_text_from_independent_origins_proves_mirror(self):
        opening = observed()
        mirror = observed(MIRROR, page=2, preface=('CAPA',))
        result = compare_mirror(opening, mirror)
        self.assertEqual((result.state, result.reason), ('exact', 'independent_origins_and_equal_scoped_literal'))
        self.assertNotEqual(opening.evidence.source.origin_id, mirror.evidence.source.origin_id)
        same_bytes = replace(MIRROR, document_digest=AUTHORITY.document_digest)
        self.assertEqual(compare_mirror(opening, observed(same_bytes)).reason, 'same_document_and_act_span')
        self.assertEqual(compare_mirror(opening, observed(same_bytes, page=2)).state, 'pending')

    def test_caption_date_scope_same_source_and_unseen_text_hold(self):
        left = observed(kind='homologation', number='14', day=30)
        later = observed(MIRROR, kind='homologation', number='14', day=31)
        self.assertEqual(compare_mirror(left, later).state, 'pending')
        for right in (observed(MIRROR, edition=None), observed(MIRROR, edition='second'),
                      observed(MIRROR, body=('OUTRO',)),
                      observed(replace(MIRROR, source_key=AUTHORITY.source_key)),
                      observed(replace(MIRROR, receipt_binding=AUTHORITY.receipt_binding))):
            with self.subTest(right=right):
                self.assertEqual(compare_mirror(observed(), right).state, 'pending')

    def test_replay_reuses_only_one_uncontested_existing_opaque_id(self):
        opening = observed()
        mirror = observed(MIRROR)
        existing = KnownAct(IDS[0], opening)
        separate = KnownAct(IDS[1], observed(number='33'))
        self.assertEqual(match_existing_act(mirror, (separate, existing)).act_id, existing.act_id)
        self.assertEqual(match_existing_act(mirror, (existing, separate)).act_id, existing.act_id)
        self.assertEqual(match_existing_act(mirror, (separate,)).state, 'unmatched')
        for possible in (opening, observed(day=9)):
            result = match_existing_act(mirror, (existing, KnownAct(IDS[2], possible)))
            self.assertEqual((result.state, result.act_id), ('pending', None))

    def test_equal_edital_number_does_not_join_distinct_issuers(self):
        other = replace(observed(MIRROR), issuer_id='different-employer')
        self.assertEqual(compare_mirror(observed(), other).state, 'distinct')
        self.assertEqual(compare_mirror(observed(), replace(other, evidence=observed().evidence)).state, 'pending')
        with self.assertRaisesRegex(ValueError, 'exact in-act heading'):
            compare_mirror(observed(), replace(observed(MIRROR), act_date=date(2026, 7, 7)))

    def test_editionless_authorization_replay_reuses_its_identity(self):
        authorization = observed(kind='authorization', number='5.505', day=3, edition=None)
        mirror = observed(MIRROR, kind='authorization', number='5.505', day=3, edition=None)
        existing = KnownAct(IDS[0], authorization)
        self.assertEqual(match_existing_act(authorization, (existing,)).act_id, existing.act_id)
        self.assertEqual(match_existing_act(mirror, (existing,)).act_id, existing.act_id)

    def test_relabeling_an_opening_cannot_supply_an_authorization(self):
        ordinary = observed(body=tuple('Art. 1º Fica autorizada a realização de concurso público.'.split()))
        mislabeled = replace(ordinary, kind='authorization')
        opening = observed(MIRROR, number='2', body=('CONFORME', 'AUTORIZADO', 'PELA') + ordinary.heading)
        self.assertIsNone(link_authorization(IDS[0], mislabeled, IDS[1], IDS[2], opening))

    def test_broad_authorization_has_two_independent_edition_edges(self):
        authorization = observed(kind='authorization', number='5.505', day=3, edition=None)
        clause = ('CONFORME', 'AUTORIZADO', 'PELA') + AUTHORIZATION_HEADING
        first = observed(MIRROR, body=clause)
        second = observed(MIRROR, number='2', edition='second', body=clause)
        one = link_authorization(IDS[0], authorization, IDS[1], IDS[2], first)
        two = link_authorization(IDS[0], authorization, IDS[3], IDS[4], second)
        self.assertEqual(one.authorization_act_id, two.authorization_act_id)
        self.assertNotEqual(one.contest_id, two.contest_id)
        self.assertEqual(one.reference.words, clause)
        self.assertEqual(one.reference.start, len(first.heading))
        self.assertEqual(one.reference.stop, len(first.heading) + len(clause))
        self.assertEqual(two.opening_evidence, second.evidence)

    def test_bare_duplicate_or_wrong_subject_authorization_clauses_hold(self):
        authorization = observed(kind='authorization', number='5.505', day=3, edition=None)
        clause = ('CONFORME', 'AUTORIZADO', 'PELA') + AUTHORIZATION_HEADING
        openings = (observed(MIRROR, body=AUTHORIZATION_HEADING), observed(MIRROR, body=clause + clause),
                    observed(MIRROR, day=2, body=clause),
                    replace(observed(MIRROR, body=clause), subject_id='different-employer'))
        for opening in openings:
            with self.subTest(opening=opening):
                self.assertIsNone(link_authorization(IDS[0], authorization, IDS[1], IDS[2], opening))
        with self.assertRaisesRegex(ValueError, 'Distinct opaque'):
            link_authorization(IDS[0], authorization, IDS[1], IDS[1], observed(MIRROR, body=clause))
