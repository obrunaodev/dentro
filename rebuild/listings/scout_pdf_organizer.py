"""Derive an organizer event from a signed municipal edital and verify its offered PDFs."""

from datetime import date
import re
from urllib.parse import urlsplit

from rebuild.core.text import normalized
from rebuild.core.urls import canonical_url
from rebuild.catalog.edition_full_allocation import _UF_CODES
from rebuild.listings import scout_consolidated_edital as versions
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_handoff import _body
from rebuild.listings.range_http import retain
from rebuild.listings.reader_municipal_opening import _municipal_issuer, qualify
from rebuild.core.html import node_text, parse_referral_html, resolved_links


_APPOINTS = re.compile(
    r'(?:^|(?<=\n))[ \t]*(?:\d+(?:\.\d+)+[ \t]+)?'
    r'O Concurso P[úu]blico(?: a que se refere o presente Edital)? ser[áa] executado pel[ao] '
    r"(?P<name>[\w'’ -]{3,155}?)(?:\s+[–—-]\s+Campus de [\w'’ -]+)?,\s*CNPJ\s*:?\s*"
    r'(?P<cnpj>\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2})\b', re.I)
_ROOT = re.compile(r'\bendereco eletronico\s*:?[ ]*((?:https?://|www\.)[a-z0-9.-]+\.br)/?(?=[,;.\s]|$)')
_NUMBER = re.compile(r'^edital de abertura\s+n[.º°o\s]*(\d{1,5}(?:\.\d{1,5})*)\s*/\s*(20\d{2})\b')
_ADDRESS = re.compile(r',\s*(?:com sede(?: administrativa)? (?:na|no|em) .{1,400},\s*)?')
_FOREIGN_CLAUSE = re.compile(r'\b(?:cnpj|site|eletronico|edital|entidade|portal|contrat\w*|prefeitura|camara|'
                             r'nao|porem|exceto|sera|revog\w*|anul\w*|parceria)\b|[;!?]')


_CLAUSE_START = re.compile(r'(?m)^[ \t]*(?:(\d+(?:\.\d+)+)[ \t]+)?O Concurso P[úu]blico\b', re.I)
_ANNEX = re.compile(r'(?im)^[ \t]*ANEXO\s+(?:[IVXLCDM]+|\d+)\b[ \t]*(?:[-–—:]|$)')


def _appointments(page):
    starts = list(_CLAUSE_START.finditer(page))
    for index, start in enumerate(starts):
        prefix = page[:start.start()].rstrip()
        if not start[1] and prefix and not prefix.endswith('.'):
            continue
        end = starts[index + 1].start() if index + 1 < len(starts) else len(page)
        clause = versions.page_text(page[start.start():end])
        if match := _APPOINTS.match(clause):
            yield match, clause
        elif re.search(r'\bexecutad[ao]\b', re.split(r'[.;]', clause[start.end()-start.start():], maxsplit=1)[0][:160], re.I):
            raise ValueError('Opening contains another or qualified executor declaration')


def executor(pages):
    """Read the sole operative appointment before annexes and cite its physical PDF page."""
    if not isinstance(pages, (list, tuple)) or not 1 <= len(pages) <= 4096:
        raise ValueError('Bounded opening pages required')
    appointments = []
    for page_number, page in enumerate(pages, 1):
        annex = _ANNEX.search(page)
        body = page[:annex.start()] if annex else page
        appointments.extend((page_number, match, clause) for match, clause in _appointments(body))
        if annex:
            break
    if len(appointments) != 1:
        raise ValueError('Opening lacks a unique operative executor and CNPJ')
    page_number, match, clause = appointments[0]
    suffix = re.split(r'\s+\d+\.\d+\s+', normalized(clause[match.end():]), maxsplit=1)[0][:550]
    roots = list(_ROOT.finditer(suffix))
    if len(roots) != 1:
        raise ValueError('Named executor lacks its own unique institutional root')
    address = suffix[:roots[0].start()]
    closing = suffix[roots[0].end():].strip()
    if not re.fullmatch(r'(?:e correio eletronico [a-z0-9._+-]+@[a-z0-9.-]+)?[.]?', closing):
        raise ValueError('Appointment contains a qualification after the website')
    name = match['name'].strip()
    if (not _ADDRESS.fullmatch(address) or _FOREIGN_CLAUSE.search(address)
            or re.search(r'\b(?:nao|exceto|porem|mas|e sim)\b', normalized(name))):
        raise ValueError('Website does not belong to the named executor appointment')
    url = roots[0][1]
    return dict(name=name, cnpj=match['cnpj'], page=page_number,
                root_url=canonical_url(url if '://' in url else 'https://' + url))


def _read(fetch, url, deadline, *, pdf=False):
    response = fetch(url,deadline)
    if (response.url!=url or response.status!=200 or not 0<len(response.raw)<=3*1024*1024
            or pdf!=response.raw.startswith(b'%PDF-')):
        raise ValueError('Organizer route did not return the advertised original')
    return response.raw


