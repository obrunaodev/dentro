"""Retrieve bounded, current role and amendment evidence from the admitted document set."""

from collections import defaultdict
from dataclasses import dataclass
import re

if __package__:
    from .consultation_corrections import correction_page, opening_periods
    from .consultation_fields import Fragment, folded, pay_rows, role_spans, vacancy_spans
else:
    from consultation_corrections import correction_page, opening_periods
    from consultation_fields import Fragment, folded, pay_rows, role_spans, vacancy_spans
from rebuild.events.lifecycle_document_scope import is_amendment


@dataclass(frozen=True)
class Page:
    locator: tuple
    text: str
    amended_on: str = ''


@dataclass(frozen=True)
class Hit:
    page: Page
    fragment: Fragment

    def row(self):
        f = self.fragment
        return (*self.page.locator, f.offset + 1, f.quote)


# Keep network and Python memory bounded independently of PDF page size or a national concurso's size.
# An oversized eligible page or corpus holds the answer instead of dropping a possible correction.
_LIMIT = 120
_PAGES = """
 SELECT d.id,d.source_url,u.content_digest,u.unit,
    CASE WHEN octet_length(u.text_content)<=24000 THEN u.text_content END,
    a.title
 FROM docs d JOIN public.dentro_iaia_dossier_extraction_unit u USING(content_digest)
 LEFT JOIN acquired a ON (d.id,d.content_digest)=(a.id,a.content_digest)
 WHERE u.state='indexed' AND u.decision->'literal_verified'='true'::jsonb
   AND (u.content_digest=ANY(%s::char(64)[]) OR a.title ~* 'retifica|errata|republica'
        OR u.text_content ~* %s)
 ORDER BY d.content_digest,u.unit LIMIT %s
"""
_BASE = r'(?:^|\n)[ \t]*(?:fun[çc][ãâa]o|cargo|especialidade)[ \t]*:|c[óo]digo'
_MATCH = {'pay': _BASE + r'|R\$', 'place': _BASE, 'registration': 'inscri[çc]'}


def field_pages(connection, documents_sql, params, primary, query):
    """Read only indexed evidence selected by the existing contest and document fence."""
    if query.field in ('pay', 'place') and any(
            act.get('facts',{}).get('vacancy_table_operation') in ('annulment','consolidated')
            for act in primary.values()):
        # A replacement board can invalidate every earlier allocation without repeating any role label.
        return None
    amendments = {checksum: act.get('published_on') or act['identity']['signed_on']
                  for (_, checksum), act in primary.items() if is_amendment(act)}
    data = connection.execute(documents_sql+_PAGES, (*params,list(amendments),_MATCH[query.field],_LIMIT+1)).fetchall()
    if len(data) > _LIMIT or any(text is None for *_, text, title in data):
        return None
    pages = []
    for identity,url,checksum,number,text,title in data:
        date = amendments.get(checksum,'')
        if not date and title and re.search(r'retifica|errata|republica', title, re.I):
            # An undated event attachment has no proven order relative to the signed amendments.
            return None
        pages.append(Page((identity,url,checksum,number),text,date))
    return pages


def _one(candidates):
    if len(candidates) != 1:
        return None
    return candidates[0]


def _current_changes(pages, query):
    documents = defaultdict(list)
    for p in pages:
        if p.amended_on:
            documents[p.locator[2]].append(p)
    corrected, confirmed, uncertain = [], [], []
    for document in documents.values():
        found = []
        material = False
        for p in document:
            changes, confirms, possibly_changed = correction_page(p.text, query)
            found.extend(Hit(p, s) for s in changes)
            confirmed.extend(Hit(p, s) for s in confirms)
            material |= possibly_changed
        if material:
            uncertain.append(document[0].amended_on)
        corrected.extend(found)
    if corrected:
        latest = max(h.page.amended_on for h in corrected)
        corrected = [h for h in corrected if h.page.amended_on == latest]
    if uncertain and (not corrected or max(uncertain) >= corrected[0].page.amended_on):
        return None, []
    if len(corrected) > 1:
        return None, []
    return corrected, confirmed


def _header(pay):
    start = pay.fragment.offset
    lines = list(re.finditer(r'(?m)^.*(?:vencimento|remunera[çc][ãa]o).*$',pay.page.text[:start], re.I))
    if not lines:
        return []
    top = lines[-1].start()
    first_value = re.search(r'(?m)^.*R\$.*$', pay.page.text[top:])
    if not first_value or first_value.start() > 1100:
        return []
    return [Hit(pay.page, Fragment('pay_table', top, pay.page.text[top:top+first_value.start()].rstrip()))]


def field_hits(pages, query):
    """Select an operative clause and its identifiers, withholding conflicting or incomplete evidence."""
    if pages is None or query.field == 'mixed':
        return None
    corrected, confirmed = _current_changes(pages, query)
    if corrected is None:
        return None
    openings = [p for p in pages if not p.amended_on]
    vacancies = [Hit(p,s) for p in openings for s in vacancy_spans(p.text,query)]
    roles = [Hit(p,s) for p in openings for s in role_spans(p.text,query)] if query.field != 'registration' else []
    if (query.code and (len(vacancies) != 1 or not query.matches_vacancy(vacancies[0].fragment))
            or len(roles) > 1):
        return None
    if corrected:
        if query.field in ('pay','place') and not (roles or vacancies):
            return None
        fact = corrected[0]
        keep = [h for h in confirmed if h.page.amended_on >= fact.page.amended_on]
        for h in keep:
            place = re.split(r'\b(?:campus|municipio|cidade)\s+', folded(h.fragment.quote))[-1].strip('. ')
            if place and place not in folded(fact.fragment.quote):
                return None
        return [fact, *vacancies, *sorted(keep, key=lambda h:h.page.amended_on, reverse=True)[:1]]
    if roles:
        return [*roles, *vacancies]
    if query.field == 'pay':
        vacancy = _one(vacancies)
        pay = _one([Hit(p,s) for p in openings for s in pay_rows(p.text,query,vacancy.fragment if vacancy else None)])
        if pay and vacancy:
            return [pay, vacancy, *_header(pay)]
    elif query.field == 'place' and vacancies:
        return vacancies
    elif query.field == 'registration':
        period = _one([Hit(p,s) for p in openings for s in opening_periods(p.text)])
        if period:
            return [period]
    return []
