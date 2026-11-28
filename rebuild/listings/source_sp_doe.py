"""Read São Paulo's official Caderno Municípios summary and original acts."""

from dataclasses import dataclass
from datetime import date, datetime
import json
import re

from rebuild.blind.handoff_html import ListingHTML
from rebuild.core.text import normalized
from rebuild.listings.range_http import retain


ROOT = 'https://www.doe.sp.gov.br/sumario'
PUBLIC = 'https://www.doe.sp.gov.br/'
API = 'https://do-api-web-search.doe.sp.gov.br'
JOURNAL = 'd65936d7-1ca8-4267-934e-1dea132fa237'
SECTION = 'b3477daf-479d-4f3d-7d60-08db6b94d2bf'
QUALIFICATION = 'sp_doe_municipal_dated_issuer_original'
PROTOCOL = 'sp-doe-municipal-daily'
MAX_WITNESS_AGE = 90
_UUID = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')
_SLUG = re.compile(r'municipios/[a-z0-9]+(?:-[a-z0-9]+)*/[a-z0-9][a-z0-9-]{0,511}')
_BRANCHES = {'executive': 'prefeitura municipal de ', 'legislative': 'camara municipal de '}


@dataclass(frozen=True)
class Act:
    """Bind a dated summary row to the exact original and issuer labels."""

    day: str
    city: str
    issuer: str
    city_id: str
    issuer_id: str
    id: str
    slug: str
    title: str
    excerpt: str
    direct_issuer: bool

    @property
    def branch(self):
        """Infer power only from a full regulated issuer label and matching city."""
        if not self.direct_issuer:
            return None
        return next((branch for branch, prefix in _BRANCHES.items()
                     if normalized(self.issuer) == prefix + normalized(self.city)), None)

    @property
    def url(self):
        """Resolve the original document endpoint used by the public reader."""
        return API + '/v2/publications/' + self.id


def listing_url(day):
    """Construct the official public frontend query for one municipal edition date."""
    if type(day) is not date:
        raise ValueError('DOESP requires a publication date')
    return f'{API}/v2/summary/list?Date={day}&JournalId={JOURNAL}&SectionId={SECTION}'


def verify_root(response):
    """Require the official Diário summary before replaying its provider requests."""
    if (response.url != ROOT or response.status != 200
            or 'Diário Oficial do Estado de São Paulo'.encode() not in response.raw):
        raise ValueError('DOESP official frontend unverified')


def _data(response, url):
    media = response.headers.get('content-type', '')
    if (response.url != url or response.status != 200 or not response.raw
            or media.split(';', 1)[0].strip().lower() != 'application/json'):
        raise ValueError('DOESP official JSON response unavailable')
    data = json.loads(response.raw)
    if not isinstance(data, dict):
        raise ValueError('DOESP expected a JSON object')
    return data


def _act(row, stamp):
    if not isinstance(row, dict) or row.get('isLegacy') is not False:
        raise ValueError('DOESP summary uses an unverified publication format')
    if (any(not isinstance(row.get(k), str) or not _UUID.fullmatch(row[k])
            for k in ('id', 'secondLevelSectionId', 'thirdLevelSectionId'))
            or any(not isinstance(row.get(k), str) for k in ('date', 'slug', 'hierarchy', 'title'))
            or not isinstance(row.get('excerpt', ''), str)
            or not _SLUG.fullmatch(row['slug']) or not row['title'].strip()
            or not row['date'].startswith(stamp + 'T') or datetime.fromisoformat(row['date']).date().isoformat() != stamp):
        raise ValueError('DOESP summary publication identity or date is unverified')
    hierarchy = row['hierarchy'].split(' > ')
    if not 4 <= len(hierarchy) <= 6 or hierarchy[:2] != ['Municípios', 'Atos Municipais'] or not all(hierarchy):
        raise ValueError('DOESP municipal publication hierarchy is unverified')
    return Act(stamp, hierarchy[2], hierarchy[3], row['secondLevelSectionId'], row['thirdLevelSectionId'],
               row['id'], row['slug'], row['title'], row.get('excerpt', ''), len(hierarchy) == 4)


def listing(day, response):
    """Validate the complete list returned by the public date-and-section query."""
    data = _data(response, listing_url(day))
    rows, pages, size = data.get('publications'), data.get('pages'), data.get('pageSize')
    # The public frontend fetches the full array and paginates it locally.
    if (not isinstance(rows, list) or type(size) is not int or not 1 <= size <= 100
            or type(pages) is not int or pages != (len(rows) + size - 1) // size):
        raise ValueError('DOESP summary coverage incomplete or unverified')
    acts = [_act(row, day.isoformat()) for row in rows]
    if len({row.id for row in acts}) != len(acts):
        raise ValueError('DOESP summary has duplicate publication identities')
    return acts


def original(act, response):
    """Check the original's date and full issuer hierarchy independently of the summary."""
    data = _data(response, act.url)
    expected = {'id': act.id, 'journal': 'Municípios', 'journalId': JOURNAL, 'firstLevelSectionId': SECTION,
                'firstLevelSectionName': 'Atos Municipais', 'sectionId': act.issuer_id, 'section': act.issuer,
                'secondLevelSectionId': act.city_id, 'secondLevelSectionName': act.city,
                'slug': act.slug, 'date': act.day}
    if (any(data.get(key) != value for key, value in expected.items())
            or not isinstance(data.get('authCode'), str)
            or not re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]{1,12}){6,15}', data['authCode'])
            or not isinstance(data.get('title'), str) or normalized(data['title']) != normalized(act.title)
            or not isinstance(data.get('content'), str) or not data['content'].strip()):
        raise ValueError('DOESP original date, issuer or publication identity is unverified')
    page = ListingHTML('<div>' + data['content'] + '</div>')
    text = ' '.join(' '.join(page.nodes[0]['text']).split())
    if not text:
        raise ValueError('DOESP original has no visible body text')
    return data['authCode'], text


def proof(act, scope, response, summary, bodies):
    """Retain verified official source bytes and their registry binding to one scope."""
    auth_code, _ = original(act, response)
    branch = act.branch
    if branch is None or not re.fullmatch(rf'municipal:{branch}:35:35[0-9]{{5}}', scope):
        raise ValueError('DOESP original does not establish the requested power')
    if summary.url != listing_url(date.fromisoformat(act.day)) or summary.status != 200:
        raise ValueError('DOESP original summary date is unverified')
    return {'root': ROOT, 'verification': QUALIFICATION, 'scope': scope, 'branch': branch,
            'authority': act.issuer, 'city': act.city, 'edition_day': act.day, 'activity_id': act.id,
            'issuer_id': act.issuer_id, 'original_url': act.url, 'original_sha256': retain(bodies, response.raw),
            'public_url': PUBLIC + act.slug, 'auth_code': auth_code, 'original_title': act.title,
            'listing_url': summary.url, 'listing_sha256': retain(bodies, summary.raw)}
