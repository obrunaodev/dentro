"""Read public form-based publication lists without executing publisher JavaScript."""
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from html.parser import HTMLParser
from http.cookiejar import CookieJar
from urllib.parse import urlencode, urljoin, urlsplit

from .protocols import permitted_listing, render
from .sources import archive_response, fetch, PDF_LIMIT


class _FormFields(HTMLParser):
    """Read observed form controls and hidden state from one configured public form."""
    def __init__(self, form_id):
        super().__init__(convert_charrefs=True)
        self.form_id, self.active, self.action = form_id, False, None
        self.values, self.controls, self.choices = {}, set(), {}
        self.select = None

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == 'form':
            self.active = attrs.get('id') == self.form_id
            if self.active:
                self.action = attrs.get('action', '')
        if not self.active:
            return
        name = attrs.get('name')
        if tag in ('input', 'select', 'button') and name:
            self.controls.add(name)
        if tag == 'input' and name:
            if attrs.get('type') == 'password':
                raise ValueError('Private login forms are not supported')
            value = attrs.get('value')
            if value is None:
                value = ''
            if attrs.get('type') in ('radio', 'checkbox'):
                self.choices.setdefault(name, set()).add(value)
                if 'checked' not in attrs:
                    return
            self.values[name] = value
        if tag == 'select':
            self.select = name
        if tag == 'option' and self.select:
            value = attrs.get('value')
            if value is None:
                value = ''
            self.choices.setdefault(self.select, set()).add(value)
            if self.select not in self.values or 'selected' in attrs:
                self.values[self.select] = value

    def handle_endtag(self, tag):
        if tag == 'form':
            self.active = False
        if tag == 'select':
            self.select = None


class _PublicationRows(HTMLParser):
    """Read dated table rows whose download event contains one literal configured value."""
    def __init__(self, config):
        super().__init__(convert_charrefs=True)
        self.config, self.stack, self.rows = config, [], []
        key = re.escape(config['event_parameter'])
        self.event = re.compile(r"\{\s*['\"]?" + key + r"['\"]?\s*:\s*(['\"])([^'\"]{1,500})\1\s*\}")

    def handle_starttag(self, tag, attributes):
        if tag == 'tr':
            self.stack.append({'cells': [], 'text': None, 'event': None})
        if not self.stack:
            return
        if tag == 'td':
            self.stack[-1]['text'] = []
        event = self.event.search((dict(attributes).get('onclick') or ''))
        if event:
            self.stack[-1]['event'] = event[2]

    def handle_data(self, text):
        if self.stack and self.stack[-1]['text'] is not None:
            self.stack[-1]['text'].append(text)

    def handle_endtag(self, tag):
        if not self.stack:
            return
        row = self.stack[-1]
        if tag == 'td' and row['text'] is not None:
            row['cells'].append(' '.join(''.join(row['text']).split()))
            row['text'] = None
        if tag == 'tr':
            self.stack.pop()
            maximum = max(self.config['date_column'], self.config['title_column'])
            if len(row['cells']) <= maximum:
                return
            literal_date = row['cells'][self.config['date_column']]
            if not re.fullmatch(r'\d{2}/\d{2}/\d{4}', literal_date):
                return
            if row['event'] is None:
                raise ValueError('Publication has no supported literal download event')
            published = datetime.strptime(literal_date, '%d/%m/%Y').date().isoformat()
            title = row['cells'][self.config['title_column']]
            if not 1 <= len(title) <= 1000:
                raise ValueError('Invalid public form publication title')
            self.rows.append({'date': published, 'title': title, 'event': row['event']})
            if len(self.rows) > 1000:
                raise ValueError('Public form exceeded its publication row limit')


@dataclass
class _FormSession:
    jar: CookieJar
    action: str
    values: dict
    body: bytes
    evidence: list


def _fields(body, config):
    from .documents import decode_html
    parser = _FormFields(config['id'])
    parser.feed(decode_html(body)[0])
    if parser.action is None or len(parser.controls) > 200 or any(len(value) > 65536 for value in parser.values.values()):
        raise ValueError('Configured public form was not found or exceeded its limits')
    return parser


def _request(source, jar, url, data=None, limit=None, *, fetcher=None, retain=True):
    from .sources import LIMIT
    if not permitted_listing(source, url) or urlsplit(url).hostname != urlsplit(source['url']).hostname:
        raise ValueError('Public form attempted to submit outside its configured origin')
    headers = {'Content-Type': 'application/x-www-form-urlencoded'} if data is not None else {}
    request = fetch if fetcher is None else fetcher
    body = request(url, data=data, headers=headers, cookie_jar=jar, limit=LIMIT if limit is None else limit)
    digest = hashlib.sha256(body).hexdigest()
    evidence = {'url': url, 'sha256': digest}
    if retain:
        evidence['archive_key'] = archive_response('form_protocol', body, digest)
    return body, evidence


