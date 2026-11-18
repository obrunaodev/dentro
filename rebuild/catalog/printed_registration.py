"""Read printed registration clocks from already-reviewed passages."""
from dataclasses import dataclass, field
from datetime import datetime
import re
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


_SECTION = r'(?:[0-9]{1,3}(?:\.[0-9]{1,3}){0,5}\. )?'
_HOST = r'(?:https?://)?(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}'
_ADDRESS = _HOST + r'(?:/[a-z0-9._~/%-]{0,240})?'
_NAME = r"[a-zà-ÿ][a-zà-ÿ .'’&()\-]{0,127}"
_PLACE_WORD = r"[a-zà-ÿ][a-zà-ÿ'’\-]*"
_PLACE = rf'(?P<place>{_PLACE_WORD}(?: {_PLACE_WORD}){{0,9}})'
_DATE = r'[0-9]{1,2} de [a-zà-ÿ]+ de [0-9]{4}'
_LOCAL_CLOCK = rf'[0-9]{{1,2}} \([a-zà-ÿ ]+\) horas? do dia {_DATE}'
_REGISTRATION = re.compile(
    rf'{_SECTION}Para se inscrever, o candidato deverá acessar o endereço eletrônico {_ADDRESS} '
    rf'das (?P<start>{_LOCAL_CLOCK}) às (?P<end>{_LOCAL_CLOCK}), por meio do link correspondente '
    rf'às inscrições do Concurso Público (?:da|do|de) {_NAME} [–—-] Edital n[º°o]\.? '
    r'[0-9]{1,8}/[0-9]{4}, e efetuar sua inscrição conforme os procedimentos estabelecidos a seguir:',
    re.IGNORECASE,
)
_CLOCK_SCOPE = re.compile(
    rf'{_SECTION}Toda menção a horário neste edital terá como referência o horário oficial da cidade de '
    rf'{_PLACE} \([A-Z]{{2}}\)\.',
    re.IGNORECASE,
)
_PARTS = re.compile(
    r'(?P<hour>[0-9]{1,2}) \((?P<words>[a-zà-ÿ ]+)\) horas? do dia '
    r'(?P<day>[0-9]{1,2}) de (?P<month>[a-zà-ÿ]+) de (?P<year>[0-9]{4})',
    re.IGNORECASE,
)
_MONTHS = {name: index for index, name in enumerate(
    'janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro'.split(), 1)}
_HOURS = dict(zip(
    ('zero', 'uma', 'duas', 'três', 'quatro', 'cinco', 'seis', 'sete', 'oito', 'nove', 'dez',
     'onze', 'doze', 'treze', 'catorze', 'quinze', 'dezesseis', 'dezessete', 'dezoito', 'dezenove',
     'vinte', 'vinte e uma', 'vinte e duas', 'vinte e três'),
    range(24), strict=True,
))
_HOURS.update({'um': 1, 'dois': 2, 'quatorze': 14, 'vinte e um': 21, 'vinte e dois': 22})


def _bounded_text(text):
    return (type(text) is str and 0 < len(text) <= 2048
            and all(char.isprintable() or char in '\n\r\t' for char in text))


@dataclass(frozen=True)
class ReviewedPassage:
    """Carry exact reviewed text and its original half-open native word range."""

    document_sha256: str
    review_scope_sha256: str
    page: int
    word_start: int
    word_end: int
    text: str

    def __post_init__(self):
        if (any(type(value) is not str or not re.fullmatch(r'[a-f0-9]{64}', value)
                for value in (self.document_sha256, self.review_scope_sha256))
                or type(self.page) is not int or not 1 <= self.page <= 2000
                or type(self.word_start) is not int or type(self.word_end) is not int
                or not 0 <= self.word_start < self.word_end <= 100000
                or not _bounded_text(self.text) or len(self.text.split()) != self.word_end - self.word_start):
            raise ValueError('Exact bounded reviewed passage and word range required')


@dataclass(frozen=True)
class ApprovedClockZone:
    """Associate one exact reviewed clock clause with a caller-approved IANA zone."""

    wording: str
    zone: str

    def __post_init__(self):
        if (not _bounded_text(self.wording) or type(self.zone) is not str or len(self.zone) > 96
                or not re.fullmatch(r'[A-Za-z_+-]+(?:/[A-Za-z0-9_+\-]+)+', self.zone)):
            raise ValueError('Exact clock wording and a registered local IANA zone are required')
        try:
            ZoneInfo(self.zone)
        except ZoneInfoNotFoundError as error:
            raise ValueError('The approved local IANA zone is unregistered') from error


@dataclass(frozen=True)
class PrintedRegistrationWindow:
    """Keep local clock literals and citations without deciding the cutoff."""

    start_local: datetime
    end_local_as_printed: datetime
    zone: str
    registration_citation: ReviewedPassage
    clock_citation: ReviewedPassage
    cutoff_semantics: Literal['cutoff_semantics_unresolved'] = field(default='cutoff_semantics_unresolved', init=False)


def _endpoint(clause: str) -> datetime:
    hours, words, day, month, year = _PARTS.fullmatch(clause).groups()
    hour = int(hours)
    if _HOURS.get(words.casefold()) != hour:
        raise ValueError('Printed numeric and written hours disagree')
    if month.casefold() not in _MONTHS:
        raise ValueError('Unknown printed calendar month')
    try:
        return datetime(int(year), _MONTHS[month.casefold()], int(day), hour)
    except ValueError as error:
        raise ValueError('Invalid printed calendar date') from error


def parse_printed_registration(
    registration: ReviewedPassage, clock: ReviewedPassage, approved_zone: ApprovedClockZone,
) -> PrintedRegistrationWindow:
    """Parse exact reviewed text while preserving its citations and unresolved cutoff."""
    if (type(registration) is not ReviewedPassage or type(clock) is not ReviewedPassage
            or type(approved_zone) is not ApprovedClockZone):
        raise ValueError('Two reviewed passages and one exact approved clock mapping are required')
    if (registration.document_sha256 != clock.document_sha256
            or registration.review_scope_sha256 != clock.review_scope_sha256
            or registration.page == clock.page
            and max(registration.word_start, clock.word_start) < min(registration.word_end, clock.word_end)):
        raise ValueError('Clock and registration must be distinct passages in the same reviewed document scope')
    clock_match = _CLOCK_SCOPE.fullmatch(' '.join(clock.text.split()))
    if (clock.text != approved_zone.wording or clock_match is None
            or set(clock_match['place'].casefold().split()) & {'e', 'ou', 'cidade', 'horário'}):
        raise ValueError('An exact approved edital-wide clock clause is required')
    match = _REGISTRATION.fullmatch(' '.join(registration.text.split()))
    if match is None:
        raise ValueError('One complete online registration clause is required')
    start, end = (_endpoint(match[key]) for key in ('start', 'end'))
    if start >= end:
        raise ValueError('Printed registration endpoints must be increasing')
    return PrintedRegistrationWindow(start, end, approved_zone.zone, registration, clock)
