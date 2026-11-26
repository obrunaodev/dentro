"""Compare captured national listing indexes with the unfiltered catalog as an independent audit."""
import argparse
from collections import Counter, defaultdict
import gzip
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from unicodedata import normalize
from urllib.parse import urldefrag, urlsplit


MAP = Path(__file__).resolve().parents[1] / 'rebuild/inventory/national-coverage-map.json.gz'
HOSTS = {'pci': 'www.pciconcursos.com.br', 'ache': 'www.acheconcursos.com.br'}
TEMPORARY = re.compile(r'\b(?:processo seletivo(?: simplificado)?|selecao (?:temporaria|simplificada)|temporari[oa]s?|estagi[oa]s?)\b')


def words(value):
    """Normalize accents and punctuation while preserving word boundaries."""
    ascii_text = normalize('NFKD', value.casefold()).encode('ascii', 'ignore').decode()
    return ' '.join(re.findall('[a-z0-9]+', ascii_text))


class Index(HTMLParser):
    def __init__(self, provider, states):
        super().__init__()
        self.provider = provider
        self.states = states
        self.rows = {}
        self.section = self.table = self.card = self.link = None
        self.caption = self.label = ''
        self.editorial = False

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        classes = (attrs.get('class') or '').split()
        if self.provider == 'pci':
            if tag == 'div' and 'ua' in classes:
                self.section = attrs.get('id')
                self.card = None
            elif tag == 'div' and attrs.get('data-url'):
                self.card = attrs.get('data-url')
            elif tag == 'a' and self.card and attrs.get('href') == self.card:
                self.link, self.caption, self.label = self.card, attrs.get('title', ''), ''
                self.card = None
        elif tag == 'h2':
            self.section = self.states.get(attrs.get('id'))
        elif tag == 'table' and 'tbl-conc' in classes:
            self.table = self.section
        elif tag == 'a' and self.table:
            self.link, self.caption, self.label = attrs.get('href'), '', ''
            self.editorial = False
        elif tag == 'span' and self.link and 'titulo' in classes:
            self.editorial = True

    def handle_data(self, data):
        if self.link and (self.provider == 'pci' or self.editorial):
            self.label += data

    def handle_endtag(self, tag):
        if tag == 'a' and self.link:
            if self.provider == 'pci' or self.editorial:
                self._save()
            self.link = None
        elif tag == 'table':
            self.table = None

    def _save(self):
        url = urldefrag(self.link).url
        parts = urlsplit(url)
        location = self.section
        if (location not in self.states.values() or parts.scheme != 'https'
                or parts.netloc != HOSTS[self.provider] or not self.label.strip()):
            return
        if self.provider == 'pci' and not parts.path.startswith('/noticias/'):
            return
        row = self.rows.setdefault(url, {'areas': set(), 'labels': set(), 'titles': set()})
        row['areas'].add(location)
        row['labels'].add(self.label.strip())
        row['titles'].add(self.caption or self.label.strip())


def compare(raw, provider, states, catalog):
    """Flag possible employer matches without declaring any opening verified or missing."""
    if not 0 < len(raw) <= 8 * 1024 * 1024:
        raise ValueError('Invalid index size')
    parser = Index(provider, states)
    parser.feed(raw.decode('utf-8-sig'))
    parser.close()
    if not parser.rows:
        raise ValueError(f'No recognized national listings in {provider}')
    employers = defaultdict(list)
    for row in catalog:
        name = words(row['name'])
        if name:
            employers[name].append(row['id'])
    leads = []
    for url, entry in sorted(parser.rows.items()):
        labels = [f' {words(label)} ' for label in entry['labels'] | entry['titles']]
        candidates = sorted({i for name, ids in employers.items()
                             if any(' ' + name + ' ' in label for label in labels) for i in ids})
        title = ' '.join(sorted(words(t) for t in entry['titles']))
        # One article can cover a permanent opening and a temporary selection together.
        signals = (bool(re.search(r'\bconcursos?\b', title)), bool(TEMPORARY.search(title)))
        screen = {(True, True): 'mixed_language', (False, True): 'selection_language',
                  (True, False): 'concurso_language', (False, False): 'unspecified'}[signals]
        leads.append({'url': url, 'areas': sorted(entry['areas']), 'headline_screen': screen,
                      'possible_catalog_ids': candidates})
    return {'source_sha256': sha256(raw).hexdigest(), 'unique_articles': len(leads),
            'headline_counts': dict(Counter(l['headline_screen'] for l in leads)),
            'articles_with_possible_employer': sum(bool(l['possible_catalog_ids']) for l in leads),
            'areas': dict(sorted(Counter(area for l in leads for area in l['areas']).items())),
            'articles': leads}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in (*HOSTS, 'catalog', 'output'):
        parser.add_argument('--'+key, type=Path, required=True)
    args = parser.parse_args()
    with gzip.open(MAP) as data:
        states = {words(s['name']).replace(' ', '-'): s['uf'] for s in json.load(data)['states']}
    states['federais'] = 'NACIONAL'
    catalog = json.loads(args.catalog.read_bytes())
    if not isinstance(catalog, list) or not catalog or len({r['id'] for r in catalog}) != len(catalog):
        raise ValueError('Expected one latest row per contest, with id and name')
    result = {p: compare(getattr(args, p).read_bytes(), p, states, catalog) for p in HOSTS}
    result['catalog_count'] = len(catalog)
    args.output.write_text(json.dumps(result, ensure_ascii=False, separators=(',', ':')) + '\n')


if __name__ == '__main__':
    main()
