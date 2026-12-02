"""Read each DOU day from INLABS, the Imprensa Nacional's official open-data channel, and keep its acts.

INLABS publishes, per day, one ZIP of XML per DOU section (DO1, DO2, DO3 and extra editions DO1E/DO2E/DO3E).
This reader logs in with the account in a secret file, lists each day's folder, stores every section ZIP and the
text of every act by digest, and records each day and section with its outcome. It knows nothing about
concursos or funding calls: consumers read the stored acts. See docs/specs/dentro-rebuild/dou-inlabs-reader.md.
"""
import argparse
from dataclasses import dataclass
from datetime import date, datetime, time as clock, timedelta, timezone
from html.parser import HTMLParser
import io
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlencode
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo
import zipfile

from psycopg.types.json import Jsonb

from rebuild.core.encoding import digest
from rebuild.institutions.sync import boundary, connect
from rebuild.listings import inlabs_listing
from rebuild.listings.inlabs_link import link_day
from rebuild.transport.bodies import retain
from rebuild.transport.http import MIB, SourceFailure, request

BASE = 'https://inlabs.in.gov.br/'
SECTIONS = ('DO1', 'DO2', 'DO3', 'DO1E', 'DO2E', 'DO3E')
COOKIE = 'inlabs_session_cookie'
# The official INLABS scripts identify themselves with this header ("script" in hex).
ORIGIN = {'origem': '736372697074'}
BRASILIA = ZoneInfo('America/Sao_Paulo')
# INLABS publishes each day from 10:00 Brasília time.
AVAILABLE_FROM = clock(10, 0)
MAX_ZIP = 64 * MIB
MAX_XML = 16 * MIB
MAX_UNPACKED = 512 * MIB
MAX_FILES = 50000
# The opening of an act's text kept in its row, enough to compare a listing excerpt.
LEAD = 1000
_FOLDER_FILE = re.compile(rb'(\d{4}-\d{2}-\d{2})-(DO[123]E?)\.zip')
_BLOCKS = {'p', 'br', 'div', 'tr', 'li', 'h1', 'h2', 'h3', 'h4', 'table'}


class LoginFailed(ValueError):
    """INLABS did not open a session with the configured account."""


@dataclass(frozen=True)
class Act:
    id_materia: str
    section: str
    edition: str
    pages: tuple
    art_type: str
    issuer: str
    heading: str
    text: str
    parts: tuple


class _Plain(HTMLParser):
    """The text of the HTML inside an XML Texto element, one line per block."""

    def __init__(self, markup):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.feed(markup)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.parts.append('\n' if tag in _BLOCKS else ' ')

    def handle_endtag(self, tag):
        if tag in _BLOCKS:
            self.parts.append('\n')

    def handle_data(self, data):
        self.parts.append(data)

    def text(self):
        lines = (' '.join(line.split()) for line in ''.join(self.parts).splitlines())
        return '\n'.join(line for line in lines if line)


def plain(markup):
    """Plain text of one XML text field, which carries escaped HTML."""
    return _Plain(markup or '').text()


def credentials(path):
    lines = Path(path).read_text().splitlines()
    if len(lines) < 2 or '@' not in lines[0] or not lines[1]:
        raise LoginFailed('INLABS credentials file must hold the e-mail and the password on two lines')
    return lines[0].strip(), lines[1]


