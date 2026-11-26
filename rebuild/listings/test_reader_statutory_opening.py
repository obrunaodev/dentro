from datetime import date
import unittest

from rebuild.listings.reader_municipal_opening import qualify


PAGE = """Município de Exemplo/SC. Concurso Público nº 22/2026
Edital nº 001/2026 – Edital de Abertura das Inscrições
O representante legal do Poder Executivo de Exemplo/SC, no uso de suas atribuições,
faz saber, por este edital, a realização e o regramento do Concurso Público nº 22/2026,
para os cargos públicos do Capítulo II, cujo provimento será regido pelo Regime Estatutário."""
SIGN = """Exemplo/SC, em 24 de novembro de 2026.
Assinado de forma digital
Jane Oliveira,
Prefeita Municipal."""


def original(text):
    return qualify('municipal:executive:42:4205308', 'Prefeitura Municipal de Exemplo', text,
                   date(2026,11,25), dict(url='https://example.gov.br/original.pdf',
                                          document_digest='7'*64,proof_id='2'*64))


class StatutoryOpeningTests(unittest.TestCase):
    def test_separately_numbered_concursos_have_distinct_original_act_keys(self):
        from rebuild.events.act_snapshots_evidence import act_key
        evidence = original(PAGE + '\f' + SIGN)
        self.assertEqual(evidence['identity']['identifier'],'1/2026 (Concurso Público 22/2026)')
        self.assertEqual(evidence['identity']['signed_on'],'2026-11-24')
        other = original(PAGE.replace('22/2026','23/2026') + '\f' + SIGN)
        self.assertNotEqual(act_key(evidence['identity']),act_key(other['identity']))

    def test_excludes_cross_issuer_outcomes_temp_terms_annex_forms_and_conflicting_ids(self):
        for bad in (PAGE.replace('Executivo de Exemplo','Executivo de Outro'),PAGE.replace('Exemplo/SC','Exemplo/PR'),
                    'Retificação '+PAGE, PAGE.replace('22/2026','23/2026',1),
                    PAGE + ' A contratação será realizada por prazo determinado.',
                    PAGE + ' Pelo período de afastamento da servidora substituída.',
                    PAGE + '\fANEXO IV – Formulário\n'):
            with self.subTest(bad=bad[:70]), self.assertRaises(ValueError):
                original(bad + '\n' + SIGN)
