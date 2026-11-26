"""Verify dated journal sections and their official publication originals in the São Paulo DOE."""
from dataclasses import dataclass
from datetime import date, datetime
from html.parser import HTMLParser
import re

from rebuild.blind.handoff_html import normalized
from rebuild.listings import source_sp_doe as doe


CHAPTER = 'Executivo'
SCOPE = 'state:executive:35:-'
PROTOCOL = 'sp-doe-executive-chapter'
QUALIFICATION = 'sp_doe_state_dated_chapter_original'
ORIGINAL_LIMIT = 8 * 1024 * 1024
_PUBLIC = re.compile(r'executivo/[a-z0-9-]{1,240}/[a-z0-9-]{1,512}')
_RECRUITMENT = re.compile(r'\b(?:concursos?(?: publicos?)?|empregos? publicos?|provimento de cargos?)\b')
_OPENING = re.compile(r'\b(?:abertura|inscricoes abertas|abertas as inscricoes|torna publica a realizacao)\b')


def journals_url(day):
    """Build the dated journal discovery query used by the official summary."""
    if type(day) is not date:
        raise ValueError('DOESP chapter needs an edition date')
    return f'{doe.API}/v2/journals?date={day}'


def _items(url, response):
    data = doe._data(response, url)
    items = data.get('items')
    if (not isinstance(items, list) or type(data.get('count')) is not int or len(items) != data['count']
            or not all(isinstance(x, dict) and doe._UUID.fullmatch(str(x.get('id', '')))
                       and isinstance(x.get('name'), str) and x['name'].strip() for x in items)
            or len({x['id'] for x in items}) != len(items)):
        raise ValueError('Incomplete DOESP journal or section directory')
    return items


def journal(day, response):
    """Select the official Executive journal ID advertised for this date."""
    matches = [x for x in _items(journals_url(day), response) if normalized(x['name']) == normalized(CHAPTER)]
    if len(matches) > 1:
        raise ValueError('Ambiguous Executive chapter identity')
    return matches[0]['id'] if matches else None


def sections_url(day, journal_id):
    """Build the dated official journal-to-section edge."""
    return f'{doe.API}/v2/sections?journalId={journal_id}&date={day}'


def sections(day, journal_id, response):
    """Read every section of the selected Executive edition."""
    items = _items(sections_url(day, journal_id), response)
    if not items or any(x.get('journalId') != journal_id for x in items):
        raise ValueError('Missing or cross-journal Executive sections')
    return {x['id']: x['name'] for x in items}


def summary_url(day, journal_id, section_id):
    """Build the full summary query for one discovered section."""
    return f'{doe.API}/v2/summary/list?Date={day}&JournalId={journal_id}&SectionId={section_id}'


@dataclass(frozen=True)
class Article:
    """Retain subordinate issuer identity separately from the supervising department."""
    day: date
    journal_id: str
    section_id: str
    layers: tuple
    issuer_parent: str
    third_id: str | None
    id: str
    slug: str
    title: str
    excerpt: str

    @property
    def url(self):
        return f'{doe.API}/v2/publications/{self.id}'

    @property
    def priority(self):
        text = normalized(self.title + ' ' + self.excerpt)
        if _RECRUITMENT.search(text):
            return 0 if _OPENING.search(text) else 1
        return 2


def _article(day, journal_id, section_id, section, row):
    if not isinstance(row, dict) or row.get('isLegacy') is not False:
        raise ValueError('Unqualified DOESP original format')
    layers = tuple(s.strip() for s in str(row.get('hierarchy', '')).split(' > '))
    if (not 3 <= len(layers) <= 18 or layers[:2] != (CHAPTER, section) or not all(layers)
            or any(not doe._UUID.fullmatch(str(row.get(k, ''))) for k in ('id', 'secondLevelSectionId'))
            or len(layers) > 3 and not doe._UUID.fullmatch(str(row.get('thirdLevelSectionId', '')))
            or not _PUBLIC.fullmatch(str(row.get('slug', ''))) or not isinstance(row.get('title'), str)
            or not row['title'].strip() or not isinstance(row.get('excerpt', ''), str)
            or datetime.fromisoformat(str(row.get('date', ''))).date() != day):
        raise ValueError('DOESP dated Executive summary identity is unverified')
    return Article(day, journal_id, section_id, layers, row['secondLevelSectionId'], row.get('thirdLevelSectionId'),
                   row['id'], row['slug'], row['title'], row.get('excerpt', ''))


def listing(day, journal_id, section_id, section, response):
    """Reject incomplete summaries before selecting originals by textual evidence."""
    data = doe._data(response, summary_url(day, journal_id, section_id))
    rows, size, pages = data.get('publications'), data.get('pageSize'), data.get('pages')
    if (not isinstance(rows, list) or type(size) is not int or not 1 <= size <= 100 or type(pages) is not int
            or pages != (len(rows) + size - 1) // size):
        raise ValueError('Incomplete Executive section pagination')
    articles = [_article(day, journal_id, section_id, section, row) for row in rows]
    if len({act.id for act in articles}) != len(articles):
        raise ValueError('Repeated Executive publication identity')
    return articles


class _ArticleText(HTMLParser):
    # State editais can exceed 3 MiB, much of it formatting or embedded images.
    # Only visible text is needed; retaining a DOM multiplies memory for long tables.
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.hidden += 1

    def handle_endtag(self, tag):
        if self.hidden and tag in ('script', 'style'):
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def original(act, response):
    """Require agreement on date, article, chapter, section and actual subordinate publisher."""
    data = doe._data(response, act.url)
    expected = {'id': act.id, 'slug': act.slug, 'date': act.day.isoformat(), 'journalId': act.journal_id,
                'journal': CHAPTER, 'firstLevelSectionId': act.section_id, 'firstLevelSectionName': act.layers[1],
                'secondLevelSectionId': act.issuer_parent, 'secondLevelSectionName': act.layers[2],
                'section': act.layers[-1], 'title': act.title}
    if (any(not isinstance(data.get(k), str) or data[k].strip() != value.strip() for k, value in expected.items())
            or not doe._UUID.fullmatch(str(data.get('sectionId', '')))
            or len(act.layers) <= 4 and data['sectionId'] != (act.third_id or act.issuer_parent)
            or not re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]{1,12}){6,15}', str(data.get('authCode', '')))
            or not isinstance(data.get('content'), str) or len(response.raw) > ORIGINAL_LIMIT):
        raise ValueError('Executive original differs from its dated issuer or article')
    page = _ArticleText()
    page.feed(data['content'])
    page.close()
    text = ' '.join(' '.join(page.parts).split())
    if not text:
        raise ValueError('DOESP original has no visible text')
    return data, text
