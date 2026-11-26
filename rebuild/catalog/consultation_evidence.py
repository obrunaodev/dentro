"""Search current contest-bound archival text and issue verifiable page citations."""

from collections import Counter
import re

from rebuild.events.act_snapshots_evidence import act_key
from rebuild.events.lifecycle_document_scope import is_opening
if __package__:
    from .official_documents import CURRENT_DOCUMENTS, event_opening, readable, select_document
    from .wire import digest
else:
    from official_documents import CURRENT_DOCUMENTS, event_opening, readable, select_document
    from wire import digest

_DOCS = CURRENT_DOCUMENTS + """, docs AS (
    SELECT DISTINCT ON (content_digest) id,content_digest,source_url FROM (
        SELECT '' AS id, p.checksum::char(64) AS content_digest,p.url AS source_url
        FROM unnest(%s::text[],%s::text[]) AS p(url,checksum)
        UNION ALL SELECT id,content_digest,source_url FROM acquired WHERE %s
    ) admitted
    WHERE NOT (content_digest=ANY(%s::char(64)[]))
      AND NOT EXISTS (SELECT FROM public.dentro_iaia_dossier_queue edition WHERE edition.edition_digest=admitted.content_digest)
    ORDER BY content_digest,id,source_url
)"""
_LATEST = """SELECT snapshot FROM public.dentro_iaia_official_act_snapshot
    WHERE contest_id=%s ORDER BY revision DESC LIMIT 1"""

_PAY = re.compile(r'^(?:remunera[cç][aã]o|sal[aá]rios?|vencimentos?|subs[ií]dios?)$')
_PAY_AMOUNT = (r'(sal[áa]rios?|vencimentos?|remuneraç[ãõ](o|es)|subs[ií]dios?)'
               r'([[:space:]-]+(base|b[aá]sico|mensal|bruto|inicial|de)){0,3}[[:space:]:–-]*R\$[[:space:]]*[0-9]')
_FILLER = frozenset(('qual', 'quais', 'quanto', 'quanta', 'são', 'sao', 'seria', 'será', 'gostaria', 'saber'))

# Rank pages using the Portuguese index, then rank literal windows on six pages.
# Splitting each page once avoids rescanning long UTF-8 pages for every offset.
_SEARCH = _DOCS + """, words AS (
    SELECT websearch_to_tsquery('portuguese',%s) AS query,%s::text AS amount
), pages AS MATERIALIZED (
    SELECT d.id,d.source_url,u.content_digest,u.unit,u.text_content,w.query,w.amount
    FROM docs d JOIN public.dentro_iaia_dossier_extraction_unit u USING(content_digest)
    CROSS JOIN words w
    WHERE u.state='indexed' AND u.decision->'literal_verified'='true'::jsonb
      AND to_tsvector('portuguese',u.text_content) @@ w.query
    ORDER BY (w.amount IS NOT NULL AND u.text_content ~* w.amount) DESC,
             ts_rank(to_tsvector('portuguese',u.text_content),w.query) DESC,
             u.content_digest,u.unit LIMIT 6
), snippets AS (
    SELECT p.id,p.source_url,p.content_digest,p.unit,p.query,p.amount,((s.n-1)*220+1) AS start,
        s.chunk[1] || coalesce(lead(s.chunk[1]) OVER (PARTITION BY p.content_digest,p.unit ORDER BY s.n),'') AS quote
    FROM pages p CROSS JOIN LATERAL regexp_matches(p.text_content,'.{1,220}','gs') WITH ORDINALITY AS s(chunk,n)
), ranked AS (
    SELECT DISTINCT ON (content_digest,unit) *,(amount IS NOT NULL AND quote ~* amount) AS priced,
           ts_rank(to_tsvector('portuguese',quote),query) AS rank
    FROM snippets WHERE to_tsvector('portuguese',quote) @@ query
    ORDER BY content_digest,unit,priced DESC,rank DESC,start
)
SELECT id,source_url,content_digest,unit,start,quote FROM ranked
ORDER BY priced DESC,rank DESC,content_digest,unit LIMIT 3"""


def scope_digest(snapshot):
    """Bind the search to the browser-authorized revision and every readable act locator."""
    return digest(sorted((act_key(act['identity']), act['source']['url'], act['source']['document_digest'])
                         for act in snapshot['acts'] if readable(act)))