class Session:
    """One logged-in INLABS session. The password and the session cookie are never logged or stored."""

    def __init__(self, account, *, send=request, seconds=60):
        email, password = account
        self.send = send
        response = send(BASE + 'logar.php', 'POST', urlencode({'email': email, 'password': password}).encode(),
                        {**ORIGIN, 'content-type': 'application/x-www-form-urlencoded'}, MIB,
                        time.monotonic() + seconds, contexts={}, session_cookie=COOKIE + '=')
        value = response.headers.get('set-cookie', '').split(';', 1)[0]
        if response.status not in (200, 302) or not value.startswith(COOKIE + '=') or value == COOKIE + '=':
            raise LoginFailed(f'INLABS login returned HTTP {response.status} without a session')
        self.cookie = value

    def get(self, query, limit, seconds):
        url = BASE + 'index.php?' + urlencode(query)
        response = self.send(url, 'GET', None, {**ORIGIN, 'cookie': self.cookie}, limit,
                             time.monotonic() + seconds, contexts={})
        return url, response

    def folder(self, day):
        """The sections INLABS lists for one day; empty while the day is not published."""
        _, response = self.get({'p': day.isoformat()}, MIB, 60)
        if response.status != 200:
            raise SourceFailure(f'INLABS folder HTTP {response.status}')
        listed = {section.decode() for found, section in _FOLDER_FILE.findall(response.raw)
                  if found.decode() == day.isoformat()}
        return [section for section in SECTIONS if section in listed]

    def section(self, day, section):
        url, response = self.get({'p': day.isoformat(), 'dl': f'{day.isoformat()}-{section}.zip'}, MAX_ZIP, 300)
        receipt = {'url': url, 'status': response.status, 'bytes': len(response.raw),
                   'sha256': digest(response.raw), 'retrieved_at': datetime.now(timezone.utc).isoformat()}
        if response.status != 200 or not response.raw.startswith(b'PK'):
            raise SourceFailure(f'INLABS answered HTTP {response.status} with {len(response.raw)} bytes, not a ZIP')
        return response.raw, receipt


def _part(name, data, day):
    article = ET.fromstring(data).find('.//article')
    if article is None:
        raise ValueError('no article element')
    attrs = article.attrib
    pages = attrs.get('numberPage', '')
    if (not re.fullmatch(r'[0-9]{1,20}', attrs.get('idMateria', '')) or not re.fullmatch(r'[0-9]{1,5}', pages)
            or not attrs.get('editionNumber') or attrs.get('pubDate') != day.strftime('%d/%m/%Y')):
        raise ValueError('missing or mismatched idMateria, numberPage, editionNumber or pubDate')
    body = article.find('body')
    field = (lambda tag: plain(body.findtext(tag))) if body is not None else (lambda tag: '')
    return {'file': name, 'sha256': digest(data), 'id_materia': attrs['idMateria'], 'page': int(pages),
            'edition': attrs['editionNumber'], 'art_type': attrs.get('artType', ''),
            'issuer': attrs.get('artCategory', ''), 'heading': field('Identifica'), 'text': field('Texto')}


def parse(raw, day, section):
    """Return the acts of one section ZIP, each with its parts joined in page order, and the unparsed files."""
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        infos = [info for info in archive.infolist() if info.filename.endswith('.xml')]
        if len(infos) > MAX_FILES or sum(info.file_size for info in infos) > MAX_UNPACKED:
            raise ValueError('INLABS section exceeds its unpacked bounds')
        parts, unparsed = [], []
        for info in infos:
            if info.file_size > MAX_XML:
                unparsed.append({'file': info.filename, 'reason': 'xml file too large'})
                continue
            try:
                parts.append(_part(info.filename, archive.read(info), day))
            except (ET.ParseError, ValueError) as error:
                unparsed.append({'file': info.filename, 'reason': str(error)[:200]})
    groups = {}
    for part in parts:
        groups.setdefault(part['id_materia'], []).append(part)
    acts = []
    for identity, group in sorted(groups.items()):
        group.sort(key=lambda part: (part['page'], part['file']))
        first = group[0]
        if len({(part['edition'], part['art_type']) for part in group}) != 1:
            unparsed.append({'file': first['file'], 'reason': f'parts of idMateria {identity} disagree'})
            continue
        acts.append(Act(identity, section, first['edition'], tuple(sorted({part['page'] for part in group})),
                        first['art_type'], first['issuer'], first['heading'],
                        '\n'.join(part['text'] for part in group if part['text']),
                        tuple({'file': part['file'], 'sha256': part['sha256'], 'page': part['page']}
                              for part in group)))
    return acts, unparsed


