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
EMPTY = re.compile(r'(?:nenhum concurso(?: (?:aberto|encontrado|disponivel))?|'
                   r'(?:nao ha|sem) concursos(?: (?:abertos|disponiveis))?)(?: neste estado)?')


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
        self.seen_sections, self.empty_sections = set(), set()
        self.empty_cell = None
        self.advertised = defaultdict(set)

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
        if self.section in self.states.values():
            self.seen_sections.add(self.section)
            candidate = (attrs.get('data-url') if self.provider == 'pci' and tag == 'div'
                         else attrs.get('href') if self.provider == 'ache' and self.table and tag == 'a' else None)
            if candidate:
                url = urldefrag(candidate).url
                parts = urlsplit(url)
                article = (parts.path.startswith('/noticias/') if self.provider == 'pci'
                           else re.search(r'-\d{4,10}/?$',parts.path))
                if parts.scheme == 'https' and parts.netloc == HOSTS[self.provider] and article:
                    self.advertised[self.section].add(url)
            if ((tag == 'td' and self.table) or (tag in ('div','p') and
                    {'sem-concursos','nenhum-concurso','no-results'}.intersection(classes))):
                self.empty_cell = (self.section, tag, [])

    def handle_data(self, data):
        if self.empty_cell:
            self.empty_cell[2].append(data)
        if self.link and (self.provider == 'pci' or self.editorial):
            self.label += data

    def handle_endtag(self, tag):
        if self.empty_cell and tag == self.empty_cell[1]:
            location, _, parts = self.empty_cell
            if EMPTY.fullmatch(words(' '.join(parts))):
                self.empty_sections.add(location)
            self.empty_cell = None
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
    if not parser.rows and not parser.empty_sections:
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
    counts = Counter(area for lead in leads for area in lead['areas'])
    unread = {area:sum(area not in parser.rows.get(url, {}).get('areas', ()) for url in urls)
              for area,urls in parser.advertised.items()}
    def status(area):
        if area in parser.empty_sections:
            return 'conflicting' if counts[area] or unread.get(area) else 'explicitly_empty'
        if counts[area]:
            return 'partial' if unread.get(area) else 'listed'
        return 'unread' if area in parser.seen_sections else 'section_not_seen'
    return {'source_sha256': sha256(raw).hexdigest(), 'unique_articles': len(leads),
            'headline_counts': dict(Counter(l['headline_screen'] for l in leads)),
            'articles_with_possible_employer': sum(bool(l['possible_catalog_ids']) for l in leads),
            'areas': dict(sorted(counts.items())),
            'unparsed_advertised_links': {area:n for area,n in sorted(unread.items()) if n},
            'section_status': {area:status(area) for area in sorted(set(states.values()))},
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