def _verified_primary(connection, contest, act, openings):
    doc = select_document(connection, contest, act)
    if not doc or doc.get('proof_role') not in (None, 'opening_pdf'):
        return None
    if doc.get('proof_role') == 'opening_pdf':
        return doc if doc['format'] == 'pdf' else None
    facts = act.get('facts', {})
    if act['identity']['kind'] == 'vacancy_table' and facts.get('vacancy_table_operation') in ('annulment', 'consolidated'):
        # The vacancy-table writer proves the printed issuer, edital, operative clause and signature.
        cited = act.get('references', [])
        if (doc['format'] == 'pdf' and len(cited) == 1 and cited[0] in openings
                and cited[0]['issuer_id'] == act['identity']['issuer_id']):
            return doc
        return None
    # These two signed provenance fields are issued only after a per-edital PDF
    # and the independent gazette listing or department event agree on its identity.
    # A whole gazette can also have a signed URL/digest, so that alone is insufficient.
    witnesses = (facts.get('dou_listing_url'), facts.get('department_index_url'))
    if doc['via_event'] or (doc['format'] == 'pdf' and any(url and url != doc['source_url'] for url in witnesses)):
        return doc
    return None


def _citation(connection, contest, primary, opening, row):
    attachment, url, checksum, page, start, quote = row
    act = primary.get((url, checksum))
    if act:
        attachment = ''
    else:
        act = opening
    if act is None:
        return None
    doc = select_document(connection, contest, act, attachment)
    if not doc or doc['digest'] != checksum:
        return None
    return {'act': act_key(act['identity']), 'attachment': attachment, 'digest': checksum,
            'title': (doc['title'] or act['identity']['identifier'])[:200],
            'page': page, 'offset': start - 1, 'quote': quote,
            'verification': doc.get('verification', 'current')}


def _scope(connection, contest, snapshot):
    # Two separately identified acts in one byte stream need explicit act-level ranges.
    counts = Counter(act['source']['document_digest'] for act in snapshot['acts'])
    shared = [checksum for checksum, count in counts.items() if count > 1]
    openings = [act['identity'] for act in snapshot['acts'] if is_opening(act)]
    primary = {}
    for act in snapshot['acts']:
        if readable(act) and (doc := _verified_primary(connection, contest, act, openings)):
            # A composite opening proof binds several files; cite the proven component's real bytes.
            if act['source']['document_digest'] in shared:
                shared.append(doc['digest'])
            primary[doc['source_url'], doc['digest']] = act
    opening = event_opening(snapshot)
    urls, checksums = zip(*primary) if primary else ((), ())
    return primary, opening, (contest, list(urls), list(checksums), opening is not None, shared)


def read_passage(connection, contest, checksum, page, start, length):
    """Apply the public consultation admission rules to an exact operator-specified passage."""
    row = connection.execute(_LATEST, (contest,)).fetchone()
    if row is None:
        return None
    _, _, params = _scope(connection, contest, row[0])
    return connection.execute(_DOCS + """SELECT substring(u.text_content FROM %s FOR %s) FROM docs
        JOIN public.dentro_iaia_dossier_extraction_unit u USING(content_digest)
        WHERE u.content_digest=%s AND u.unit=%s AND u.state='indexed'
          AND u.decision->'literal_verified'='true'::jsonb""", (*params, start, length, checksum, page)).fetchone()


def search(connection, request):
    """Select up to three literal passages from verified public documents of this concurso."""
    row = connection.execute(_LATEST, (request['contest'],)).fetchone()
    if not row or row[0]['revision'] != request['revision'] or scope_digest(row[0]) != request['scope']:
        return {'mode': 'changed', 'citations': []}
    primary, opening, params = _scope(connection, request['contest'], row[0])
    terms = {term for term in re.findall(r'[^\W_]+', request['question'].casefold())
             if (len(term) > 1 or term.isdigit()) and term not in _FILLER}
    pay = any(_PAY.fullmatch(term) for term in terms)
    if pay:
        terms.update(('salário', 'remuneração', 'vencimento', 'subsídio'))
    if (not primary and not opening) or not terms:
        return {'mode': 'no_match', 'citations': []}
    rows = connection.execute(_SEARCH, (*params, ' OR '.join(sorted(terms)), _PAY_AMOUNT if pay else None)).fetchall()
    citations = [_citation(connection, request['contest'], primary, opening, row) for row in rows]
    citations = [item for item in citations if item]
    return {'mode': 'excerpts' if citations else 'no_match', 'citations': citations}
