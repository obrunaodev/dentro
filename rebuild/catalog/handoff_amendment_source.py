"""Bind an amendment to the opening's separate current employer and organizer routes."""

from datetime import datetime, timedelta
import re

from rebuild.blind.handoff import _edition_identities, _matches_issuer, _StaticHandoffHTML
from rebuild.blind.handoff_charset import declared_charset, verify_meta
from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_transport import validate_hops
from rebuild.blind.handoff_trust import edge_allowed, scope_for
from rebuild.extraction.queue import StaleWork
from rebuild.institutions.source import digest


_FOLLOW_UP = re.compile(
    r'^(?:comunicado [-–—] alteracao no cronograma\b|'
    r'resultado preliminar dos pedidos de isencao da taxa de inscricao\b|'
    r'decisao (?:dos|de) recursos contra (?:o indeferimento do pedido|resultado dos pedidos) de isencao\b|'
    r'lista preliminar (?:das inscricoes deferidas\b|(?:dos )?pedidos de (?:condicao especial|reserva de vagas?)\b|'
    r'[-–—] pedidos de reserva de vagas?\b))'
)
_CHANGE = re.compile(r'\b(?:aditamento|anulacao|cancelamento|edital|homologacao|retifica\w+|suspensao)\b')
OBSERVATION_WINDOW = timedelta(days=1)


def _current_one(rows, reason):
    if len(rows)!=1:
        raise StaleWork(reason)
    return rows[0]


def _page(connection, scan, url, policy, content, redirects, *, number=None):
    row = _current_one(connection.execute('''SELECT p.page_number,p.body_digest,p.discovery_evidence,d.raw_body
        FROM public.dentro_iaia_listing_page p LEFT JOIN public.dentro_iaia_institution_document d
          ON p.body_digest=d.document_digest AND p.public_body_digest IS NULL
        WHERE p.scan_id=%s AND p.source_url=%s AND jsonb_typeof(p.discovery_evidence->'receipt')='object'
          AND (%s::int IS NULL OR p.page_number=%s) ORDER BY p.page_number LIMIT 2''',
        (scan,url,number,number)).fetchall(),'One exact successful handoff receipt is required')
    page,checksum,evidence,raw = row
    receipt,task = evidence['receipt'],evidence['task']
    try:
        validate_hops(receipt,url,policy,redirects=redirects)
    except ValueError as error:
        raise StaleWork('The exact current handoff hops differ from their authority') from error
    if (task['url'] != url or receipt['sha256'] != checksum or receipt['content_type'] != content
            or content=='text/html' and raw is None or raw is not None and digest(bytes(raw))!=checksum):
        raise StaleWork('Handoff task differs from its exact source receipt')
    return {'page':page,'task':task,'receipt':receipt,'edges':evidence['edges'],'body':raw}


def _edge(parent, target):
    return _current_one([edge for edge in parent['edges'] if edge['url']==target['task']['url']
                  and edge['kind']==target['task']['kind'] and edge['date']==target['task']['date']
                  and edge['parent_url']==target['task']['parent']==parent['receipt']['url']
                  and edge['parent_sha256']==parent['receipt']['sha256']], 'One exact dated or selected-event edge is required')


def _require_no_competing_listing(edges, publication):
    # The known follow-up listings can affect lifecycle, which stays pending.
    # A differently captioned later publication can supersede the actual vacancy row.
    for edge in edges:
        if edge['kind']!='document' or edge['date']<publication['date'] or edge==publication:
            continue
        caption = normalized(edge['caption'])
        if not _FOLLOW_UP.match(caption) or _CHANGE.search(caption):
            raise StaleWork('A later official publication requires its own vacancy-scope review')


