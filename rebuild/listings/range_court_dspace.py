"""Read an official court's administrative-act collection and authenticate candidate copies."""
from datetime import date
import json
from pathlib import Path, PurePosixPath
import re
import tempfile
import time
from urllib.parse import urlencode, urlsplit

from rebuild.core.text import normalized
from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.core.encoding import canonical, digest
from rebuild.listings.authorization_leads import authorization_kind
from rebuild.listings.range_archive import _nodes, _selector, _url, read_archive_html
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_handoff import _body
from rebuild.transport.http import MIB, Response, SourceFailure
from rebuild.transport.bodies import retain


RESULTS = 'div#aspect_artifactbrowser_AdvancedSearch_div_search-results'
FORM = 'form#aspect_artifactbrowser_AdvancedSearch_div_search-query-CommunityCollection'
DIRECTORY_ROOT = 'https://www.cnj.jus.br/poder-judiciario/tribunais/'
LABOR_PROFILE_PATH = r'/poder-judiciario/tribunais/tribunal-regional-do-trabalho-da-(\d+)a-regiao-(trt\1)/'
MONTHS = 'janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro'.split()
ORDINAL = re.compile(r'^\s*I\)\s+(.+?)^\s*II\)', re.M | re.S)


def _nodes_for(reader, selector, parent=None):
    return _nodes(reader, _selector(selector), parent)


def _one(reader, selector, parent=None):
    rows = _nodes_for(reader, selector, parent)
    if len(rows) != 1:
        raise SourceFailure('court_archive_structure_unverified')
    return rows[0]


def _text(node):
    return ' '.join(''.join(node['text']).split())


def _link(node, parent, *, host=None, path=None):
    url = _url(node, parent)
    parsed = urlsplit(url)
    if (host and parsed.hostname != host or path and not re.fullmatch(path, parsed.path)):
        raise SourceFailure('court_archive_link_outside_scope')
    return url


def _search_route(root, fetch, profile):
    home = fetch(root, parent=profile['court_parent'])
    home_reader = read_archive_html(home)
    suffix = profile['court_key'] + '.jus.br'
    collections = set()
    for node in home_reader.links:
        if normalized(_text(node)) not in ('atos normativos', 'atos administrativos'):
            continue
        url = _link(node, home.url)
        parts = urlsplit(url)
        if (parts.hostname.endswith('.' + suffix)
                and re.fullmatch(r'/[\w-]+/handle/\d+/\d+', parts.path) and not parts.query):
            collections.add(url)
    if len(collections) != 1:
        raise SourceFailure('court_archive_collection_unverified')
    url = collections.pop()
    fetch.hosts = fetch.hosts | {urlsplit(url).hostname}
    collection = fetch(url, parent=home.url)
    if collection.url != url:
        raise SourceFailure('court_archive_collection_redirect_unverified')
    reader = read_archive_html(collection)
    form = _one(reader, FORM)
    fields = {node['attrs'].get('name'): node['attrs'].get('value', '')
              for node in _nodes_for(reader, 'input[name]', form)}
    if (fields.get('field2'), fields.get('field8'), fields.get('num_search_field')) != ('assunto', 'dataPublicacao', '12'):
        raise SourceFailure('court_archive_search_fields_unverified')
    if form['attrs'].get('action') != urlsplit(collection.url).path + '/advanced-search':
        raise SourceFailure('court_archive_search_route_unverified')
    return collection, collection.url + '/advanced-search'


def _directory_member(directory, profile):
    territory = profile.get('territory')
    if not isinstance(territory, str) or not re.fullmatch('[A-Z]{2}', territory):
        raise SourceFailure('court_directory_territory_unqualified')
    reader = read_archive_html(directory)
    block = _one(reader, 'div.' + profile['directory_block'])
    if normalized(_text(_one(reader, 'h4', block))) != 'tribunais regionais do trabalho:':
        raise SourceFailure('court_directory_scope_unverified')
    issuer = None
    for row in _nodes_for(reader, 'div.col-sm-4', block):
        label = _text(_one(reader, 'span', row))
        scope = re.fullmatch(r'\(([A-Z]{2}(?: e [A-Z]{2})*)( / [^)]+)?\)', label)
        if scope is None or territory not in scope[1].split(' e '):
            continue
        if scope[2]:
            raise SourceFailure('court_directory_municipality_scope_unqualified')
        anchor = _one(reader, 'a[href]', row)
        url = _link(anchor, directory.url, host=urlsplit(directory.url).hostname, path=LABOR_PROFILE_PATH)
        match = re.fullmatch(LABOR_PROFILE_PATH, urlsplit(url).path)
        name, _, alias = _text(anchor).rpartition(' (')
        if issuer or alias.casefold() != match[2] + ')' or not name:
            raise SourceFailure('court_directory_member_ambiguous')
        issuer = name, match[2], url, profile['jurisdiction_uf'] if scope[1] == territory else None
    if issuer is None:
        raise SourceFailure('court_directory_member_unavailable')
    return issuer


