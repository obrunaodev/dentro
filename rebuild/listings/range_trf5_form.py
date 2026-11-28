"""Drive the public TRF5 administrative archive's observed form controls."""
from datetime import datetime, timezone
import re
from urllib.parse import urlencode, urlsplit

from rebuild.core.text import normalized
from rebuild.core.encoding import digest
from rebuild.listings.range_archive import _nodes, _selector, _url, read_archive_html
from rebuild.transport.http import MAX_RESPONSE, MIB, Response, SourceFailure
from rebuild.listings.publisher_rules import TRF5_DIARY, TRF5_DIARY_FORM
from rebuild.transport.bodies import retain


HOME = 'https://www.trf5.jus.br/'
PROFILE = 'https://www.cnj.jus.br/poder-judiciario/tribunais/tribunal-regional-federal-da-5a-regiao-trf5/'
MONTHS = ('janeiro', 'fevereiro', 'marco', 'abril', 'maio', 'junho', 'julho', 'agosto',
          'setembro', 'outubro', 'novembro', 'dezembro')
VIS, SEARCH = 'frmVisao', 'frmPesquisa'
VIEW = 'javax.faces.ViewState'
TOKEN = r'[A-Za-z0-9._-]{8,128}'
COMPONENT = r'j_id[0-9]{1,5}'
FORM_PATH = urlsplit(TRF5_DIARY_FORM).path
SESSION_PATH = re.compile(r';jsessionid=' + TOKEN)
VIEW_VALUE = re.compile(r'(<input\b[^>]*\bname="' + re.escape(VIEW) + r'"[^>]*\bvalue=")[^"]*(")')
COOKIE = re.compile(r'^(JSESSIONID=' + TOKEN + r');\s*Path=/diarioeletinternet/?(?:;|$)', re.I)


def diary_exchange(fetch, *, phase, parent, body=None, cookie=None):
    # Keep publisher form state outside the generic request, cache and receipt paths.
    parents = {'landing': 'https://www.trf5.jus.br/', 'months': TRF5_DIARY,
               'list': TRF5_DIARY_FORM, 'expand': TRF5_DIARY_FORM, 'edition': TRF5_DIARY_FORM}
    url = TRF5_DIARY if phase == 'landing' else TRF5_DIARY_FORM
    if (fetch.root != 'https://www.cnj.jus.br/poder-judiciario/tribunais/'
                      'tribunal-regional-federal-da-5a-regiao-trf5/'
            or parent != parents.get(phase) or parent not in fetch.seen
            or urlsplit(url).hostname not in fetch.hosts):
        raise SourceFailure('unverified_trf5_diary_edge')
    if phase == 'landing':
        if body is not None or cookie is not None:
            raise SourceFailure('unverified_trf5_diary_landing')
        method, headers = 'GET', {}
    else:
        if (type(body) is not bytes or not 0 < len(body) <= 8192
                or not re.fullmatch(r'JSESSIONID=[A-Za-z0-9._-]{8,128}', cookie or '')):
            raise SourceFailure('unverified_trf5_diary_session')
        method = 'POST'
        headers = {'content-type': 'application/x-www-form-urlencoded', 'cookie': cookie}
    response = fetch.form_exchange(url, method, body, headers, MAX_RESPONSE if phase == 'edition' else MIB, 12)
    if response.status != 200 or response.url != url:
        raise SourceFailure(f'trf5_diary_http_{response.status}')
    fetch.seen.add(url)
    return response
PREVIOUS = {'landing': {None}, 'months': {'landing'}, 'list': {'months'}, 'expand': {'list'},
            'edition': {'list', 'expand', 'edition'}}


def _label(node):
    return ' '.join(' '.join(node['text']).split())


def _nodes_by_id(reader, tag, identity, parent=None):
    return [node for node in _nodes(reader, _selector(tag), parent)
            if node['attrs'].get('id') == identity]


def _unique(nodes):
    if len(nodes) != 1 or nodes[0]['ambiguous_attrs']:
        raise SourceFailure('trf5_diary_control_unverified')
    return nodes[0]


def verify_navigation(home):
    """Require the court homepage's exact administrative diary target."""
    links = {_url(node, HOME) for node in read_archive_html(home).links
             if normalized(_label(node)) == 'diario eletronico da jf 5ª regiao'}
    if home.url != HOME or links != {TRF5_DIARY}:
        raise SourceFailure('trf5_diary_homepage_link_unverified')