def _pdf(connection, source, publication, policy, root_kind):
    url,scan = source['source_url'],source['scan_id']
    page = _page(connection,scan,url,policy,'application/pdf','direct',number=source['receipt_page'])
    task,receipt = page['task'],page['receipt']
    kind = 'institution' if root_kind=='institution' else 'attachment'
    if (task['kind']!='document' or task['depth']!=2 or task['event'] is not True
            or task['issuer_bound'] is not (root_kind=='institution') or task['event_urls']!=[task['parent']]
            or edge_allowed(policy,task['parent'],url)['kind']!=kind
            or (task['document_id'],receipt['sha256'],receipt['retrieved_at'])!=
               (publication,source['document_digest'],source['acquired_at'])):
        raise StaleWork('Amendment requires a direct current PDF from the selected event')
    event = _page(connection,scan,task['parent'],policy,'text/html','direct')
    dated = _edge(event,page)
    return page,event,dated


def _organizer_identity(event, heading, mandate):
    if mandate['mandate']!='concurso_execution_through_final_homologation':
        raise ValueError('An exact printed organizer mandate is required')
    response = event['receipt'].get('http_content_type')
    charset = declared_charset(response) if response is not None else None
    parser = _StaticHandoffHTML(bytes(event['body']).decode(charset or 'utf-8'))
    if charset is not None:
        verify_meta(parser.nodes,charset)
    titles = [normalized(' '.join(node['text'])) for node in parser.nodes if node['tag']=='title']
    headers = [normalized(' '.join(node['text'])) for node in parser.nodes if node['tag'] in ('h1','h2','h3','h4')]
    name = normalized(mandate['banca_as_printed'])
    if (len(titles)!=1 or titles[0] not in (name,name+' concursos') or headers.count(normalized(heading))!=1):
        raise ValueError('The current organizer event lacks the delegated name and the exact contest heading')
    return titles[0]


def _path(connection, window, policy, notice, root, root_kind, opening, mandate, *, successor):
    pdf,event,edge = _pdf(connection,window.provenance['current_receipt'],
                          window.provenance['publication_id'],policy,root_kind)
    scan = window.provenance['current_receipt']['scan_id']
    start = _page(connection,scan,root,policy,'text/html','navigation')
    task,first = event['task'],start['task']
    chosen = _edge(start,event)
    expected = f"{int(opening['opening']['number'].split('/')[0])}/{opening['opening']['act_date'][:4]}"
    heading = chosen.get('card_heading', '')
    if (first['depth']!=0 or first['event'] or first['parent']!=notice['url']
            or task['depth']!=1 or task['event'] is not True or task['event_urls']!=[task['url']]
            or task['issuer_bound'] is not (root_kind=='institution')
            or edge_allowed(policy,start['receipt']['url'],task['url'])['kind']!=root_kind
            or root_kind=='organizer' and (_edition_identities(heading)!={expected}
                                         or not _matches_issuer(heading,task['terms']))):
        raise ValueError('The selected event lacks its issuer or reviewed organizer referral path')
    organizer_name = _organizer_identity(event,heading,mandate) if root_kind=='organizer' else None
    _require_no_competing_listing(event['edges'],edge)
    result = {'root':root,'event_url':task['url'],'event_sha256':event['receipt']['sha256'],
              'event_checked_at':event['receipt']['retrieved_at'],'event_checkpoint':event['page'],
              'organizer_name':organizer_name,'card_heading':heading if organizer_name is not None else None,
              'source_url':pdf['task']['url'],'publication_date':edge['date'],'publication_caption':edge['caption'],
              'receipt_checkpoint':pdf['page'],'received_at':pdf['receipt']['retrieved_at']}
    if successor:
        if ([item for item in start['edges'] if item['kind']=='event']!=[chosen]
                or any(item['kind']=='pagination' for item in start['edges'])
                or any(item['kind'] in ('event','pagination') for item in event['edges'])):
            raise StaleWork('Renewal requires one complete publication list per reviewed event')
        result['root_receipt'] = {key:start['receipt'][key] for key in ('retrieved_at','sha256','url')}
    return result


def employer_annex(connection, employer, annex, source, opening):
    """Require a dated original annex from the same verified issuer event and scan."""
    if employer.context['scan_id']!=annex.context['scan_id']:
        raise ValueError('The original annex requires the same verified issuer event')
    scan = employer.context['scan_id']
    inputs, = connection.execute('SELECT inputs FROM public.dentro_iaia_listing_scan WHERE scan_id=%s',(scan,)).fetchone()
    return employer_attachment(connection,annex.provenance['current_receipt'],
                               annex.provenance['publication_id'],inputs['handoff']['policy'],source,opening)


