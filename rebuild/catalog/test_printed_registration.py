"""Test one exact official wording and different calendar, issuer and clock scopes."""
from dataclasses import replace
from datetime import datetime
from unittest import TestCase

from .printed_registration import ApprovedClockZone, ReviewedPassage, parse_printed_registration


_DOCUMENT = 'a' * 64
_SCOPE = 'b' * 64
_EMATER = (
    '5.2.2. Para se inscrever, o candidato deverá acessar o endereço eletrônico '
    'www.gestaodeconcursos.com.br das 9 (nove) horas do dia 30 de setembro de 2026 '
    'às 17 (dezessete) horas do dia 30 de outubro de 2026, por meio do link '
    'correspondente às inscrições do Concurso Público da EMATER-MG – Edital nº 01/2026, '
    'e efetuar sua inscrição conforme os procedimentos estabelecidos a seguir:'
)
_BRASILIA = (
    '1.7. Toda menção a horário neste edital terá como referência o horário oficial da cidade de Brasília (DF).'
)


def _passage(text, page, start=0, *, document=_DOCUMENT, scope=_SCOPE):
    return ReviewedPassage(document, scope, page, start, start + len(text.split()), text)


def _registration(
    start='7 (sete) horas do dia 29 de fevereiro de 2032',
    end='14 (quatorze) horas do dia 3 de março de 2032',
):
    return (
        '8.4. Para se inscrever, o candidato deverá acessar o endereço eletrônico '
        f'https://inscricoes.example.org/selecao das {start} às {end}, '
        'por meio do link correspondente às inscrições do Concurso Público do Instituto do Vale '
        '- Edital nº 274/2032, e efetuar sua inscrição conforme os procedimentos estabelecidos a seguir:'
    )


def _clock(place='Manaus (AM)'):
    return f'2.6. Toda menção a horário neste edital terá como referência o horário oficial da cidade de {place}.'