def _form(reader, name):
    form = _unique(_nodes_by_id(reader, 'form', name))
    attrs = form['attrs']
    if (attrs.get('name') != name or attrs.get('method') != 'post'
            or SESSION_PATH.sub('', attrs.get('action', '')) != FORM_PATH):
        raise SourceFailure('trf5_diary_form_action_unverified')
    return form


def _fields(reader, form, name):
    nodes = _nodes(reader, _selector('input[type=hidden]'), form)
    values = {node['attrs'].get('name'): node['attrs'].get('value') for node in nodes}
    passive = {name: name, 'autoScroll': '', f'{name}:j_idcl': '',
               f'{name}:_idcl': '', f'{name}:_link_hidden_': ''}
    if (len(nodes) != len(values) or any(node['ambiguous_attrs'] for node in nodes)
            or values != {**passive, VIEW: values.get(VIEW)}
            or not re.fullmatch(r'[A-Za-z0-9+/=_-]{8,4096}', values.get(VIEW) or '')):
        raise SourceFailure('trf5_diary_form_fields_unverified')
    return values


def _select(reader, parent, name):
    select = _unique(_nodes_by_id(reader, 'select', name, parent))
    if select['attrs'].get('name') != name:
        raise SourceFailure('trf5_diary_select_unverified')
    return select, _nodes(reader, _selector('option'), select)


def _option(options, value, caption, *, selected=False):
    matches = [option for option in options if option['attrs'].get('value') == value]
    option = _unique(matches)
    if (normalized(_label(option)) != caption or selected and
            [node for node in options if 'selected' in node['attrs']] != matches):
        raise SourceFailure('trf5_diary_select_option_unverified')
    return value


def _filters(reader, form, year, month=None):
    params = {}
    options = [('orgao', '5', 'tribunal regional federal da 5ª regiao'),
               ('edicao', '2', 'administrativo'), ('periodo', str(year), str(year))]
    if month is not None:
        options.append(('meses', f'{month:02d}', MONTHS[month - 1]))
    for field, value, label in options:
        name = f'{VIS}:{field}'
        _, offered = _select(reader, form, name)
        params[name] = _option(offered, value, label, selected=month is not None)
    return params


def _months_event(reader, form):
    control, _ = _select(reader, form, VIS + ':periodo')
    if control['attrs'].get('onchange') != 'atuMeses();':
        raise SourceFailure('trf5_diary_month_event_unverified')


def _event(script, form, args):
    pattern = (rf"A4J[.]AJAX[.]Submit\('{form}',{args},\{{'similarityGroupingId':'"
               rf"({form}:{COMPONENT})','parameters':\{{'\1':'\1'\}}"
               rf"(?:\s*,\s*'actionUrl':'{re.escape(FORM_PATH)}')?\s*\}}\s*\)")
    match = re.fullmatch(pattern, script.strip())
    if match is None:
        raise SourceFailure('trf5_diary_ajax_action_unverified')
    return match[1]


def _submit(reader, form):
    candidate = _unique([node for node in _nodes(reader, _selector('input[type=submit]'), form)
                         if node['attrs'].get('value') == 'Pesquisar'])['attrs']
    name = candidate.get('name', '')
    if not re.fullmatch(rf'{VIS}:{COMPONENT}', name) or candidate.get('id') != name:
        raise SourceFailure('trf5_diary_search_action_unverified')
    return name


def clean_markup(response, state=None, session=None):
    """Remove ephemeral JSF state before retaining public controls and rows."""
    media, _, attributes = response.headers.get('content-type', '').lower().partition(';')
    if media not in ('text/html', 'text/xml', 'application/xhtml+xml'):
        raise SourceFailure('trf5_diary_form_media_unverified')
    encoding = 'iso-8859-1' if 'iso-8859-1' in attributes else 'utf-8'
    text = SESSION_PATH.sub('', response.raw.decode(encoding))
    clean = VIEW_VALUE.sub(r'\g<1>REDACTED\2', text)
    for value in (state, session):
        if value and value in clean:
            # A new embedding of volatile state must be reviewed before the body becomes public evidence.
            raise SourceFailure('trf5_diary_form_session_echo_unverified')
    # Reject unfamiliar encodings of form state rather than copying them into receipts.
    if len(re.findall(r'<input\b[^>]*\bname=[\'"]javax[.]faces[.]ViewState[\'"]', clean, re.I)) != clean.count('value="REDACTED"'):
        raise SourceFailure('trf5_diary_form_redaction_unverified')
    return clean.encode()