def _regional_labor_court(root, fetch, profile):
    if root != DIRECTORY_ROOT:
        raise SourceFailure('court_directory_root_unqualified')
    directory = fetch(root)
    if directory.url != root:
        raise SourceFailure('court_directory_redirect_unverified')
    name, key, url, jurisdiction = _directory_member(directory, profile)
    response = fetch(url, parent=directory.url)
    if response.url != url:
        raise SourceFailure('court_directory_member_redirect_unverified')
    from rebuild.listings.range_member_archive import _listed_homepage

    rule = {'official_suffixes': ['jus.br'], 'homepage': {
        'container': 'ul.elementor-icon-list-items', 'icon': 'i.fa-atlas'}}
    home = _listed_homepage(response, rule)
    suffix = key + '.jus.br'
    host = urlsplit(home).hostname
    if host != suffix and not host.endswith('.' + suffix):
        raise SourceFailure('court_directory_member_origin_unverified')
    fetch.hosts = fetch.hosts | {host}
    # The institution directory keys CNJ members by provider and their exact profile URL.
    institution_id = 'institution:' + digest(('cnj-directory\0' + response.url).encode())
    return home, {**profile, 'court_parent': response.url, 'court_key': key,
                  'institution_id': institution_id, 'institution_name': name, 'jurisdiction_uf': jurisdiction}


def _results_page(response, collection, query, offset):
    reader = read_archive_html(response)
    summary = _text(_one(reader, 'p.result-query'))
    if query not in summary or 'assunto:concurso assunto:público' not in summary:
        raise SourceFailure('court_archive_search_scope_unverified')
    count = re.search(r' produziu (\d+) resultado\(s\)\.$', summary)
    if count is None:
        raise SourceFailure('court_archive_search_count_unverified')
    total = int(count[1])
    if total == 0:
        return total, []
    listing = _one(reader, RESULTS)
    prefix = str(PurePosixPath(urlsplit(collection.url).path).parent)
    rows = []
    for node in _nodes_for(reader, 'li.ds-artifact-item', listing):
        title_div = _one(reader, 'div.artifact-title', node)
        anchor = _one(reader, 'a[href]', title_div)
        url = _link(anchor, response.url, host=urlsplit(collection.url).hostname, path=re.escape(prefix) + r'/\d+')
        if urlsplit(url).query or url == collection.url:
            raise SourceFailure('court_archive_item_link_unverified')
        abstracts = _nodes_for(reader, 'div.resumo', node)
        if len(abstracts) > 1:
            raise SourceFailure('court_archive_item_abstract_ambiguous')
        title = _text(anchor).removeprefix('Título: ')
        abstract = _text(abstracts[0]).removeprefix('Resumo: ') if abstracts else ''
        rows.append((title, url, abstract))
    if len(rows) != min(20, total - offset):
        raise SourceFailure('court_archive_page_count_unverified')
    return total, rows


def _browse(collection, route, window, fetch, receipt):
    dates = ' TO '.join(day.strftime('%Y%m%d') for day in window)
    query = f'dataPublicacao:[{dates}]'
    parent, total, seen = collection.url, None, set()
    for page in range(1, 21):
        params = {'query2': 'concurso público', 'field2': 'assunto', 'field8': 'dataPublicacao',
                  'query8': '[' + dates + ']', 'conjunction8': 'AND', 'num_search_field': '12',
                  'results_per_page': '20', 'page': page}
        response = fetch(route + '?' + urlencode(params), parent=parent)
        if urlsplit(response.url)._replace(query='').geturl() != route:
            raise SourceFailure('court_archive_search_redirect_unverified')
        page_total, rows = _results_page(response, collection, query, 20 * (page - 1))
        if total is not None and page_total != total or any(url in seen for _, url, _ in rows):
            raise SourceFailure('court_archive_search_pagination_changed')
        total = page_total
        receipt['listing_urls'].append(response.url)
        for title, url, abstract in rows:
            if url in seen:
                raise SourceFailure('court_archive_search_duplicate_item')
            seen.add(url)
            yield response, title, url, abstract
        if len(seen) == total:
            receipt.update(status='checked', indexed_results=total)
            return
        parent = response.url
    raise SourceFailure('court_archive_search_page_budget')