def _event(root, name, beneficiary, fetch, deadline):
    raw = _read(fetch, root, deadline)
    index = parse_referral_html(raw)
    titles = [normalized(node_text(n)) for n in index.nodes if n['tag'] == 'title']
    if len(titles) != 1 or not re.match(re.escape(normalized(name)) + r'(?:$|\s*[|–—-])', titles[0]):
        raise ValueError('Organizer homepage does not identify its appointed name')
    branch = beneficiary['power']
    city, _ = _municipal_issuer(beneficiary['name'], branch)
    body = (r'camara(?: legislativa| municipal)?(?: de vereadores)?(?: do municipio)?'
            if branch == 'legislative' else r'(?:prefeitura(?: municipal)?|municipio)')
    uf = next((k for k,v in _UF_CODES.items() if v == beneficiary['jurisdiction_uf']), None)
    if uf is None:
        raise ValueError('Municipal event requires a verified UF')
    heading = re.compile(r'concurso publico d[ao] ' + body + r' d[aeo] ' + re.escape(city)
                         + r'\s*(?:[-–—/]\s*' + uf + r'|\(' + uf + r'\))')
    cards = {}
    for node in index.nodes:
        if node['tag'] in ('h2', 'h3', 'h4'):
            article = next((p for p in reversed(node['parents']) if p['tag'] == 'article'), None)
            if article is not None:
                cards.setdefault(id(article), []).append(normalized(node_text(node)))
    urls = set()
    for link, url in resolved_links(index, root):
        article = next((p for p in reversed(link['parents']) if p['tag'] == 'article'), None)
        caption = normalized(node_text(link))
        labels = cards.get(id(article), [])
        if (url != root and urlsplit(url).hostname == urlsplit(root).hostname and
                (heading.fullmatch(caption) or (caption in ('mais informacoes', 'saiba mais') and
                 len(labels) == 1 and heading.fullmatch(labels[0])))):
            urls.add(url)
    if len(urls) != 1:
        raise ValueError('Organizer index lacks one distinct event for this issuer and jurisdiction')
    event = urls.pop()
    body = _read(fetch, event, deadline)
    page = parse_referral_html(body)
    headings = [normalized(node_text(n)) for n in page.nodes if n['tag'] == 'h1']
    if len(headings) != 1 or not heading.fullmatch(headings[0]):
        raise ValueError('Organizer event heading differs from the signed issuing authority')
    return [(root, raw), (event, body)], page


def _event_files(page,event,identifier):
    openings,amendments = set(),{}
    for link,url in resolved_links(page,event):
        text = normalized(node_text(link))
        if m := _NUMBER.match(text):
            if '.'.join(str(int(piece)) for piece in m[1].split('.'))+'/'+m[2]==identifier:
                openings.add(url)
        if m:=re.match(r'^retificacao\s+n[.º°o\s]*(\d{1,4})\b',text):
            amendments.setdefault(int(m[1]),set()).add(url)
    if len(openings)!=1:
        raise ValueError('Organizer event lacks a unique PDF for the signed opening number')
    return openings.pop(),amendments


def _amendment_proof(snapshot,opening,urls,offered,archived,fetch,bodies,deadline):
    cited = {int(n) for page in offered for n in versions._ATTRIBUTION.findall(normalized(page))}
    if len(cited)!=1:
        raise ValueError('Changed organizer opening lacks one explicit amendment attribution')
    number = cited.pop()
    acts = [act for act in snapshot['acts'] if act['beneficiary']==opening['beneficiary']
            and act['identity']['kind']=='retificacao' and opening['identity'] in act['references']
            and re.match(str(number)+r'/',act['identity']['identifier'])]
    if len(acts)!=1 or len(urls.get(number,()))!=1:
        raise ValueError('Changed organizer opening needs the signed and organizer amendment')
    amendment = acts[0]
    raw = _body(bodies,amendment['source']['document_digest'],3*1024*1024)
    link, = urls[number]
    copy = _read(fetch,link,deadline,pdf=True)
    if not versions.same_amendment(_pdf_text(raw,deadline),_pdf_text(copy,deadline),amendment['identity']['signed_on']):
        raise ValueError('Organizer amendment differs from the signed official act')
    versions.compare_table_version(archived,offered,_pdf_text(raw,deadline,raw_order=True),number)
    return [(amendment['source']['url'],raw),(link,copy)]


def proof(snapshot,opening,scope,bodies,work,fetch,deadline):
    """Retain a source chain rooted in the locked opening without replacing any official version."""
    source = opening['source']
    original = _body(bodies,source['document_digest'],3*1024*1024)
    pages = _pdf_text(original,deadline)
    appointment = executor(pages)
    chain,page = _event(appointment['root_url'],appointment['name'],opening['beneficiary'],fetch,deadline)
    event = chain[-1][0]
    url,amendments = _event_files(page,event,opening['identity']['identifier'])
    offered = _read(fetch,url,deadline,pdf=True)
    attachments = [(url,offered)]
    if offered!=original:
        extract = _pdf_text(offered,deadline)
        checked = qualify(scope,opening['beneficiary']['name'],'\f'.join(extract),date.fromisoformat(opening['published_on']),source)
        if checked['identity']!=opening['identity'] or checked['beneficiary']!=opening['beneficiary'] or executor(extract)!=appointment:
            raise ValueError('Organizer PDF does not identify the same opening, issuer and executor')
        if list(map(versions.page_text,pages))!=list(map(versions.page_text,extract)):
            raw_original = _pdf_text(original, deadline, raw_order=True)
            raw_offered = _pdf_text(offered, deadline, raw_order=True)
            versions.compare_visible_changes(pages, extract, raw_original, raw_offered)
            attachments += _amendment_proof(snapshot,opening,amendments,raw_offered,raw_original,fetch,bodies,deadline)
    evidence = [{'url':link,'sha256':retain(work,raw)} for link,raw in [(source['url'],original),*chain,*attachments]]
    return {'status':'evidence_ready','candidate':event,'edital_url':source['url'],'edital_sha256':source['document_digest'],
            'candidate_sha256':evidence[2]['sha256'],'official_chain':evidence,
            'opening_executor': appointment}