def _read(response):
    return read_archive_html(Response(response.url, response.raw, response.status,
                                      {'content-type': 'text/html; charset=utf-8'}))


def _state(response):
    # RichFaces returns partial HTML and may supply a refreshed token in its root document.
    matches = set(re.findall(rb'<input\b[^>]*\bname="javax[.]faces[.]ViewState"[^>]*\bvalue="([A-Za-z0-9+/=_-]{8,4096})"',
                             response.raw))
    if len(matches) > 1:
        raise SourceFailure('trf5_diary_ambiguous_view_state')
    return matches.pop().decode() if matches else None


def _count(reader, form):
    values = [match[1] for node in _nodes(reader, _selector('td'), form)
              if (match := re.fullmatch(r'Total de itens:\s*([0-9]{1,3})', _label(node)))]
    if len(values) != 1 or not 1 <= int(values[0]) <= 100:
        raise SourceFailure('trf5_diary_month_total_unverified')
    return int(values[0])


def _inventory(reader, year, month, count):
    table = _unique(_nodes_by_id(reader, 'table', SEARCH + ':tDiarios'))
    headers = [normalized(_label(node)) for node in _nodes(reader, _selector('th'), table)]
    if headers != ['descricao', 'edicao', 'data de disponibilizacao', 'arquivo', 'prorrogacao']:
        raise SourceFailure('trf5_diary_inventory_columns_unverified')
    rows = _nodes(reader, _selector('tr.rich-table-row'), table)
    if len(rows) != count:
        raise SourceFailure('trf5_diary_month_inventory_incomplete')
    items = []
    for index, row in enumerate(rows):
        items.append(_row(reader, row, index, year, month))
    if len({item[1] for item in items}) != count:
        raise SourceFailure('trf5_diary_duplicate_edition')
    return items


def _row(reader, row, index, year, month):
    cells = _nodes(reader, _selector('td'), row)
    if len(cells) != 5 or normalized(_label(cells[1])) != 'administrativo':
        raise SourceFailure('trf5_diary_edition_columns_unverified')
    caption = _label(cells[0])
    title = re.fullmatch(r'diario eletronico administrativo trf5 ([1-9][0-9]{0,3}[.][0-9]{1,2}/20[0-9]{2})',
                         normalized(caption))
    available = datetime.strptime(_label(cells[2]), '%d/%m/%Y').date()
    link = _unique(_nodes(reader, _selector('a[onclick]'), cells[3]))['attrs']
    action = re.fullmatch(rf"return oamSubmitForm\('{SEARCH}','({SEARCH}:tDiarios:{index}:{COMPONENT})','_blank',\[\]\);",
                          link['onclick'])
    image = _unique(_nodes(reader, _selector('img'), cells[3]))['attrs']
    if (title is None or not title[1].endswith(f'/{year}') or (available.year, available.month) != (year, month)
            or action is None or link.get('href') != '#' or link.get('title') != 'Arquivo'
            or link.get('target') != '_blank' or image.get('alt') != caption):
        raise SourceFailure('trf5_diary_edition_row_unverified')
    return available, title[1], action[1]


def parse_inventory(listing, expanded, year, month):
    """Bind public monthly rows and row actions to the selected TRF5 filters."""
    reader = _read(listing)
    _filters(reader, _form(reader, VIS), year, month)
    form = _form(reader, SEARCH)
    return _inventory(_read(expanded), year, month, _count(reader, form))


