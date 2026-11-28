import copy
import gzip
import unittest
from pathlib import Path
from unittest.mock import Mock

from rebuild.publishers.publisher import current_anchor, digest, extract_page, load_artifacts, load_municipal_page_proofs, validate
from rebuild.institutions.normalize import normalize
from rebuild.institutions.source import decode
from rebuild.core.encoding import canonical


ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / 'docs/verification/dentro-rebuild/evidence/c21-tribunal-diary-trace'


class DirectoryAnchorTests(unittest.TestCase):
    directory = 'https://portal.example.gov.br/government/directory'
    member_path = '/institution/research'
    profile = 'https://portal.example.gov.br' + member_path
    provider = 'example-state-registry'
    check_policy = '1' * 64
    revision = '2' * 64
    member_id = 'institution:' + digest((provider + '\0' + profile).encode())

    def read_anchor(self, hrefs, *, captured_directory=None):
        snapshot = [
            {'source_key': 'profile', 'url': self.profile},
            {'source_key': 'directory', 'url': captured_directory or self.directory},
        ]
        membership = [
            {'source_key': 'directory', 'selector': {'tag': 'a', 'attrs': {'href': href}}}
            for href in hrefs
        ]
        evidence = {'source_key': 'profile', 'locator': {'membership': membership}}
        connection = Mock()
        connection.execute.side_effect = [
            Mock(**{'fetchone.return_value': ('observed', self.revision, self.check_policy, self.provider,
                                              self.directory)}),
            Mock(**{'fetchone.return_value': (self.member_id,'Instituto Estadual de Pesquisa')}),
            Mock(**{'fetchone.return_value': ('Instituto Estadual de Pesquisa', evidence, snapshot)}),
        ]
        return current_anchor(connection, {'institution': {
            'directory_scope_key': 'example-executive', 'directory_policy_digest': self.check_policy,
            'directory_provider': self.provider, 'directory_native_id': self.profile,
            'institution_id': self.member_id, 'name': 'Instituto Estadual de Pesquisa',
        }})

    def test_resolves_relative_or_absolute_href_from_the_captured_directory(self):
        for href in (self.member_path, '../institution/research', self.profile):
            with self.subTest(href=href):
                self.assertEqual(self.read_anchor([href]), self.revision)

    def test_rejects_sibling_or_foreign_targets(self):
        for href in ('/institution/sibling', 'https://foreign.example.gov.br/institution/research',
                     '//foreign.example.gov.br/institution/research', self.profile + '?other=true'):
            with self.subTest(href=href), self.assertRaisesRegex(ValueError, 'membership proof'):
                self.read_anchor([href])

    def test_rejects_foreign_source_even_if_its_anchor_points_at_the_exact_member(self):
        with self.assertRaisesRegex(ValueError, 'membership proof'):
            self.read_anchor([self.profile], captured_directory='https://foreign.example.gov.br/directory')

    def test_rejects_two_locators_that_resolve_to_the_same_member(self):
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            self.read_anchor([self.member_path, self.profile])

    def test_real_legacy_binding_requires_current_name_and_exact_https_receipts(self):
        proof = EVIDENCE.parent/'cgu-registry-20261118'
        registry = decode((proof/'registry.json').read_bytes())
        snapshot = normalize(decode(gzip.decompress((proof/'capture.json.gz').read_bytes())),registry)
        seed, = snapshot['records']
        directory = decode((ROOT/'rebuild/institutions/directories.json').read_bytes())['gov-br-executive-directory']
        directory_digest = digest(canonical(directory))
        legacy = 'http://www.gov.br/cgu/pt-br/'
        member_id = 'institution:'+digest(('gov-br\0'+legacy).encode())
        opening_pdf = proof.parent/'cgu-opening-20261009'/'dou-sec3-p155.pdf'
        policy,_,_ = load_artifacts(proof/'opening-publisher-policy.json',opening_pdf)
        self.assertEqual(policy['institution'],{'institution_id':seed['institution_id'],'name':seed['name'],
                         'directory_scope_key':directory['key'],'directory_policy_digest':directory_digest,
                         'directory_provider':'gov-br','directory_native_id':legacy})

        def check(documents, name):
            connection = Mock()
            connection.execute.side_effect = [
                Mock(**{'fetchone.return_value':('observed',self.revision,directory_digest,'gov-br',directory['url'])}),
                Mock(**{'fetchone.return_value':(member_id,name)}),
                Mock(**{'fetchone.return_value':(seed['name'],seed['evidence'],documents)}),
            ]
            return current_anchor(connection,policy)

        docs = snapshot['metadata']
        self.assertEqual(check(docs,seed['name']),self.revision)
        with self.assertRaisesRegex(ValueError,'membership proof'):
            check(docs,'Different directory name')
        for field,value in (('url',seed['native_id']+'/sibling'),('sha256','9'*64)):
            changed = copy.deepcopy(docs)
            next(item for item in changed if item['source_key']=='legacy-upgrade')[field] = value
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,'membership proof'):
                check(changed,seed['name'])


class PublisherEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy, cls.raw, cls.text = load_artifacts(
            ROOT / 'rebuild/publishers/tribunal_policy.json',
            EVIDENCE / 'dou-2025-07-31-section-3-page-212.pdf')

    def test_municipal_pages_reverify_against_retained_edition_sources(self):
        policy, proofs = load_municipal_page_proofs(ROOT / 'rebuild/publishers/municipal_policy.json')
        self.assertEqual(len(proofs), 2)
        self.assertEqual({row['receipt']['edition_id'] for row in proofs}, {7803, 7807})
        self.assertEqual({row['receipt']['page_number'] for row in proofs}, {11, 55})

    def test_municipal_receipt_tampering_is_rejected(self):
        import json
        import tempfile

        evidence = ROOT / 'docs/verification/dentro-rebuild/evidence/c22-shared-municipal-publisher'
        for field, value in (('edition_pdf_digest','0'*64),('page_digest','0'*64),('page_number',54),
                             ('issuer','Pretend issuer'),('act_identifier','Different act')):
            with tempfile.TemporaryDirectory() as temp:
                copied = Path(temp)
                for path in evidence.iterdir():
                    if path.is_file():
                        target = copied / path.name
                        if path.suffix == '.pdf' and path.stat().st_size > 1_000_000:
                            target.symlink_to(path)
                        else:
                            target.write_bytes(path.read_bytes())
                receipt_path = copied / 'act-493974-page-receipt.json'
                receipt = json.loads(receipt_path.read_text())
                receipt[field] = value
                receipt_path.write_text(json.dumps(receipt))
                with self.assertRaises(ValueError):
                    load_municipal_page_proofs(ROOT / 'rebuild/publishers/municipal_policy.json', copied)

    def test_tampered_issue_and_page_pdf_bytes_are_rejected(self):
        import tempfile

        evidence = ROOT / 'docs/verification/dentro-rebuild/evidence/c22-shared-municipal-publisher'
        for filename in ('edition-7803.pdf', 'act-493974-page-55.pdf'):
            with tempfile.TemporaryDirectory() as temp:
                copied = Path(temp)
                for path in evidence.iterdir():
                    if not path.is_file():
                        continue
                    target = copied / path.name
                    if path.suffix == '.pdf' and path.stat().st_size > 1_000_000:
                        target.symlink_to(path)
                    else:
                        target.write_bytes(path.read_bytes())
                target = copied / filename
                original = target.read_bytes()
                if target.is_symlink():
                    target.unlink()
                target.write_bytes(original + b'tampered')
                with self.assertRaises(ValueError):
                    load_municipal_page_proofs(ROOT / 'rebuild/publishers/municipal_policy.json', copied)

    def test_native_pdf_reextraction_matches_saved_digest(self):
        self.assertIn('EDITAL Nº 14 TRF DA 6ª REGIÃO', self.text)
        self.assertEqual(validate(self.policy, self.raw, extract_page(self.raw)), self.policy['reader']['page_digest'])

    def test_rejects_issuer_act_date_page_and_digest_mismatches(self):
        cases = (
            ('issuing_authority', 'Tribunal Regional Federal da 1ª Região'),
            ('act_identifier', 'EDITAL Nº 15 TRF DA 6ª REGIÃO'),
            ('act_date', '2025-07-29'),
            ('publication_date', '2025-08-01'),
            ('page', 213),
            ('page_digest', '0' * 64),
        )
        for field, wrong in cases:
            with self.subTest(field=field):
                candidate = copy.deepcopy(self.policy)
                candidate['reader'][field] = wrong
                with self.assertRaises(ValueError):
                    validate(candidate, self.raw, self.text)

    def test_rejects_wrong_issuer_act_text_or_body(self):
        for text in (self.text.replace('TRIBUNAL REGIONAL FEDERAL DA 6ª REGIÃO', 'TRIBUNAL REGIONAL FEDERAL DA 1ª REGIÃO'),
                     self.text.replace('EDITAL Nº 14', 'EDITAL Nº 15')):
            with self.assertRaises(ValueError):
                validate(self.policy, self.raw, text)
        with self.assertRaises(ValueError):
            validate(self.policy, self.raw + b' altered', self.text)


if __name__ == '__main__':
    unittest.main()