def _item_identity(title):
    match = re.fullmatch(r'(resolucao administrativa|resolucao|portaria|ato) n[. ]* (\d+), de '
                         r'(\d{1,2}) de ([a-z]+) de (\d{4})[.]?', normalized(title))
    if match is None or match[4] not in MONTHS:
        raise SourceFailure('court_archive_act_identity_unverified')
    return match[1], match[2], date(int(match[5]), MONTHS.index(match[4]) + 1, int(match[3]))


def _item_fields(reader, view):
    fields = {}
    for row in _nodes_for(reader, 'tr.ds-table-row', view):
        cells = _nodes_for(reader, 'td', row)
        if len(cells) == 2 and 'label-cell' in cells[0]['attrs'].get('class', '').split():
            name = normalized(_text(cells[0])).rstrip(':')
            if name in fields:
                raise SourceFailure('court_archive_item_field_ambiguous')
            fields[name] = _text(cells[1])
    return fields


def _item_pdf(item, title, window, fetch, profile):
    reader = read_archive_html(item)
    view = _one(reader, 'div#aspect_artifactbrowser_ItemViewer_div_item-view')
    fields = _item_fields(reader, view)
    published = date.fromisoformat(fields.get('data de publicacao', ''))
    if (fields.get('titulo') != title or normalized(profile['institution_name']) not in normalized(fields.get('autor', ''))
            or not window[0] <= published <= window[1]):
        raise SourceFailure('court_archive_item_metadata_unverified')
    return published, _repository_pdf(item, reader, view, fetch)


def _repository_pdf(item, reader, view, fetch):
    path = urlsplit(item.url).path
    repository, handle = path.split('/handle/', 1)
    urls = {_link(node, item.url) for node in _nodes_for(reader, 'a[href]', view)
            if normalized(_text(node)) == 'visualizar/abrir'}
    owner = urlsplit(item.url).hostname
    pdfs = [url for url in urls if urlsplit(url).hostname == owner and re.fullmatch(
            re.escape(repository + '/bitstream/handle/' + handle + '/') + r'[^/]+\.pdf', urlsplit(url).path, re.I)]
    if len(pdfs) != 1:
        raise SourceFailure('court_archive_pdf_link_unverified')
    pdf = fetch(pdfs[0], parent=item.url)
    if pdf.url != pdfs[0] or pdf.headers.get('content-type', '').partition(';')[0].lower() != 'application/pdf':
        raise SourceFailure('court_archive_pdf_response_unverified')
    return pdf


def _operative_kind(text, title, institution):
    before, marker, after = text.partition('RESOLVEU,')
    clause = ORDINAL.search(after)
    employer = normalized(institution)
    if (not marker or clause is None or normalized(title).rstrip('.') not in normalized(before)
            or employer not in normalized(before)):
        raise SourceFailure('court_archive_first_operative_clause_unverified')
    operative = re.sub(r'^\s*autorizar\b', 'Autoriza', clause[1], flags=re.I)
    normalized_clause = normalized(operative)
    if not normalized_clause.startswith('autoriza '):
        raise SourceFailure('court_archive_first_operative_clause_unverified')
    # A court certification can authorize work for another employer. Its header only proves the issuer.
    scope = (r'\bconcurso publico para provimento de cargos de [a-z0-9 -]{1,160} '
             r'do quadro permanente de pessoal do ' + re.escape(employer) + r'(?:[.]?$|, conforme [^.;]+[.]?$)')
    if normalized_clause.count('concurso publico') != 1 or normalized_clause.count('quadro') != 1 or not re.search(
            scope, normalized_clause):
        raise SourceFailure('court_archive_act_beneficiary_unverified')
    return authorization_kind(operative)