def employer_attachment(connection, receipt, publication, policy, source, opening):
    """Verify a direct receipt's native opening date and its placement on the same issuer event."""
    _,event,edge = _pdf(connection,receipt,publication,policy,'institution')
    if (event['receipt']['url']!=source['event_url'] or edge['date']!=opening['publication']['publication_date']):
        raise ValueError('Original attachment date and issuer event must match the opening')
    return {'source_url':edge['url'],'publication_date':edge['date'],'publication_caption':edge['caption']}


def _require_latest(connection, context, sources):
    # A newer root check invalidates an older route proof until its event path is re-reviewed.
    for item in sources.values():
        newer = connection.execute('''SELECT 1 FROM public.dentro_iaia_listing_page p
            JOIN public.dentro_iaia_listing_scan s USING (scan_id)
            WHERE (s.source_key,s.listing_key,s.route_generation)=(%s,%s,%s)
              AND p.source_url IN (%s,%s) AND p.scan_id<>%s
              AND (p.discovery_evidence->'receipt'->>'retrieved_at')::timestamptz>%s::timestamptz LIMIT 1''',
            (context['source_key'],context['listing_key'],context['route_generation'],item['root'],item['event_url'],
             context['scan_id'],item['event_checked_at'])).fetchone()
        if newer is not None:
            raise StaleWork('A newer official source check requires a new reviewed replacement')


def paired_sources(connection, employer, organizer, original, opening, referral, checked_at, *, successor=False):
    """Resolve separate official C paths under the still-current native window locks."""
    left,right = [window.provenance['current_receipt'] for window in (employer,organizer)]
    if left['scan_id']!=right['scan_id'] or left['document_digest']==right['document_digest']:
        raise ValueError('Two distinct renditions in a single checked employer and organizer scan are required')
    scan = left['scan_id']
    inputs,terminal = connection.execute('''SELECT inputs,terminal FROM public.dentro_iaia_listing_scan
        WHERE scan_id=%s''',(scan,)).fetchone()
    old, = connection.execute('''SELECT inputs FROM public.dentro_iaia_listing_scan WHERE scan_id=%s''',
                              (original.provenance['current_receipt']['scan_id'],)).fetchone()
    if (not terminal or inputs['adapter']!='handoff-v1' or old['adapter']!='handoff-v1'
            or inputs['handoff']['notice']!=old['handoff']['notice']):
        raise StaleWork('A drained current scan tied to the original official notice is required')
    policy,notice = inputs['handoff']['policy'],inputs['handoff']['notice']
    roots = referral['original_edital_referral']['discovery_roots']
    issuer_root = _current_one([root for root in old['pages'] if scope_for(old['handoff']['policy'],root)['kind']=='institution'],
                        'One verified issuer root is required')
    organizer_root = _current_one([root for root in roots if root!=issuer_root], 'One reviewed organizer referral root is required')
    if issuer_root not in roots or set(inputs['pages'])!=set(roots):
        raise ValueError('The C roots differ from the two printed original edital referrals')
    sources = {kind:_path(connection,window,policy,notice,root,kind,opening,referral['execution'],successor=successor)
               for kind,window,root in (('institution',employer,issuer_root),('organizer',organizer,organizer_root))}
    dates = {item['publication_date'] for item in sources.values()}
    if len(dates)!=1 or dates.pop()<=opening['publication']['publication_date']:
        raise ValueError('Both event rows must identify the same later publication date')
    for item in sources.values():
        observed,received = (datetime.fromisoformat(item[key]) for key in ('event_checked_at','received_at'))
        renewed_root = datetime.fromisoformat(item['root_receipt']['retrieved_at']) if successor else observed
        if not checked_at-OBSERVATION_WINDOW<=renewed_root<=observed<=received<=checked_at:
            raise StaleWork('The daily event check or its PDF receipt is outside the current observation window')
    _require_latest(connection,employer.context,sources)
    return sources