class PrintedRegistrationTests(TestCase):
    def parse(self, registration=None, clock=None, zone='America/Manaus'):
        clock = _clock() if clock is None else clock
        registration = _registration() if registration is None else registration
        return parse_printed_registration(_passage(registration, 4), _passage(clock, 2),
                                          ApprovedClockZone(clock, zone))

    def test_verified_emater_words_preserve_both_citations_and_unresolved_cutoff(self):
        body = 'a9652ad6908191c1f3766b20386bcfb732de1b646fb22d68312feb00ef3c9316'
        registration = _passage(_EMATER, 8, 193, document=body)
        clock = _passage(_BRASILIA, 1, 487, document=body)
        result = parse_printed_registration(registration, clock, ApprovedClockZone(_BRASILIA, 'America/Sao_Paulo'))
        self.assertEqual((registration.word_end, clock.word_end), (253, 505))
        self.assertIs(result.registration_citation, registration)
        self.assertIs(result.clock_citation, clock)
        self.assertEqual(result.start_local, datetime(2026, 9, 30, 9))
        self.assertEqual(result.end_local_as_printed, datetime(2026, 10, 30, 17))
        self.assertEqual(result.zone, 'America/Sao_Paulo')
        self.assertEqual(result.cutoff_semantics, 'cutoff_semantics_unresolved')

    def test_distinct_leap_day_issuer_hour_and_zone(self):
        result = self.parse()
        self.assertEqual((result.start_local, result.end_local_as_printed),
                         (datetime(2032, 2, 29, 7), datetime(2032, 3, 3, 14)))
        self.assertEqual(result.zone, 'America/Manaus')
        self.assertIsNone(result.start_local.tzinfo)
        self.assertIsNone(result.end_local_as_printed.tzinfo)
        second = self.parse(_registration('21 (vinte e uma) horas do dia 5 de dezembro de 2039',
                                          '22 (vinte e duas) horas do dia 2 de janeiro de 2040'),
                            _clock('Rio Branco (AC)'), 'America/Rio_Branco')
        self.assertEqual((second.start_local, second.end_local_as_printed, second.zone),
                         (datetime(2039, 12, 5, 21), datetime(2040, 1, 2, 22), 'America/Rio_Branco'))

    def test_amendment_and_sibling_scope_cannot_supply_clock(self):
        clock = _passage(_clock(), 2)
        registration = _passage(_registration(), 4)
        approved = ApprovedClockZone(clock.text, 'America/Manaus')
        for wrong in (replace(clock, document_sha256='c' * 64), replace(clock, review_scope_sha256='c' * 64),
                      replace(clock, page=4),):
            with self.subTest(clock=wrong), self.assertRaisesRegex(ValueError, 'same reviewed document scope'):
                parse_printed_registration(registration, wrong, approved)

    def test_requires_exact_registered_clock_mapping(self):
        registration, clock = _passage(_registration(), 4), _passage(_clock(), 2)
        with self.assertRaisesRegex(ValueError, 'exact approved edital-wide clock'):
            parse_printed_registration(registration, clock, ApprovedClockZone(clock.text + ' ', 'America/Manaus'))
        with self.assertRaisesRegex(ValueError, 'unregistered'):
            ApprovedClockZone(clock.text, 'America/Nao_Existe')
        for invalid in ('-03:00', 'UTC', 23):
            with self.subTest(zone=invalid), self.assertRaisesRegex(ValueError, 'local IANA zone'):
                ApprovedClockZone(clock.text, invalid)

    def test_clock_channel_city_conflicts_and_caption_are_held(self):
        for clock in (_clock().replace('neste edital', 'nesta retificação'),
                      _clock().replace('neste edital', 'na prova'),
                      _clock('Manaus e Brasília (DF)'),
                      _clock() + ' Aplicam-se também os horários de Recife.',
                      'Horário oficial de Manaus (AM).'):
            with self.subTest(clock=clock), self.assertRaisesRegex(ValueError, 'edital-wide'):
                self.parse(clock=clock)

    def test_payment_exemption_amendments_captions_and_extra_windows_are_held(self):
        actual = _registration()
        for wording in (actual.replace('Para se inscrever,', 'Para pagar a taxa,'),
                        actual.replace('Para se inscrever,', 'Para solicitar isenção,'),
                        actual.replace('às inscrições do Concurso Público', 'aos recursos do Concurso Público'),
                        actual.replace('Para se inscrever,', 'Na retificação,'),
                        'Inscrições das 9 às 17, consulte o site.',
                        'Prazo antigo: ' + actual,
                        actual + ' Os prazos serão prorrogados até o dia 5.',
                        actual + ' ' + _registration(end='15 (quinze) horas do dia 4 de março de 2032')):
            with self.subTest(wording=wording), self.assertRaisesRegex(ValueError, 'complete online registration'):
                self.parse(registration=wording)

    def test_invalid_and_reversed_dates_and_conflicting_spelled_hours_fail(self):
        for start, end, reason in (
            ('7 (oito) horas do dia 29 de fevereiro de 2032', '14 (quatorze) horas do dia 3 de março de 2032', 'disagree'),
            ('7 (sete) horas do dia 29 de fevereiro de 2031', '14 (quatorze) horas do dia 3 de março de 2031', 'Invalid printed calendar date'),
            ('7 (sete) horas do dia 6 de abril de 2032', '14 (quatorze) horas do dia 3 de março de 2032', 'increasing'),
            ('7 (sete) horas do dia 6 de abril de 2032', '7 (sete) horas do dia 6 de abril de 2032', 'increasing'),
            ('7 (sete) horas do dia 1 de abrilio de 2032', '14 (quatorze) horas do dia 3 de março de 2032', 'calendar month'),
        ):
            with self.subTest(start=start, end=end), self.assertRaisesRegex(ValueError, reason):
                self.parse(_registration(start, end))

    def test_repeated_civil_hour_is_preserved_as_a_literal(self):
        registration = _registration('1 (uma) hora do dia 3 de novembro de 2024',
                                     '19 (dezenove) horas do dia 30 de novembro de 2024')
        result = self.parse(registration, _clock('Nova Iorque (NY)'), 'America/New_York')
        self.assertEqual(result.start_local, datetime(2024, 11, 3, 1))
        self.assertIsNone(result.start_local.tzinfo)
        self.assertEqual(result.cutoff_semantics, 'cutoff_semantics_unresolved')

    def test_passage_word_bounds_and_literal_controls_are_validated(self):
        with self.assertRaisesRegex(ValueError, 'reviewed passage'):
            ReviewedPassage(_DOCUMENT, _SCOPE, 4, 0, 1, _registration())
        with self.assertRaisesRegex(ValueError, 'reviewed passage'):
            _passage(_clock() + '\u202e', 2)
