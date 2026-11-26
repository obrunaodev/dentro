"""Read a signed municipal order that suspends an entire identified concurso."""
import re
from datetime import date

from rebuild.blind.handoff_html import dates, normalized
from rebuild.catalog.edition_full_allocation import _UF_CODES
from rebuild.listings.reader_municipal_opening import _DATE, _municipal_issuer

_ORDER = re.compile(r'^(decreto|portaria)\s+(?:n[.º°o]*\s*)?(\d{1,4})\s*/\s*(20\d{2}),?\s+(?:de\s+)?('+_DATE+r')\.?$')
_ARTICLE = re.compile(r'\bart(?:igo)?\.?\s*(\d+)[º°o]?\s*[-–.:]?\s*')
_REFERENCE = re.compile(r'(?:concurso\s*publico|edital)\s*(?:n[.º°o]*\s*)?(\d{1,5})\s*/\s*(20\d{2})\b')


def _signed_locally(lines, scope, city, authority, signed, introduction):
    stem = r'(?:camara(?: municipal)?(?: de vereadores)?|municipio|prefeitura(?: municipal)?)'
    stamp = re.compile(r'(?:'+stem+r' (?:do municipio )?d[aeo] )?'+re.escape(city)
                       +r'\s*,\s*(?:([a-z]{2}),\s*)?(?:em\s+)?('+_DATE+r')\.?$')
    role = r'presidente da camara(?: municipal)?(?: de vereadores)?' if scope['power'] == 'legislative' else r'prefeit[oa](?: municipal)?'
    for line, person, office in zip(lines, lines[1:], lines[2:]):
        match = stamp.fullmatch(line)
        if (match and (not match[1] or _UF_CODES.get(match[1]) == scope['jurisdiction_uf'])
                and dates(match[2]) == {signed.isoformat()} and re.fullmatch(r'[a-z]+(?: [a-z]+){1,10}', person)
                and re.fullmatch(role, office)
                and re.search(r'\b'+re.escape(person)+r',\s*'+authority.pattern, introduction)):
            return True
    return False


def confirmed_suspension(scope, issuer, text, day, source, publisher_title):
    """Require the issued order, one parent, all stages and a dated local signature."""
    from rebuild.listings.reader_ciga_notices import MunicipalNotice, _party

    if not isinstance(day, date) or not isinstance(text, str) or len(text) > 100_000:
        return None
    lines = [normalized(v) for v in text.splitlines() if v.strip()]
    if not lines or not (order := _ORDER.fullmatch(lines[0])):
        return None
    title = re.match(r'^(decreto|portaria)\s+(?:n[.º°o]*\s*)?(\d+)\b(?:/(20\d{2}))?', normalized(publisher_title))
    if not title or title[1] != order[1] or int(title[2]) != int(order[2]) or title[3] not in (None, order[3]):
        return None
    party = _party(scope, issuer)
    city, authority = _municipal_issuer(issuer, party['power'])
    sections = re.split(r'\b(?:decreta|resolve)\s*:', ' '.join(lines), maxsplit=1)
    if len(sections) != 2 or not authority.search(sections[0]):
        return None
    articles = _ARTICLE.split(sections[1])
    if len(articles) < 5 or articles[0].strip() or articles[1] != '1':
        return None
    # Publisher text occasionally joins words at an inline style boundary.
    # Collapse spacing only for these closed legal phrases, never for a name or identifier.
    operative = ''.join(articles[2].split())
    if not re.match(r'^(?:asuspensao(?:cautelar)?do|ficasuspenso(?:cautelarmente)?o|suspendero)concursopublico', operative):
        return None
    if re.search(r'\b(?:exceto|ressalvad[oa]s?|apenas|somente|exclusivamente)\b', sections[1]) or re.search(
            r'\b(?:para|quanto a[os]?) (?:[oa]s? )?(?:cargo|prova|especialidade)s?\b', articles[2]):
        return None
    if not any(re.match(r'^(?:a(?:referida)?suspensao)(?:abrange|alcanca)todasasetapas', ''.join(article.split()))
               for article in articles[4::2]):
        return None
    cited = {(int(n), year) for n, year in _REFERENCE.findall(articles[2])}
    if len(cited) != 1 or {(int(n), year) for n, year in _REFERENCE.findall(' '.join(lines))} != cited:
        return None
    signed_days = dates(order[4])
    if len(signed_days) != 1 or (signed := date.fromisoformat(signed_days.pop())) > day or str(signed.year) != order[3]:
        return None
    if not _signed_locally(lines, party, city, authority, signed, sections[0]):
        return None
    number, year = cited.pop()
    return MunicipalNotice(party, f'{number}/{year}', f'{order[1].capitalize()} {int(order[2])}/{order[3]}',
                           signed, day, source, 'publicacao', 'suspended')
