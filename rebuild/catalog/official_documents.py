"""Resolve public retained documents through current contest evidence on iaia."""

from rebuild.delivery.contract import digest
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.events.lifecycle_document_scope import is_opening, is_original_document

PAGE_SIZE = 30

# A complete event listing can prove absence. An interrupted listing or a failed GET
# only establishes that the recheck is unfinished; the last acquired file remains cited.
CURRENT_DOCUMENTS = """WITH authority AS (
    SELECT q.contest_id,q.generation,q.state,s.snapshot FROM public.dentro_iaia_dossier_queue q
    JOIN public.dentro_iaia_official_act_snapshot s ON (s.contest_id,s.revision)=(q.contest_id,q.act_revision)
    WHERE q.contest_id=%s AND NOT EXISTS (SELECT FROM public.dentro_iaia_official_act_snapshot n
      WHERE n.contest_id=s.contest_id AND n.revision>s.revision)
), latest AS (
    SELECT scan.* FROM authority a JOIN public.dentro_iaia_dossier_inventory_scan scan
      USING (contest_id,generation) WHERE a.state='event_resolved' ORDER BY observation DESC LIMIT 1
), scans AS (
    SELECT s.*,l.observation AS newest,max(s.observation) FILTER (WHERE s.state='complete') OVER () AS complete_from
    FROM latest l JOIN public.dentro_iaia_dossier_inventory_scan s
      USING (contest_id,generation,proof_digest,resolution_attempt)
), items AS (
    SELECT i.*,s.newest FROM scans s JOIN public.dentro_iaia_dossier_inventory_attachment i
      USING (contest_id,generation,observation) WHERE s.observation>=coalesce(s.complete_from,1)
), observations AS (
    SELECT source_url,observation,min(newest) AS newest,
       min(content_digest) AS content_digest,count(DISTINCT content_digest) AS versions,
       min(listing->>'title') FILTER (WHERE state='acquired') AS title,
       min(listing->>'format') FILTER (WHERE state='acquired') AS format,
       bool_or(state='gap' AND result->>'issue'='http_410') IS TRUE AS withdrawn
    FROM items WHERE source_url IS NOT NULL GROUP BY source_url,observation
), decisions AS (
    SELECT DISTINCT ON (source_url) * FROM observations WHERE versions>0 OR withdrawn
    ORDER BY source_url,observation DESC
), acquired AS (
    SELECT s.source_url,s.content_digest,s.title,s.format,
      CASE WHEN s.observation=s.newest THEN 'current' ELSE 'last_verified' END AS verification,
      encode(sha256(convert_to(s.source_url,'UTF8') || decode(s.content_digest,'hex')),'hex') AS id
    FROM decisions s WHERE s.versions=1 AND NOT s.withdrawn
)"""

_ATTACHMENTS = """SELECT a.id,a.content_digest,a.title,a.source_url,coalesce(d.format,a.format,'bin'),b.byte_count,
    true,a.verification FROM acquired a JOIN public.dentro_iaia_dossier_body b USING (content_digest)
    LEFT JOIN public.dentro_iaia_dossier_extraction_document d USING (content_digest)"""
_FIELDS = ('id','digest','title','source_url','format','size','via_event','verification')



def readable(act):
    """Recognize signed openings and amendments independently of the publisher or stage."""
    return is_original_document(act)


def event_opening(snapshot):
    """Select the unique event opening or its explicitly corrected Diário locator."""
    openings = [item for item in snapshot['acts'] if is_opening(item)]
    corrections = [item for item in openings if 'corrects_dou_locator' in item.get('facts', {})]
    selected = corrections if len(corrections) == 1 else openings
    return selected[0] if len(selected) == 1 else None


def _event_for_opening(connection, contest, act):
    if not is_opening(act):
        return False
    row = connection.execute(CURRENT_DOCUMENTS + ' SELECT snapshot FROM authority', (contest,)).fetchone()
    current = event_opening(row[0]) if row else None
    return current is not None and current['identity'] == act['identity']