def _search(source, cursor, *, fetcher=None, retain=True):
    config = source['config']['form']
    if any(not isinstance(cursor.get(key), str) for key in ('start_date', 'end_date')):
        raise ValueError('Public form requires explicit date boundaries')
    start, end = date.fromisoformat(cursor['start_date']), date.fromisoformat(cursor['end_date'])
    if start > end or (end - start).days > 7:
        raise ValueError('Public form requires a search window of at most eight dates')
    context = {**cursor, 'from_date_br': start.strftime('%d/%m/%Y'), 'to_date_br': end.strftime('%d/%m/%Y')}
    jar = CookieJar()
    body, first = _request(source, jar, source['url'], fetcher=fetcher, retain=retain)
    form = _fields(body, config)
    fields = render(config['fields'], context)
    if set(fields) - form.controls or config['submit_value'] not in form.controls:
        raise ValueError('Configured public form controls were not observed')
    if any(key in form.choices and value not in form.choices[key] for key, value in fields.items()):
        raise ValueError('Configured public form choice was not observed')
    action = urljoin(source['url'], form.action)
    values = {**form.values, **fields, config['event_parameter']: config['submit_value']}
    body, second = _request(source, jar, action, data=urlencode(values).encode(), fetcher=fetcher, retain=retain)
    updated = _fields(body, config)
    if any(updated.values.get(key) != value for key, value in fields.items()):
        raise ValueError('Publisher did not accept the configured public search fields')
    return _FormSession(jar, urljoin(source['url'], updated.action), {**updated.values, **fields}, body, [first, second])


def probe_form(source, cursor, fetcher):
    """Check one public form search without retaining session-bearing responses."""
    if not isinstance(source, dict) or source.get('adapter') != 'form' or not isinstance(cursor, dict) or not callable(fetcher):
        raise ValueError('Invalid public form probe')
    session = _search(source, cursor, fetcher=fetcher, retain=False)
    _rows(source, session)
    return hashlib.sha256(session.body).hexdigest()


def _rows(source, session):
    from .documents import decode_html
    from .registry import validate_source
    parser = _PublicationRows(source['config']['form'])
    parser.feed(decode_html(session.body)[0])
    canonical = validate_source(source)['id']
    for row in parser.rows:
        identity = json.dumps([canonical, row['date'], row['title']], ensure_ascii=False)
        row['key'] = hashlib.sha256(identity.encode()).hexdigest()[:24]
    return parser.rows


def form_listing(source, cursor):
    """Return stable publication references without persisting session state in resumable cursors."""
    if not isinstance(source, dict) or source.get('adapter') != 'form' or not isinstance(cursor, dict):
        raise ValueError('Invalid public form listing')
    from .registry import validate_source
    source = validate_source(source)
    session = _search(source, cursor)
    observations = []
    for row in _rows(source, session):
        descriptor = {key: row[key] for key in ('key', 'title', 'date')}
        descriptor.update(start_date=cursor['start_date'], end_date=cursor['end_date'])
        observations.append({'title': row['title'], 'url': source['url'].split('#')[0] + '#publication-' + row['key'],
            'published_at': row['date'] if source['config']['form']['date_kind'] == 'publication' else None,
            'available_at': row['date'] if source['config']['form']['date_kind'] == 'availability' else None,
            'excerpt': '', 'institution': source['label'], 'page': None, 'form_publication': descriptor})
    return session.body, observations, {'count': len(observations), 'next_url': None, 'request_evidence': session.evidence}


def form_document(source, descriptor):
    """Reopen the public search and match a stable publication before submitting its current download event."""
    if (not isinstance(source, dict) or source.get('adapter') != 'form' or not isinstance(descriptor, dict)
            or set(descriptor) != {'key', 'title', 'date', 'start_date', 'end_date'}
            or any(not isinstance(value, str) for value in descriptor.values())):
        raise ValueError('Invalid public form publication reference')
    from .registry import validate_source
    source = validate_source(source)
    session = _search(source, descriptor)
    row = next((item for item in _rows(source, session) if all(item[key] == descriptor[key] for key in ('key', 'title', 'date'))), None)
    if row is None:
        raise ValueError('Publication was not present in the refreshed public search')
    parameter = source['config']['form']['event_parameter']
    data = urlencode({**session.values, parameter: row['event']}).encode()
    body, evidence = _request(source, session.jar, session.action, data=data, limit=PDF_LIMIT)
    if not body.startswith(b'%PDF-'):
        raise ValueError('Public form download did not return a PDF')
    return body, session.evidence + [evidence]
