"""Exercise independent institutional profile and gazette issuer evidence."""
from dataclasses import replace
from unittest import TestCase

from rebuild.core.encoding import digest
from rebuild.catalog.handoff_issuer_policy import IssuerPolicy, verify


PROFILE = 'https://registry.example.gov.br/units/institute'
SITE = 'http://agency.example.gov.br'
HOME = 'https://agency.example.gov.br/'
LEGAL = 'Instituto de Pesquisa Regional'
ALIAS = 'IPR-EX'
NAME_PROOF = '<p>Art. 1º O Instituto de Pesquisa Regional &ndash; IPR-EX &ndash; tem sede.</p>'
NOTICE = 'EXTRATO DO EDITAL Nº 04/2031, CONCURSO\nPÚBLICO DO IPR-EX.\nO Instituto de Pesquisa Regional – IPR-EX, no uso ...'
FIELD = (f'<section><h3>Site</h3><div class="field--name-field-pagina-na-internet field--type-link">'
         f'<a href="{SITE}">Portal</a></div></section>')


def capture(field):
    return f'<html><head><link rel="canonical" href="{PROFILE}"/></head><body>{field}</body></html>'.encode()


def nomination(raw):
    return IssuerPolicy('institution:'+digest(('example\0'+PROFILE).encode()),'example-scope','1'*64,'example',
        PROFILE,digest(raw),f'{LEGAL} - IPR',SITE,LEGAL,ALIAS,digest(NAME_PROOF.encode()),'2'*64)


def direct(home):
    return {'requested_url':home,'url':home,'hops':[{'url':home,'status':200}]}


class HandoffIssuerPolicyTests(TestCase):
    def test_selected_site_and_exact_initial_gazette_name_bind(self):
        raw = capture(FIELD)
        result = verify(nomination(raw),raw,NAME_PROOF,NOTICE,HOME,direct(HOME))
        self.assertEqual((result['site_href'],result['issuer_homepage']), (SITE,HOME))

    def test_wrong_site_field_unrelated_and_multiple_links_fail(self):
        for field in (f'<a href="{SITE}">Portal</a>', FIELD.replace('Site','Contato'),
                      FIELD.replace('pagina-na-internet','contato'),
                      FIELD.replace('</div>',f'<a href="{SITE}">Outra</a></div>'), FIELD+FIELD,
                      FIELD.replace('<a ', '<template><a ').replace('</a>','</a></template>'),
                      FIELD.replace('href=',f'href="{SITE}" href=')):
            raw = capture(field)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError,'Site'):
                verify(nomination(raw),raw,NAME_PROOF,NOTICE,HOME,direct(HOME))
        raw = capture(FIELD.replace('Site','Contato').replace('pagina-na-internet','contato'))
        with self.assertRaises(TypeError):
            replace(nomination(raw),site_label='Contato',site_class='field--name-field-contato')

    def test_clean_root_and_direct_successful_https_receipt_required(self):
        raw = capture(FIELD)
        for home in (HOME.replace('agency','organizer'),HOME+'concurso',HOME+'>',HOME+'?ref=home',
                     HOME.replace('agency','user@agency'),HOME.replace('.br/','.br:443/'),
                     HOME.replace('https','http'),HOME.replace('agency','www.agency')):
            with self.subTest(home=home), self.assertRaises(ValueError):
                verify(nomination(raw),raw,NAME_PROOF,NOTICE,home,direct(home))
        transport = dict(direct(HOME),hops=[{'url':HOME,'status':301},{'url':HOME,'status':200}])
        with self.assertRaises(ValueError):
            verify(nomination(raw),raw,NAME_PROOF,NOTICE,HOME,transport)

    def test_shared_host_wrong_gazette_name_acronym_and_registry_fail(self):
        raw = capture(FIELD)
        for notice in (NOTICE.replace(LEGAL,'Outro Instituto'),NOTICE.replace(ALIAS,'IPR-XX'),
                       'Entidade diferente. '+NOTICE):
            with self.subTest(notice=notice), self.assertRaisesRegex(ValueError,'gazette notice'):
                verify(nomination(raw),raw,NAME_PROOF,notice,HOME,direct(HOME))
        for registry_name in ('Outro Instituto - IPR',f'{LEGAL} - OTHER'):
            with self.subTest(registry_name=registry_name), self.assertRaisesRegex(ValueError,'gazette notice'):
                verify(replace(nomination(raw),registry_name=registry_name),raw,NAME_PROOF,
                       NOTICE,HOME,direct(HOME))
        with self.assertRaisesRegex(ValueError,'provider-bound profile'):
            replace(nomination(raw),institution_id='institution:'+'a'*64)

    def test_profile_and_independent_legal_proof_bytes_are_pinned(self):
        raw = capture(FIELD)
        with self.assertRaisesRegex(ValueError,'proof digest differs'):
            verify(nomination(raw),raw,NAME_PROOF+'.',NOTICE,HOME,direct(HOME))
        with self.assertRaisesRegex(ValueError,'proof digest differs'):
            verify(nomination(raw),raw+b' ',NAME_PROOF,NOTICE,HOME,direct(HOME))
        with self.assertRaisesRegex(ValueError,'independent legal issuer-name'):
            replace(nomination(raw),name_source_sha256=digest(raw))
        tampered = raw.replace(PROFILE.encode(),(PROFILE+'/other').encode())
        with self.assertRaisesRegex(ValueError,'exact captured HTTPS profile URI'):
            verify(nomination(tampered),tampered,NAME_PROOF,NOTICE,HOME,direct(HOME))
