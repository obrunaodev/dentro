from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase

from pypdf import PdfReader, PdfWriter

from rebuild.listings import reader_act_evidence, reader_issue_opening
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_http import retain
from rebuild.listings.test_municipal_archive_referrals import pdf
from rebuild.listings.test_municipal_journal import ARCHIVE, DAY, NAME, OWNER, PORTAL, SCOPE, listing

ISSUER = 'PREFEITURA MUNICIPAL DE BELO HORIZONTE'
MASTHEAD = [NAME, '25/11/2026']
PAGE = [*MASTHEAD, ISSUER, 'EDITAL DE ABERTURA DE INSCRICOES','CONCURSO PUBLICO N. 004/2026',
        'A Prefeitura Municipal de Belo Horizonte faz saber que estarao abertas as inscricoes para',
        'Concurso Publico, para provimento dos cargos constantes no Anexo I.']
REGIME = 'O regime juridico sera o celetista.'
SIGN = ['Belo Horizonte, 24 de novembro de 2026.','Maria da Silva','Prefeita Municipal',ISSUER]
URL = ARCHIVE+'edicao.pdf'


def fixture(folder):
    pages = [PAGE,[*MASTHEAD,ISSUER,REGIME,*SIGN],[*MASTHEAD,'CAMARA MUNICIPAL DE OUTRA CIDADE','PORTARIA 12/2026']]
    output = BytesIO()
    writer = PdfWriter()
    for page in pages:
        writer.add_page(PdfReader(BytesIO(pdf(page))).pages[0])
    writer.write(output)
    raw = output.getvalue()
    capture = listing(ARCHIVE,NAME,OWNER).raw.replace(b'a.pdf',b'edicao.pdf')
    text = _pdf_text(raw,monotonic()+15)
    sha,listing_sha,text_sha = (retain(folder,value) for value in (raw,capture,'\f'.join(text).encode()))
    journal = dict(scope=SCOPE,title=NAME.lower(),issuer_portal=PORTAL,archive=ARCHIVE)
    profile = dict(adapter='portal',protocol='scoped-edition-daily',edition_scope=SCOPE,edition_issuer=ISSUER.lower(),edition_journal=journal)
    root = dict(id='municipal-fixture',scope=SCOPE,kind='publication_directory',branch='executive')
    proof = dict(daily_reader=dict(state='ready',scope=SCOPE,issuer=ISSUER.lower(),edition_journal=journal),root=ARCHIVE,
                 issuer_portal=PORTAL,verification='issuer_portal_and_dated_edition')
    target = dict(profile=profile,root=root,url=ARCHIVE,publisher_evidence=proof)
    day = DAY.isoformat()
    edition = dict(date=day,reader='dated_pdf_archive',edition_url=URL,edition_sha256=sha,listing_sha256=listing_sha,
                   page_text_sha256=text_sha,pages=len(text))
    requests = [dict(url=u,sha256=s,method='GET',status=200,parent=p) for u,s,p in
                [(ARCHIVE,listing_sha,None),(URL,sha,ARCHIVE)]]
    checkpoint = dict(day=day,adapter='portal',root=root,root_url=ARCHIVE,editions=[edition],requests=requests)
    lead = dict(kind='page_lead',page=1,date=day,url=URL,pdf_sha256=sha,page_text_sha256=text_sha)
    return checkpoint,lead,target


class MunicipalIssueOpeningTests(TestCase):
    def test_original_header_body_regime_and_signature_belong_to_one_act(self):
        with TemporaryDirectory() as tmp:
            folder=Path(tmp); checkpoint,lead,target=fixture(folder)
            first=reader_act_evidence.replay(checkpoint,lead,folder,target)
            self.assertEqual((first['identity']['identifier'],first['identity']['signed_on']),('4/2026','2026-11-24'))
            self.assertEqual(reader_act_evidence.replay(checkpoint,dict(lead),folder,target),first)
            for pos in (2,3):
                with self.assertRaisesRegex(ValueError,'heading'):
                    reader_act_evidence.replay(checkpoint,dict(lead,page=pos),folder,target)
            (folder/lead['pdf_sha256']).write_bytes(b'%PDF-forged')
            with self.assertRaisesRegex(ValueError,'digest'):
                reader_act_evidence.replay(checkpoint,lead,folder,target)

    def test_intervening_act_wrong_authority_amendment_and_temporary_selection_are_withheld(self):
        finish=[*MASTHEAD,ISSUER,REGIME,*SIGN]
        invalid=[[*PAGE, 'ANEXO I – ATRIBUICOES'], [*PAGE,'Processo Seletivo Simplificado'],
                 [*PAGE,'CAMARA MUNICIPAL DE OUTRA CIDADE'], [*PAGE,'PORTARIA 10/2026'],
                 [*PAGE[:2],'RETIFICACAO',*PAGE[2:]]]
        for first in invalid:
            with self.subTest(content=first),self.assertRaises(ValueError):
                reader_issue_opening.qualify(SCOPE,['\n'.join(first),'\n'.join(finish)],0,DAY,URL,'a'*64)
        for other in ([*MASTHEAD,'CAMARA MUNICIPAL DE OUTRA CIDADE',REGIME,*SIGN],
                      [*MASTHEAD,ISSUER,*SIGN], [*MASTHEAD,ISSUER,REGIME]):
            with self.subTest(other=other),self.assertRaises(ValueError):
                reader_issue_opening.qualify(SCOPE,['\n'.join(PAGE),'\n'.join(other)],0,DAY,URL,'a'*64)

    def test_held_recheck_selects_only_the_start_of_an_opening(self):
        from rebuild.listings.recheck_ciga_openings import _municipal_editions

        with TemporaryDirectory() as tmp:
            folder=Path(tmp); checkpoint,lead,target=fixture(folder)
            checkpoint.update(reader_publications=[0,1,2],publications=[dict(lead,page=n) for n in (2,1,3)])
            self.assertEqual(list(_municipal_editions(checkpoint,target,folder)),[1])