def _prove_act(listing, title, url, fetch, profile, window, deadline, screened):
    kind, identifier, signed = _item_identity(title)
    item = fetch(url, parent=listing.url)
    if item.url != url:
        raise SourceFailure('court_archive_item_redirect_unverified')
    published, pdf = _item_pdf(item, title, window, fetch, profile)
    pages = _pdf_text(pdf.raw, deadline)
    institution = profile['institution_name']
    kind_proved = _operative_kind(pages[0], title, institution)
    if signed > published or kind_proved != screened:
        raise SourceFailure('court_archive_act_scope_unverified')
    document = digest(pdf.raw)
    evidence = {'listing_digest': digest(listing.raw), 'item_digest': digest(item.raw),
                'text_digest': retain(fetch.directory, '\f'.join(pages).encode()),
                'source_kind': 'official_court_repository_copy'}
    issuer = profile['institution_id']
    act = {'identity': {'issuer_id': issuer, 'kind': kind.replace(' ', '_'), 'identifier': identifier,
                         'signed_on': signed.isoformat()}, 'references': [],
            'beneficiary': {'institution_id': issuer, 'name': institution, 'level': 'federal',
                            'power': 'judiciary', 'jurisdiction_uf': profile['jurisdiction_uf'],
                            'jurisdiction_city': None},
            'lifecycle': 'preparatory' if kind_proved == 'preparation' else 'authorized',
            'published_on': published.isoformat(), 'source': {'url': pdf.url, 'document_digest': document,
                'proof_id': digest(canonical([document, evidence]))}, 'facts': {'it_status': 'unresolved'}}
    validate_evidence(act)
    return act, evidence


def _scan_dspace(root, window, fetch, profile, deadline, result):
    collection, route = _search_route(root, fetch, profile)
    receipt = {'kind': 'court_recruitment_subject_search', 'status': 'partial', 'url': collection.url,
               'listing_urls': [], 'window': [day.isoformat() for day in window]}
    result['archive_coverage'].append(receipt)
    try:
        for listing, title, url, abstract in _browse(collection, route, window, fetch, receipt):
            screened = authorization_kind(abstract)
            if not screened:
                continue
            try:
                act, evidence = _prove_act(listing, title, url, fetch, profile, window, deadline, screened)
            except (ValueError, OSError) as error:
                result['gaps'].append({'reason': str(error)[:240], 'url': url, 'kind': 'court_act_copy'})
                continue
            result['official_acts'].append(act)
            result['official_act_evidence'].append({'url': url, 'proof_id': act['source']['proof_id'], **evidence})
    except (ValueError, OSError) as error:
        result['gaps'].append({'reason': str(error)[:240], 'url': collection.url, 'kind': 'court_archive_search'})
    if profile.get('publication_date_inventory'):
        from rebuild.listings.range_court_dates import inspect_dates
        inspect_dates(collection, fetch, profile, window, deadline, result)
    else:
        result['gaps'].append({'reason': 'court_archive_unindexed_acts_unqualified', 'url': collection.url})


def _probe_normative_repository(home, window, fetch, profile, result):
    from rebuild.listings.range_court_normative import observe_legacy_cutoff

    reader = read_archive_html(home)
    host = urlsplit(home.url).hostname
    links = {_link(node, home.url) for node in reader.links
             if normalized(_text(node)).lstrip('> ') == 'legislacao'}
    internal = {url for url in links if urlsplit(url).hostname == host and not urlsplit(url).query}
    if len(internal) != 1:
        raise SourceFailure('court_normative_portal_unverified')
    landing = fetch(internal.pop(), parent=home.url)
    links = {_link(node, landing.url) for node in read_archive_html(landing).links
             if normalized(_text(node)) == 'atos normativos'}
    target_host = 'atosnormativos.' + profile['court_key'] + '.jus.br'
    targets = {url for url in links if urlsplit(url).hostname == target_host}
    if len(targets) != 1:
        raise SourceFailure('court_normative_publisher_link_unverified')
    fetch.hosts = fetch.hosts | {target_host}
    url = targets.pop()
    try:
        fetch(url, parent=landing.url)
    except (ValueError, OSError) as error:
        reason = str(error)[:240]
    else:
        reason = 'court_normative_repository_index_unqualified'
    result['gaps'].append({'reason': reason, 'url': url, 'kind': 'court_normative_repository'})
    observe_legacy_cutoff(landing, url, window, fetch, result)