# Legacy signed openings sometimes identify an evidence bundle instead of a file.
# A verified bridge must bind its proof, signed locator and contest before reading bytes.
_COMPONENTS = CURRENT_DOCUMENTS + """, mapped AS (
    SELECT m.* FROM public.dentro_iaia_original_component m
    JOIN public.dentro_iaia_original_acquisition parent
      ON (parent.contest_id,parent.source_url,parent.content_digest)=(m.contest_id,m.source_url,m.signed_digest)
    WHERE parent.state='composite' AND (m.contest_id,m.source_url,m.signed_digest,m.proof_id)=(%s,%s,%s,%s)
)
SELECT encode(sha256(convert_to(m.component_url,'UTF8') || decode(m.content_digest,'hex')),'hex'),
    m.content_digest, m.component_role, m.component_url, b.byte_count
FROM mapped m JOIN public.dentro_iaia_original_acquisition receipt
    ON (receipt.contest_id,receipt.source_url,receipt.content_digest)=(m.contest_id,m.component_url,m.content_digest)
JOIN public.dentro_iaia_dossier_body b ON b.content_digest=m.content_digest AND b.byte_count=receipt.byte_count
WHERE receipt.state='archived' AND m.component_role IN ('opening_pdf','gazette_article')
  AND NOT EXISTS (SELECT FROM decisions i WHERE i.source_url=m.component_url
      AND (i.withdrawn OR i.versions<>1 OR i.content_digest<>m.content_digest))
ORDER BY (m.component_role='opening_pdf') DESC"""


def _components(connection, contest, act):
    source = act['source']
    if not is_opening(act) or 'proof_id' not in source:
        return []
    rows = connection.execute(_COMPONENTS, (contest,contest,source['url'],source['document_digest'],
                                            source['proof_id'])).fetchall()
    return [{'id': identity, 'digest': checksum, 'proof_role': role, 'source_url': url,
             'title': ('Edital integral · ' if role == 'opening_pdf' else 'Publicação no Diário · ')
                      + act['identity']['identifier'], 'format': 'pdf' if role == 'opening_pdf' else 'html',
             'size': size, 'via_event': False, 'verification': 'current'} for identity,checksum,role,url,size in rows]


def publisher_attachments(connection, contest, act):
    """List archived PDFs bound to this precise current public notice and its signed proof."""
    source = act['source']
    if not is_opening(act) or not source.get('proof_id'):
        return []
    rows = connection.execute(CURRENT_DOCUMENTS + """
        SELECT encode(sha256(convert_to(m.component_url,'UTF8') || decode(m.content_digest,'hex')),'hex'),
            m.content_digest,m.title,m.component_url,'pdf',b.byte_count,false,'current'
        FROM public.dentro_iaia_publisher_attachment m
        JOIN public.dentro_iaia_original_acquisition p ON (p.contest_id,p.source_url,p.content_digest)=
            (m.contest_id,m.source_url,m.signed_digest) AND p.state='archived'
        JOIN public.dentro_iaia_original_acquisition a ON (a.contest_id,a.source_url,a.content_digest)=
            (m.contest_id,m.component_url,m.content_digest) AND a.state='archived'
        JOIN public.dentro_iaia_dossier_body b ON b.content_digest=m.content_digest AND b.byte_count=a.byte_count
        JOIN public.dentro_iaia_dossier_extraction_document d ON d.content_digest=b.content_digest AND d.format='pdf'
        WHERE (m.contest_id,m.source_url,m.signed_digest,m.proof_id)=(%s,%s,%s,%s)
          AND NOT EXISTS (SELECT FROM decisions i WHERE i.source_url=m.component_url
              AND (i.withdrawn OR i.versions<>1 OR i.content_digest<>m.content_digest))
          AND NOT EXISTS (SELECT FROM decisions i WHERE i.source_url=m.source_url
              AND (i.withdrawn OR i.versions<>1 OR i.content_digest<>m.signed_digest))
        ORDER BY m.component_url,m.content_digest LIMIT 100""",
        (contest,contest,source['url'],source['document_digest'],source['proof_id'])).fetchall()
    return [dict(zip(_FIELDS,r)) for r in rows]


