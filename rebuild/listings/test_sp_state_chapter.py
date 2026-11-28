"""Exercise the Executive journal reader without issuing any publisher requests."""
from copy import deepcopy
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase

from rebuild.catalog.reader_act_delivery import _issuer_ids
from rebuild.core.encoding import canonical
from rebuild.listings import reader_act_evidence, reader_sp_chapter, source_sp_chapter as chapter
from rebuild.listings import date_range, source_sp_doe as doe
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from rebuild.listings.test_daily_local_openings import document
from tools.verify_sp_state_chapter import PROFILE, ROOT


DAY = date(2032, 11, 10)
JOURNAL, SECTION, PARENT, AGENCY, ID = [f'00000000-0000-4000-8000-{n:012}' for n in range(5)]
ISSUER = 'Agência de Serviços Estaduais - ASE'
TITLE = 'Edital nº 15/2032'
TEXT = ('<p>A Agência de Serviços Estaduais – ASE, no uso de suas atribuições, torna pública a abertura de '
        'inscrições para concurso público para provimento de empregos públicos permanentes. '
        'São Paulo, 9 de novembro de 2032.</p>')


def records():
    js = chapter.journals_url(DAY)
    ss = chapter.sections_url(DAY, JOURNAL)
    ls = chapter.summary_url(DAY, JOURNAL, SECTION)
    article = doe.API + '/v2/publications/' + ID
    row = dict(id=ID, title=TITLE, hierarchy='Executivo > Gestão > Secretaria de Serviços > ' + ISSUER,
               secondLevelSectionId=PARENT, thirdLevelSectionId=AGENCY, slug='executivo/servicos/edital-15',
               date=DAY.isoformat()+'T08:00:00', isLegacy=False, excerpt='Abertura de concurso público')
    original = dict(id=ID, journalId=JOURNAL, journal='Executivo', firstLevelSectionId=SECTION,
                    firstLevelSectionName='Gestão', secondLevelSectionId=PARENT, secondLevelSectionName='Secretaria de Serviços',
                    section=ISSUER, sectionId=AGENCY, slug=row['slug'], title=TITLE, content=TEXT, attachments=[],
                    authCode='2032.11.09.1.2.3.4', date=DAY.isoformat())
    return {js: {'count': 1, 'items': [{'id': JOURNAL, 'name': 'Executivo'}]},
            ss: {'count': 1, 'items': [{'id': SECTION, 'name': 'Gestão', 'journalId': JOURNAL}]},
            ls: {'pages': 1, 'pageSize': 10, 'publications': [row]}, article: original}


def observe(root, data):
    def boundary(url, *args, **kwargs):
        if url == doe.ROOT:
            return Response(url, 'Diário Oficial do Estado de São Paulo'.encode(), 200, {'content-type': 'text/html'})
        if isinstance(data[url], bytes):
            return Response(url, data[url], 200, {'content-type': 'application/pdf'})
        return Response(url, canonical(data[url]), 200, {'content-type': 'application/json'})

    def fetch(*args, **kwargs):
        return OfficialFetch(*args, network=boundary, **kwargs)
    return date_range.observe((ROOT, doe.ROOT, PROFILE, DAY), (DAY, DAY), root, {}, monotonic()+10,
                              fetch_class=fetch)


class StateChapterTests(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.records = records()
        self.payload = observe(self.folder, self.records)
        self.item, = self.payload['publications']
        _, _, _, chain = reader_sp_chapter.verified(self.payload, self.item, self.folder)
        proof = dict(chain, scope=chapter.SCOPE, root=doe.ROOT, verification=chapter.QUALIFICATION, chapter='Executivo')
        self.target = dict(root=ROOT, url=doe.ROOT, profile=PROFILE, publisher_evidence=proof)

    def test_full_chain_admits_the_subordinate_employer_and_is_replayable(self):
        self.assertEqual(self.payload['state'], 'checked')
        for _ in range(2):
            act = reader_act_evidence.replay(self.payload, self.item, self.folder, self.target)
            self.assertEqual((act['beneficiary']['name'], act['identity']['identifier'], act['identity']['signed_on']),
                             (ISSUER, '15/2032', '2032-11-09'))
            self.assertEqual(_issuer_ids(act['beneficiary']), {act['identity']['issuer_id']})

    def test_unknown_edition_and_truncated_section_have_different_states(self):
        js, _, ls, _ = self.records
        for url, changes, state in ((js, dict(count=0, items=[]), 'checked'), (ls, dict(pages=2), 'blocked')):
            with self.subTest(url=url):
                data = deepcopy(self.records)
                data[url].update(changes)
                outcome = observe(self.folder, data)
                self.assertEqual(outcome['state'], state)
                self.assertEqual(outcome['publications'], [])

    def test_wrong_child_or_date_and_borrowed_parent_cannot_sign(self):
        for key, value in [('section', 'Outra agência'), ('sectionId', PARENT), ('date', '2032-11-09')]:
            with self.subTest(key=key):
                data = deepcopy(self.records)
                data[self.item['url']][key] = value
                self.assertTrue(observe(self.folder, data)['gaps'])
        broken = deepcopy(self.payload)
        next(r for r in broken['requests'] if r['url'] == self.item['url'])['parent'] = doe.ROOT
        with self.assertRaisesRegex(ValueError, 'uniquely rooted'):
            reader_act_evidence.replay(broken, self.item, self.folder, self.target)

    def test_unverified_regime_or_issuer_as_recipient_is_held(self):
        for old, new in [('empregos públicos permanentes', 'vagas'), ('A Agência', 'Para a Agência')]:
            with self.subTest(new=new):
                data = deepcopy(self.records)
                data[self.item['url']]['content'] = TEXT.replace(old, new)
                payload = observe(self.folder, data)
                with self.assertRaises(ValueError):
                    reader_act_evidence.replay(payload, payload['publications'][0], self.folder, self.target)

    def test_regime_from_exact_numbered_pdf_on_its_first_page(self):
        file_id = '33333333-9999-4333-9000-123456789012'
        url = doe.API + '/v2/publications/attachment/downloadattachment/' + file_id
        actual = self.records[self.item['url']]
        actual['content'] = TEXT.replace('empregos públicos permanentes', 'vagas')
        actual['attachments'] = [{'id': file_id, 'name': 'Abertura.pdf'}]
        for identifier in ('15/2032', '19/2032'):
            self.records[url] = document([f'Edital {identifier} - Concurso Público',
                'A Agência de Serviços Estaduais - ASE torna pública a abertura de concurso público.',
                'Os contratados ficam sujeitos ao regime da CLT.'])
            data = observe(self.folder, self.records)
            item, = data['publications']
            if identifier == '15/2032':
                evidence = reader_act_evidence.replay(data, item, self.folder, self.target)
                self.assertEqual(evidence['identity']['identifier'], identifier)
            else:
                with self.assertRaisesRegex(ValueError, 'regime'):
                    reader_act_evidence.replay(data, item, self.folder, self.target)