class DiarySession:
    """Fetch one month through an anonymous session scoped to a single publisher."""

    def __init__(self, fetch):
        self.fetch = fetch
        self.cookie = None
        self.state = None
        self.parent = HOME
        self.phase = None
        self.rows = ()

    def _exchange(self, phase, params=None, *, selector=None, control=None):
        if self.phase not in PREVIOUS[phase]:
            raise SourceFailure('trf5_diary_form_sequence_unverified')
        body = urlencode(params).encode() if params is not None else None
        response = diary_exchange(self.fetch, phase=phase, parent=self.parent, body=body, cookie=self.cookie)
        if 'set-cookie' in response.headers:
            cookie = COOKIE.match(response.headers['set-cookie'])
            if cookie is None:
                raise SourceFailure('trf5_diary_cookie_scope_unverified')
            self.cookie = cookie[1]
        if self.cookie is None:
            raise SourceFailure('trf5_diary_anonymous_session_missing')
        parent, self.parent = self.parent, response.url
        if phase == 'edition':
            if response.headers.get('content-type', '').partition(';')[0].lower() != 'application/pdf':
                raise SourceFailure('trf5_diary_edition_not_pdf')
            public = response.raw
        else:
            observed = _state(response)
            if observed is None and phase != 'months':
                raise SourceFailure('trf5_diary_view_state_unverified')
            self.state = observed or self.state
            public = clean_markup(response, self.state, self.cookie.partition('=')[2])
        key = retain(self.fetch.directory, public)
        self.fetch.receipts.append({'url': response.url, 'parent': parent, 'status': 200,
                                    'method': 'GET' if params is None else 'POST', 'sha256': key, 'cached': False,
                                    'bytes': len(public), 'trf5_phase': phase, 'trf5_selector': selector,
                                    'trf5_control': control, 'retrieved_at': datetime.now(timezone.utc).isoformat()})
        self.phase = phase
        return Response(response.url, public, 200, {})

    def month(self, year, month):
        """Read and verify the complete administrative archive inventory for one month."""
        landing = self._exchange('landing')
        reader = _read(landing)
        form = _form(reader, VIS)
        _months_event(reader, form)
        script = re.findall(rb'atuMeses=function\(\)\{([^\n]+)\};', landing.raw)
        event = _event(_unique_script(script), VIS, 'null')
        public = _fields(reader, form, VIS) | _filters(reader, form, year) | {VIS + ':meses': ''}
        key = f'{year}-{month:02d}'
        months = self._exchange('months', public | {VIEW: self.state, 'AJAXREQUEST': '_viewRoot', event: event},
                                selector=key)
        _, choices = _select(_read(months), None, VIS + ':meses')
        value = _option(choices, f'{month:02d}', MONTHS[month - 1])
        listing = self._exchange('list', public | {VIEW: self.state, VIS + ':meses': value,
                                                   _submit(reader, form): 'Pesquisar'}, selector=key)
        result = _read(listing)
        pdf = _form(result, SEARCH)
        self.download_fields = _fields(result, pdf, SEARCH)
        total = _count(result, pdf)
        if len(_nodes(result, _selector('tr.rich-table-row'), pdf)) == total:
            expanded = listing
        else:
            expanded = self._expand(result, pdf, total, key)
        self.rows = frozenset(parse_inventory(listing, expanded, year, month))
        return landing, months, listing, expanded, sorted(self.rows, reverse=True)

    def _expand(self, reader, form, total, key):
        name = SEARCH + ':quantidadeRegistros'
        select, choices = _select(reader, form, name)
        offered = [int(_option(choices, str(size), str(size))) for size in (25, 50, 100) if size >= total]
        page = _unique(_nodes_by_id(reader, 'input', SEARCH + ':pagina', form))['attrs']
        if page.get('name') != SEARCH + ':pagina' or page.get('value') != '1':
            raise SourceFailure('trf5_diary_expand_page_unverified')
        event = _event(select['attrs'].get('onchange', ''), SEARCH, 'event')
        return self._exchange('expand', self.download_fields | {VIEW: self.state, 'AJAXREQUEST': '_viewRoot',
                              event: event, name: str(min(offered)), page['name']: '1'}, selector=key)

    def edition(self, available, serial, action):
        """Download the exact row action from the observed monthly inventory."""
        if (available, serial, action) not in self.rows:
            raise SourceFailure('trf5_diary_unknown_edition_control')
        return self._exchange('edition', self.download_fields | {VIEW: self.state, SEARCH + ':_idcl': action},
                              selector=f'{available.isoformat()}:{serial}', control=action)


def _unique_script(scripts):
    if len(scripts) != 1:
        raise SourceFailure('trf5_diary_month_script_unverified')
    return scripts[0].decode().removesuffix(';')