def attachment_page(connection, contest, act, page):
    """List proved companion files and current event attachments with a pagination sentinel."""
    if type(page) is not int or not 1 <= page <= 10000:
        raise ValueError('Invalid attachment page')
    components = _components(connection, contest, act)
    companions = components[1:] + publisher_attachments(connection,contest,act)
    start = (page-1)*PAGE_SIZE
    retained = companions[start:start+PAGE_SIZE+1]
    if not _event_for_opening(connection, contest, act):
        return retained
    source = act['source']
    if len(retained) > PAGE_SIZE:
        return retained
    rows = connection.execute(CURRENT_DOCUMENTS + _ATTACHMENTS + """
        WHERE (a.source_url,a.content_digest)<>(%s,%s) AND NOT (a.id=ANY(%s::text[]))
        ORDER BY a.source_url,a.content_digest LIMIT %s OFFSET %s""",
        (contest,source['url'],source['document_digest'],[doc['id'] for doc in components+companions],
         PAGE_SIZE+1-len(retained),max(0,start-len(companions)))).fetchall()
    return retained + [dict(zip(_FIELDS,row)) for row in rows]


def _direct_document(connection, contest, act, attachment):
    source = act['source']
    if attachment:
        if not _event_for_opening(connection, contest, act):
            return None
        row = connection.execute(CURRENT_DOCUMENTS + _ATTACHMENTS + ' WHERE a.id=%s', (contest,attachment)).fetchone()
    else:
        row = connection.execute(CURRENT_DOCUMENTS + """
            SELECT '',b.content_digest,%s::text,%s::text,coalesce(d.format,a.format,'bin'),b.byte_count,
                a.id IS NOT NULL,coalesce(a.verification,'current')
            FROM public.dentro_iaia_dossier_body b
            LEFT JOIN public.dentro_iaia_dossier_extraction_document d USING (content_digest)
            LEFT JOIN acquired a ON a.source_url=%s AND a.content_digest=b.content_digest
            WHERE b.content_digest=%s AND (a.id IS NOT NULL OR EXISTS (
                SELECT FROM public.dentro_iaia_original_acquisition proof WHERE proof.contest_id=%s
                AND proof.source_url=%s AND proof.content_digest=b.content_digest AND proof.state='archived')
                OR EXISTS (SELECT FROM public.dentro_iaia_dossier_inventory_origin o
                WHERE o.contest_id=%s AND o.source_url=%s AND o.content_digest=b.content_digest))
              AND NOT EXISTS (SELECT FROM decisions i WHERE i.source_url=%s
                AND (i.withdrawn OR i.versions<>1 OR i.content_digest<>b.content_digest))""",
            (contest,act['identity']['identifier'],source['url'],source['url'],source['document_digest'],
             contest,source['url'],contest,source['url'],source['url'])).fetchone()
    return dict(zip(_FIELDS,row)) if row else None


def select_document(connection, contest, act, attachment='', *, version=''):
    """Resolve direct archival bytes or a proven component of the current signed opening."""
    if not readable(act):
        return None
    direct = _direct_document(connection, contest, act, attachment)
    if direct and (not version or version == direct['digest']):
        return direct
    components = _components(connection,contest,act)
    if attachment:
        components.extend(publisher_attachments(connection,contest,act))
    return next((doc for doc in components
                 if (not attachment or attachment == doc['id']) and (not version or version == doc['digest'])), None)


def current_act(connection, query):
    """Require identical act identity, source bytes and optional signed locator at both peers."""
    row = connection.execute("""SELECT snapshot FROM public.dentro_iaia_official_act_snapshot
        WHERE contest_id=%s ORDER BY revision DESC LIMIT 1""", (query['contest'],)).fetchone()
    if row and ('revision' not in query or query['revision'] == row[0]['revision']):
        for act in row[0]['acts']:
            if (readable(act) and act_key(act['identity']) == query['act']
                    and act['source']['document_digest'] == query['digest']
                    and ('locator' not in query or digest(act['source']) == query['locator'])):
                return act
    return None


def page_text(connection, checksum, page):
    """Read only literal-verified indexed text or the exact pending/blank state."""
    row = connection.execute("""SELECT d.unit_count,u.state,
        CASE WHEN u.state='indexed' AND u.decision->'literal_verified'='true'::jsonb THEN u.text_content END
        FROM public.dentro_iaia_dossier_extraction_document d LEFT JOIN public.dentro_iaia_dossier_extraction_unit u
          ON (u.content_digest,u.unit)=(d.content_digest,%s) WHERE d.content_digest=%s""", (page,checksum)).fetchone()
    if row is None:
        return 'pending', 0, b''
    total, state, text = row
    if text is not None:
        return 'indexed', total, text.encode('utf-8')
    return ('blank' if state == 'blank' else 'pending'), total or 0, b''
