"""Search current contest-bound archival text and issue verifiable page citations."""

from collections import Counter
from hashlib import sha256
import re

from rebuild.events.act_snapshots_evidence import act_key
from rebuild.events.lifecycle_document_scope import is_amendment, is_opening
from rebuild.events.reviewed_notice_proof import notice_proof_id
if __package__:
    from .consultation_fields import specific_question
    from .consultation_field_search import field_hits, field_pages
    from .official_documents import CURRENT_DOCUMENTS, event_opening, publisher_attachments, readable, select_document
    from rebuild.delivery.contract import digest
else:
    from consultation_fields import specific_question
    from consultation_field_search import field_hits, field_pages
    from official_documents import CURRENT_DOCUMENTS, event_opening, publisher_attachments, readable, select_document
    from rebuild.delivery.contract import digest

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


def _reviewed_amendment(act, opening, doc):
    # The verified handoff issued this proof after matching the opening and the
    # notice to the same official event listing. A signed URL alone lacks that scope.
    if (opening is None or doc['format'] != 'pdf' or act['identity']['kind'] != 'publicacao'
            or not is_amendment(act) or act.get('references') != [opening['identity']]):
        return False
    day, identity, source = act.get('published_on'), act['identity'], act['source']
    return (identity['issuer_id'] == opening['identity']['issuer_id']
            and day == identity['signed_on']
            and source.get('proof_id') == notice_proof_id(opening['identity'], doc['source_url'], day, doc['digest']))


def _verified_primary(connection, contest, act, openings, opening):
    doc = select_document(connection, contest, act)
    if not doc or doc.get('proof_role') not in (None, 'opening_pdf'):
        return None
    if doc.get('proof_role') == 'opening_pdf':
        return doc if doc['format'] == 'pdf' else None
    if is_opening(act) and doc['format'] == 'gazette_json' and act['source'].get('proof_id'):
        return doc
    if _reviewed_amendment(act, opening, doc):
        return doc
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
    if act and (not doc or doc['digest'] != checksum) and (url, checksum) in primary:
        attachment = sha256(url.encode() + bytes.fromhex(checksum)).hexdigest()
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
    opening, primary = event_opening(snapshot), {}
    for act in snapshot['acts']:
        if readable(act) and (doc := _verified_primary(connection, contest, act, openings, opening)):
            # A composite opening proof binds several files; cite the proven component's real bytes.
            if act['source']['document_digest'] in shared:
                shared.append(doc['digest'])
            primary[doc['source_url'], doc['digest']] = act
            if doc['format'] == 'gazette_json':
                for child in publisher_attachments(connection,contest,act):
                    primary[child['source_url'], child['digest']] = act
                    if act['source']['document_digest'] in shared:
                        shared.append(child['digest'])
    urls, checksums = zip(*primary) if primary else ((), ())
    return primary, opening, (contest, list(urls), list(checksums), opening is not None, shared)


def amendment_chain_complete(connection, snapshot, primary, params):
    """Require admitted, completely validated amendment bytes before stating a current fact."""
    amendments = {act_key(a['identity']) for a in snapshot['acts'] if is_amendment(a)}
    documents = {(url, checksum): act for (url, checksum), act in primary.items() if is_amendment(act)}
    if amendments != {act_key(act['identity']) for act in documents.values()}:
        return False
    if params[3] and not _event_corrections_bound(connection, snapshot['contest_id'], documents):
        return False
    if not documents:
        return True
    checksums = {checksum for _, checksum in documents}
    # A missing index row, a shared gazette excluded by docs, or an unverified
    # blank page can each conceal the operative replacement.
    rows = connection.execute(_DOCS + """
        SELECT d.content_digest FROM docs d JOIN public.dentro_iaia_dossier_extraction_document x
          USING(content_digest) JOIN public.dentro_iaia_dossier_extraction_unit u USING(content_digest)
        WHERE d.content_digest=ANY(%s::char(64)[]) AND x.state='ready' AND u.unit BETWEEN 1 AND x.unit_count
        GROUP BY d.content_digest,x.unit_count HAVING count(*)=x.unit_count AND count(*) FILTER (WHERE
          (u.state='indexed' AND u.decision->'literal_verified'='true'::jsonb)
          OR (u.state='blank' AND u.decision->'all_pixels_white'='true'::jsonb))=x.unit_count
        """, (*params, list(checksums))).fetchall()
    return {row[0] for row in rows} == checksums


def _event_corrections_bound(connection, contest, documents):
    # An official event can announce a correction before its PDF is acquired or
    # dated. Looking only in the text index would silently preserve the old deadline.
    urls, checksums = zip(*documents) if documents else ((), ())
    return connection.execute(CURRENT_DOCUMENTS + """, current_items AS (
        SELECT i.*,max(observation) OVER (PARTITION BY source_url) AS latest_url_observation FROM items i
    ) SELECT NOT EXISTS (SELECT FROM current_items i WHERE (source_url IS NULL OR observation=latest_url_observation)
        AND i.listing->>'title' ~* 'retifica|errata|republica' AND NOT EXISTS (
            SELECT FROM unnest(%s::text[],%s::char(64)[]) AS signed(url,checksum)
            WHERE (signed.url,signed.checksum)=(i.source_url,i.content_digest)))""",
        (contest, list(urls), list(checksums))).fetchone()[0]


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
    focused = specific_question(request['question'])
    if focused:
        if focused.field == 'mixed' or not amendment_chain_complete(connection, row[0], primary, params):
            return {'mode': 'incomplete', 'citations': []}
        hits = field_hits(field_pages(connection, _DOCS, params, primary, focused), focused)
        if hits is None:
            return {'mode': 'incomplete', 'citations': []}
        citations = []
        for hit in hits:
            citation = _citation(connection, request['contest'], primary, opening, hit.row())
            if citation is None:
                return {'mode': 'incomplete', 'citations': []}
            citations.append(citation | {'basis': hit.fragment.basis, 'field': focused.field})
        return {'mode': 'excerpts' if citations else 'no_match', 'citations': citations}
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