def due_days(now, stored, window):
    """Days to read, newest first: within the window, not complete, and today only after 10:00 Brasília."""
    local = now.astimezone(BRASILIA)
    first = local.date() if local.time() >= AVAILABLE_FROM else local.date() - timedelta(days=1)
    return [first - timedelta(days=offset) for offset in range(window)
            if stored.get(first - timedelta(days=offset)) != 'complete']


def day_states(connection, days):
    boundary(connection)
    rows = connection.execute('SELECT publication_day, state FROM public.dentro_iaia_inlabs_day '
                              'WHERE publication_day = ANY(%s)', (list(days),)).fetchall()
    return dict(rows)


def stored_sections(connection, day):
    boundary(connection)
    return {row[0] for row in connection.execute(
        "SELECT section FROM public.dentro_iaia_inlabs_section WHERE publication_day=%s AND state='stored'",
        (day,)).fetchall()}


def record_day(connection, day, state, sections, reason=None):
    boundary(connection)
    with connection.transaction():
        connection.execute('''INSERT INTO public.dentro_iaia_inlabs_day (publication_day, state, sections, reason)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (publication_day) DO UPDATE SET state=EXCLUDED.state, sections=EXCLUDED.sections,
                reason=EXCLUDED.reason, attempts=dentro_iaia_inlabs_day.attempts + 1, checked_at=clock_timestamp()
            WHERE dentro_iaia_inlabs_day.state <> 'complete' ''', (day, state, list(sections), reason))


def _ensure_day(connection, day):
    # A section is recorded while its day is being read; the day's final state is written after all sections.
    connection.execute('''INSERT INTO public.dentro_iaia_inlabs_day (publication_day, state)
        VALUES (%s, 'incomplete') ON CONFLICT (publication_day) DO NOTHING''', (day,))


def record_failure(connection, day, section, reason):
    boundary(connection)
    with connection.transaction():
        _ensure_day(connection, day)
        connection.execute('''INSERT INTO public.dentro_iaia_inlabs_section (publication_day, section, state, reason)
            VALUES (%s, %s, 'failed', %s)
            ON CONFLICT (publication_day, section) DO UPDATE SET attempts=dentro_iaia_inlabs_section.attempts + 1,
                reason=EXCLUDED.reason, checked_at=clock_timestamp()
            WHERE dentro_iaia_inlabs_section.state = 'failed' ''', (day, section, reason[:240]))


def record_section(connection, bodies, day, section, raw, receipt, acts, unparsed):
    """Store the ZIP and each act's text by digest, then record the section and its acts in one transaction."""
    zip_digest = retain(bodies, raw)
    texts = [retain(bodies, act.text.encode()) for act in acts]
    boundary(connection)
    with connection.transaction():
        _ensure_day(connection, day)
        stored = connection.execute('''INSERT INTO public.dentro_iaia_inlabs_section
                (publication_day, section, state, zip_digest, act_count, unparsed, receipt)
            VALUES (%s, %s, 'stored', %s, %s, %s, %s)
            ON CONFLICT (publication_day, section) DO UPDATE SET state='stored', zip_digest=EXCLUDED.zip_digest,
                act_count=EXCLUDED.act_count, unparsed=EXCLUDED.unparsed, receipt=EXCLUDED.receipt, reason=NULL,
                attempts=dentro_iaia_inlabs_section.attempts + 1, checked_at=clock_timestamp()
            WHERE dentro_iaia_inlabs_section.state = 'failed'
            RETURNING 1''', (day, section, zip_digest, len(acts), Jsonb(unparsed[:200]), Jsonb(receipt))).fetchone()
        if stored is None:
            return 'already_stored'
        for act, text_digest in zip(acts, texts):
            connection.execute('''INSERT INTO public.dentro_iaia_inlabs_act (publication_day, section, id_materia,
                    edition, pages, art_type, issuer, heading, text_digest, word_count, parts, lead)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)''',
                (day, section, act.id_materia, act.edition, list(act.pages), act.art_type[:240] or None,
                 act.issuer[:2000] or None, act.heading[:4000] or None, text_digest, len(act.text.split()),
                 Jsonb(list(act.parts)), ' '.join(act.text.split())[:LEAD] or None))
    return 'stored'