def scan_court_dspace(root, window, fetch, profile, deadline):
    """Discover court-owned copies and independently qualify the linked DEJT edition index."""
    home_url, profile = _regional_labor_court(root, fetch, profile)
    result = {'editions': [], 'publications': [], 'official_acts': [], 'official_act_evidence': [],
              'gaps': [], 'archive_coverage': []}
    channel = profile.get('court_repository', 'dspace')
    if profile.get('staff_recruitment_archive'):
        from rebuild.listings.range_trt10_recruitment import scan_trt10_recruitment

        try:
            home = fetch(home_url, parent=profile['court_parent'])
            scan_trt10_recruitment(home, window, fetch, profile, deadline, result)
        except (ValueError, OSError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'url': home_url, 'kind': 'trt10_recruitment_archive'})
    if profile.get('dejt_admin_index'):
        from rebuild.listings.range_dejt_index import scan_dejt, scan_dejt_body

        try:
            home = fetch(home_url, parent=profile['court_parent'])
            publisher, index = scan_dejt(home, window, fetch, profile['court_key'])
            result['archive_coverage'].append(index)
        except (ValueError, OSError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'url': home_url, 'kind': 'dejt_admin_index'})
        else:
            day = index['edition']['disclosed_on']
            if window[0] != window[1]:
                result['gaps'].append({'reason': 'dejt_admin_other_dates_unqualified', 'url': index['url'],
                                       'kind': 'dejt_admin_index', 'covered_on': day, 'window': index['window']})
            try:
                result['editions'].append(scan_dejt_body(publisher, index, fetch, deadline))
            except (ValueError, OSError) as error:
                result['gaps'].append({'reason': str(error)[:240], 'url': index['url'],
                                       'kind': 'edition_body', 'date': day})
    try:
        if channel == 'dspace':
            _scan_dspace(home_url, window, fetch, profile, deadline, result)
        elif channel == 'normative':
            home = fetch(home_url, parent=profile['court_parent'])
            _probe_normative_repository(home, window, fetch, profile, result)
        else:
            raise SourceFailure('court_repository_protocol_unqualified')
    except (ValueError, OSError) as error:
        result['gaps'].append({'reason': str(error)[:240], 'url': home_url, 'kind': 'court_repository'})
    return result


class _RetainedCourtFetch:
    def __init__(self, requests, source, generated, hosts, *, selected_edges_only=False):
        self.source, self.directory, self.hosts = source, generated, set(hosts)
        self.receipts = requests
        self.responses = {}
        self.ambiguity_read = False
        for item in requests:
            if item['method'] == 'GET' and item['status'] == 200:
                edge = item['url'], item['parent']
                captures = self.responses.setdefault(edge, set())
                captures.add(item['sha256'])
                if len(captures) > 1 and not selected_edges_only:
                    raise SourceFailure('court_replay_evidence_ambiguous')

    def __call__(self, url, *, parent=None, limit=3 * MIB, method='GET', body=None, headers=None):
        captures = self.responses.get((url, parent))
        if not captures or urlsplit(url).hostname not in self.hosts or method != 'GET' or body is not None:
            raise SourceFailure('court_replay_edge_unavailable')
        if len(captures) > 1:
            self.ambiguity_read = True
            self.require_unambiguous_reads()
        raw = _body(self.source, next(iter(captures)), limit)
        content_type = 'application/pdf' if raw.startswith(b'%PDF-') else 'text/html; charset=utf-8'
        return Response(url, raw, 200, {'content-type': content_type})

    def require_unambiguous_reads(self):
        """Reject an ambiguous selected edge even if an optional read caught the failure."""
        if self.ambiguity_read:
            raise SourceFailure('court_replay_evidence_ambiguous')


def verify_court_act_evidence(result, directory, *, profiles_path=Path(__file__).with_name('range_sources.json')):
    """Rebuild the complete court observation from its retained HTTP and native text bytes."""
    if result['root_url'] != DIRECTORY_ROOT:
        raise SourceFailure('court_replay_root_unqualified')
    directory = directory.resolve()
    profile = json.loads(profiles_path.read_bytes())['profiles'].get(result['root']['id'])
    if profile is None or profile.get('protocol') != 'court-dspace':
        raise SourceFailure('court_replay_profile_unqualified')
    window = tuple(date.fromisoformat(day) for day in result['window'])
    with tempfile.TemporaryDirectory(prefix='dentro-court-replay-') as generated:
        fetch = _RetainedCourtFetch(result['requests'], directory, Path(generated), profile['hosts'])
        # DSpace copies originate only in the repository. The independent DEJT index cannot qualify an act.
        date_kinds = {'court_recruitment_subject_search', 'court_publication_date_inventory'}
        coverage = [row for row in result['archive_coverage'] if row['kind'] in date_kinds]
        profile = dict(profile, dejt_admin_index=False, staff_recruitment_archive=False, publication_date_inventory=any(
            row['kind'] == 'court_publication_date_inventory' for row in coverage))
        replay = scan_court_dspace(DIRECTORY_ROOT, window, fetch, profile, time.monotonic() + 90)
        for key in ('official_acts', 'official_act_evidence'):
            if replay[key] != result[key]:
                raise SourceFailure('court_replay_observation_mismatch')
        if coverage != replay['archive_coverage']:
            raise SourceFailure('court_replay_observation_mismatch')
        for item in replay['official_act_evidence']:
            _body(directory, item['text_digest'], 16 * MIB)
    return replay['official_acts']
