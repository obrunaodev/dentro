"""Avoid expanding explicitly old public editions outside subscribed history jobs."""
import re
from datetime import date, datetime
from urllib.parse import unquote, urlparse
from zoneinfo import ZoneInfo

from .banks import normalized

BRAZIL = ZoneInfo('America/Sao_Paulo')
CATALOG_YEARS = 5
LATER_ACT = re.compile(r'\b(?:retific\w*|alterac\w*|prorrog\w*|convoc\w*|homolog\w*|'
                       r'resultad\w*|nomeac\w*|portaria|autoriz\w*)\b')
TARGET = re.compile(r'\b(?:concursos?|edital|provas?|gabaritos?|caderno)\b')
YEAR = re.compile(r'\b(?:19|20)\d{2}\b')


def outside_catalog_window(source, url, label='', kind=None, now=None):
    """Skip only explicit editions before the cutoff year; retain uncertain and boundary-year targets."""
    if not isinstance(source, str) or not isinstance(url, str) or not isinstance(label, str):
        raise ValueError('Invalid catalog collection target')
    if now is None:
        today = datetime.now(BRAZIL).date()
    elif isinstance(now, datetime):
        today = (now.replace(tzinfo=BRAZIL) if now.tzinfo is None else now.astimezone(BRAZIL)).date()
    elif isinstance(now, date):
        today = now
    else:
        raise ValueError('Invalid catalog collection clock')
    parsed = urlparse(url)
    # Recent official acts can cite old editais; always preserve their original publication evidence.
    from .registry import target
    configured = target(source)
    if source == 'history' or configured is not None and configured['role'] in ('gazette','history') or kind == 'amendment':
        return False
    caption = normalized(label)
    path = normalized(unquote(parsed.path)).replace('_', ' ')
    # A child named "editais" still belongs to its explicitly dated concurso ancestor.
    ancestor_years = {year for segment in path.split('/')[:-1]
                      if TARGET.search(segment.replace('-', ' '))
                      for year in re.findall(r'(?<!\d)(?:19|20)\d{2}(?!\d)', segment)}
    if ancestor_years and all(int(year) < today.year - CATALOG_YEARS for year in ancestor_years):
        return True
    if LATER_ACT.search(caption) or LATER_ACT.search(path.rsplit('/', 1)[-1]):
        return False
    years = set(YEAR.findall(caption)) if TARGET.search(caption) else set()
    filename = path.rsplit('/', 1)[-1]
    if re.search(r'concursos?|edital|provas?|gabaritos?|caderno', filename):
        # Publisher filenames often join the notice name and year without separators.
        years.update(re.findall(r'(?<!\d)(?:19|20)\d{2}(?!\d)', filename))
    for match in re.finditer(r'\bconcursos?(?:[- /]+publicos?)?[- /]+(?:de[- /]+)?((?:19|20)\d{2})\b', path):
        years.add(match[1])
    return bool(years) and all(int(year) < today.year - CATALOG_YEARS for year in years)


def excluded_observation(observation):
    """Keep an out-of-window listing identity while retiring only its automatic expansion queue."""
    if not isinstance(observation, dict):
        raise ValueError('Invalid excluded observation')
    return {**observation, 'scope_excluded': 'before_catalog_window', 'documents': [],
            'document_errors': [], 'document_deferred': [], 'bank_discoveries': [],
            'document_inventory': [], 'discovery_pages_deferred': [], 'discovery_cursor': None,
            'linked_document_batch': {'offset': 0, 'processed': 0, 'total_candidates': 0, 'next_offset': 0}}


def on_demand_document(source, url, label=''):
    """Reserve question papers and answer keys for explicitly requested historical analysis."""
    if not isinstance(source, str) or not isinstance(url, str) or not isinstance(label, str):
        raise ValueError('Invalid analysis document')
    from .registry import target
    from .banks import document_kind
    if source == 'history' or (target(source) or {}).get('role') == 'history':
        return False
    return document_kind(url, label) in ('exam', 'answer_key')