def read_day(connection, session, bodies, day, today, pause=1.0):
    """Read one day's folder and every listed section not stored yet; return what happened."""
    try:
        listed = session.folder(day)
    except SourceFailure as error:
        record_day(connection, day, 'awaiting', [], str(error)[:240])
        return {'day': str(day), 'state': 'folder_failed', 'reason': str(error)[:240]}
    if not listed:
        record_day(connection, day, 'awaiting', [], 'INLABS lists no section yet')
        return {'day': str(day), 'state': 'awaiting'}
    done, outcomes = stored_sections(connection, day), {}
    for section in listed:
        if section in done:
            continue
        try:
            raw, receipt = session.section(day, section)
            acts, unparsed = parse(raw, day, section)
            outcomes[section] = record_section(connection, bodies, day, section, raw, receipt, acts, unparsed)
            if outcomes[section] == 'stored':
                done.add(section)
        except (SourceFailure, ValueError, zipfile.BadZipFile) as error:
            record_failure(connection, day, section, f'{type(error).__name__}: {error}')
            outcomes[section] = 'failed'
        time.sleep(pause)
    # Extra editions can appear later in the day, so only a past day can be complete.
    complete = day < today and set(listed) <= done
    record_day(connection, day, 'complete' if complete else 'incomplete', listed)
    return {'day': str(day), 'state': 'complete' if complete else 'incomplete', 'sections': outcomes}


def run_once(connection, account, bodies, window, *, now=None, send=request, pause=1.0):
    now = now or datetime.now(timezone.utc)
    window_days = due_days(now, {}, window)
    days = due_days(now, day_states(connection, window_days), window)
    read = []
    if days:
        session = Session(account, send=send)
        today = now.astimezone(BRASILIA).date()
        read = [read_day(connection, session, bodies, day, today, pause) for day in days]
    # Listing rows can arrive after INLABS's day is complete, so every day in the window is linked again.
    links, listed = {}, {}
    for day in window_days:
        counts = link_day(connection, day)
        if counts:
            links[str(day)] = counts
        written = inlabs_listing.record(connection, bodies, day)
        if written is not None:
            listed[str(day)] = written
    return {'state': 'read' if read else 'idle', 'days': read, 'links': links, 'listings': listed}


def main(argv=None):
    """Read INLABS days once, or every --interval seconds."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['run'])
    parser.add_argument('--work', required=True, type=Path)
    parser.add_argument('--credentials', required=True, type=Path)
    parser.add_argument('--days', type=int, default=7, help='how many recent days to keep reading (max 120)')
    parser.add_argument('--interval', type=int, help='seconds between runs; omit to run once')
    args = parser.parse_args(argv)
    if not 1 <= args.days <= 120 or (args.interval is not None and args.interval < 300):
        parser.error('--days must be 1..120 and --interval at least 300 seconds')
    bodies = args.work / 'bodies'
    bodies.mkdir(parents=True, exist_ok=True)
    while True:
        try:
            with connect() as connection:
                result = run_once(connection, credentials(args.credentials), bodies, args.days)
        except LoginFailed as error:
            result = {'state': 'login_failed', 'reason': str(error)}
        except (SourceFailure, OSError) as error:
            result = {'state': 'worker_error', 'error': type(error).__name__, 'reason': str(error)[:240]}
        print(json.dumps(result, sort_keys=True), flush=True)
        if args.interval is None:
            return 0 if result['state'] in ('idle', 'read') else 1
        time.sleep(args.interval)


if __name__ == '__main__':
    sys.exit(main())
