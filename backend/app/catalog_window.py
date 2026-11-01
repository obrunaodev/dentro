"""Restrict public discovery to the rolling window of original contest publications."""
import calendar
import re
import unicodedata
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .evidence_text import opening_document
from .notice_details import canonical_notice_id, notice_identifier
from .official_context import official_documents
from .lifecycle import original_registration_opening
from collectors.catalog_scope import CATALOG_YEARS

BRAZIL = ZoneInfo('America/Sao_Paulo')
MONTHS = ('janeiro', 'fevereiro', 'marco', 'abril', 'maio', 'junho', 'julho',
          'agosto', 'setembro', 'outubro', 'novembro', 'dezembro')
LITERAL_DATE = (r'(?:\d{1,2}[/.-]\d{1,2}[/.-](?:19|20)\d{2}|'
                r'\d{1,2}[ºo°]?\s+de\s+(?:' + '|'.join(MONTHS) + r')\s+de\s+(?:19|20)\d{2})')
OPENING_HEADER = re.compile(
    r'\bedital\s+(?:[a-z]+(?:[-/][a-z]+)?\s+){0,7}(?:n[.oº° ]*)?\d+'
    r'(?:\s*/\s*(?:19|20)\d{2})?\s*[,–-]?\s*(?:de\s+)?(' + LITERAL_DATE + r')\b')
AUTHORIZATION_HEADER = re.compile(
    r'\bportaria(?:\s*/\s*|\s+)(?:[a-z]+\s+){0,4}(?:n[.oº° ]*)?[\d.]+'
    r'(?:\s*/\s*(?:19|20)\d{2})?\s*[,–-]?\s*de\s+(' + LITERAL_DATE + r')\b')


def _normalized(text):
    folded = ''.join(char for char in unicodedata.normalize('NFKD', text.casefold())
                     if not unicodedata.combining(char))
    return ' '.join(folded.split())


def _today(now):
    if now is None:
        return datetime.now(BRAZIL).date()
    if isinstance(now, datetime):
        return (now.replace(tzinfo=BRAZIL) if now.tzinfo is None else now.astimezone(BRAZIL)).date()
    if isinstance(now, date):
        return now
    raise ValueError('Invalid catalog clock')


def catalog_window(now=None):
    """Describe the inclusive rolling discovery window using the date in Brasília."""
    today = _today(now)
    if today.year <= CATALOG_YEARS:
        raise ValueError('Catalog clock predates the supported window')
    year = today.year - CATALOG_YEARS
    first = date(year, today.month, min(today.day, calendar.monthrange(year, today.month)[1]))
    return {'years': CATALOG_YEARS, 'from_date': first.isoformat(), 'as_of': today.isoformat()}


def _literal_date(text):
    numeric = re.fullmatch(r'(\d{1,2})[/.-](\d{1,2})[/.-]((?:19|20)\d{2})', text)
    named = re.fullmatch(r'(\d{1,2})[ºo°]?\s+de\s+([a-z]+)\s+de\s+((?:19|20)\d{2})', text)
    if numeric:
        day, month, year = map(int, numeric.groups())
    elif named and named[2] in MONTHS:
        day, month, year = int(named[1]), MONTHS.index(named[2]) + 1, int(named[3])
    else:
        return None
    if not 1 <= month <= 12 or not 1 <= day <= calendar.monthrange(year, month)[1]:
        return None
    return date(year, month, day).isoformat()


def _citation(document, page):
    return {'source_url': document.get('act_url') or document['url'], 'page': page.get('page'),
            'passage': ' '.join(page['text'].split())[:2500]}


def _opening_date(document):
    header = _normalized(' '.join(page['text'] for page in document.get('pages', [])[:1]))[:500]
    if (document.get('kind') == 'amendment' or not opening_document(document, _normalized)
            or re.search(r'\b(?:retificacao|alteracao|prorrogacao|convocacao|homologacao|resultado)\b', header)):
        return None
    for page in document.get('pages', [])[:1]:
        header = _normalized(page['text'])[:2500]
        match = OPENING_HEADER.search(header)
        if match and _literal_date(match[1]):
            return _literal_date(match[1]), _citation(document, page)
        # A publisher's dated wrapper is useful only for an opening, never a later amendment.
        publication = re.search(r'\bpublicad[oa]\s+em\s*:\s*(' + LITERAL_DATE + r')\b', header)
        if publication and _literal_date(publication[1]):
            return _literal_date(publication[1]), _citation(document, page)
    return None


def _authorization_date(document):
    text = _normalized(' '.join(page['text'] for page in document.get('pages', [])[:2]))
    if not re.search(r'\b(?:autoriza|autorizada|autorizado)\b.{0,100}\brealizacao de concurso publico\b', text):
        return None
    # An amendment cites the authorization it changes; its own signature cannot restart discovery.
    if re.search(r'\b(?:altera|alteracao|prorroga|prorrogacao|retifica|retificacao)\b', text[:1200]):
        return None
    for page in document.get('pages', [])[:1]:
        match = AUTHORIZATION_HEADER.search(_normalized(page['text'])[:2500])
        if match and _literal_date(match[1]):
            return _literal_date(match[1]), _citation(document, page)
    return None


def _selected_document(item, observations):
    documents = official_documents(observations)
    return next((document for document in documents
                 if item['source_url'] in (document['url'], document.get('act_url'))
                 and document.get('relationship') != 'similar' and document.get('pages')), None)


def _authorization_observation_date(item, observations):
    for observation in observations:
        workbook_bound = (item['source_url'] == observation.get('workbook_url')
                          and observation.get('sheet') is not None and observation.get('row') is not None)
        location = item.get('source_location')
        location_matches = not isinstance(location, dict) or all(
            str(location[key]) == str(observation.get(key)) for key in ('sheet', 'row', 'workbook_url') if key in location)
        if (observation.get('relationship') == 'similar'
                or not location_matches
                or not workbook_bound and item['source_url'] not in (observation['url'], observation.get('authorization_act_url'))):
            continue
        match = AUTHORIZATION_HEADER.search(_normalized(observation['title']))
        if match and _literal_date(match[1]):
            # An approved authorization can predate source configuration; exact publication binding still proves its header date.
            row_citation = (isinstance(observation.get('workbook_url'), str)
                            and observation.get('sheet') is not None and observation.get('row') is not None)
            citation = {'source_url': observation['workbook_url'] if row_citation else observation['url'],
                        'page': observation.get('page'), 'passage': observation['title']}
            if row_citation:
                citation.update({key: observation[key] for key in ('sheet', 'row')})
            return _literal_date(match[1]), citation
    return None


def _age_reason(age, window):
    value, year = age['publication_date'], age['publication_year']
    upper_bound = age.get('publication_not_after')
    if upper_bound is not None and upper_bound < window['from_date']:
        return 'before_window'
    if year is not None and year > int(window['as_of'][:4]):
        return 'future_publication'
    if value is not None:
        if value > window['as_of']:
            return 'future_publication'
        if value < window['from_date'] or year is not None and year < int(window['from_date'][:4]):
            return 'before_window'
        return 'within_window'
    if year is None:
        return 'publication_date_unknown'
    if year < int(window['from_date'][:4]):
        return 'before_window'
    return 'boundary_date_unknown' if year == int(window['from_date'][:4]) else 'within_window'


def within_catalog_window(age, now=None):
    """Recheck persisted original-publication metadata without rereading official PDFs."""
    if not isinstance(age, dict):
        raise ValueError('Invalid catalog age metadata')
    value, year = age.get('publication_date'), age.get('publication_year')
    if value is not None and (not isinstance(value, str) or date.fromisoformat(value).isoformat() != value):
        raise ValueError('Invalid original publication date')
    if year is not None and (type(year) is not int or not 1 <= year <= 9999):
        raise ValueError('Invalid original publication year')
    upper_bound = age.get('publication_not_after')
    if upper_bound is not None and (not isinstance(upper_bound, str)
            or date.fromisoformat(upper_bound).isoformat() != upper_bound):
        raise ValueError('Invalid publication upper bound')
    return _age_reason({'publication_date': value, 'publication_year': year,
                        'publication_not_after': upper_bound}, catalog_window(now)) == 'within_window'


def contest_age(item, observations, now=None):
    """Date a contest from its original opening or authorization, never its latest fetched update."""
    if (not isinstance(item, dict) or not isinstance(item.get('source_url'), str)
            or not isinstance(observations, list) or any(not isinstance(row, dict) for row in observations)):
        raise ValueError('Invalid catalog age evidence')
    selected = _selected_document(item, observations)
    details = item.get('details') or {}
    identifier = canonical_notice_id(notice_identifier(selected)) if selected is not None else None
    identifier = identifier or canonical_notice_id(details.get('notice_id'))
    year = int(identifier.split('/')[1]) if identifier else None
    dated = None
    basis = 'official_notice_year' if year else 'unknown'
    if item.get('status') == 'authorized':
        dated = _authorization_date(selected) if selected is not None else None
        dated = dated or _authorization_observation_date(item, observations)
        if dated:
            basis = 'official_authorization_header'
    elif selected is not None:
        dated = _opening_date(selected)
        if dated:
            basis = 'official_opening_header'
    value, evidence = dated if dated is not None else (None, None)
    if year is not None and value is not None and int(value[:4]) != year:
        value, evidence, basis = None, None, 'official_notice_year'
    if year is None and value is not None:
        year = int(value[:4])
    age = {'publication_date': value, 'publication_year': year,
           'date_precision': 'day' if value else 'year' if year else 'unknown',
           'basis': basis, 'evidence': evidence}
    registration = original_registration_opening(selected) if selected is not None and item.get('status') != 'authorized' else None
    if registration is not None and value is None and (year is None or int(registration['value'][:4]) >= year):
        # An original notice precedes its registration start; this can prove exclusion,
        # but a recent registration date cannot prove when the notice was published.
        age.update(publication_not_after=registration['value'][:10], registration_opening_evidence=registration)
    age['reason'] = _age_reason(age, catalog_window(now))
    return {**age, 'within_window': age['reason'] == 'within_window'}
