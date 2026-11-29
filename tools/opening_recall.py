"""Check which independently verified openings a candidate can see in the public catalog."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import urlencode
from urllib.request import urlopen


CONTROL_FIELDS = ('id', 'level', 'issuer', 'power', 'edital', 'original_url', 'published_on', 'deadline')
LEVEL_FIELDS = {'municipal': ('ibge', 'municipality'), 'state': ('uf',), 'federal': ()}
# The coverage map groups ministério público, defensoria and tribunais de contas as "independent".
POWERS = {'executivo': 'executive', 'legislativo': 'legislative', 'judiciario': 'judiciary',
          'ministerio_publico': 'independent', 'defensoria': 'independent', 'tribunal_contas': 'independent',
          'autonomo': 'independent'}
UF_CODES = {'RO': '11', 'AC': '12', 'AM': '13', 'RR': '14', 'PA': '15', 'AP': '16', 'TO': '17', 'MA': '21',
            'PI': '22', 'CE': '23', 'RN': '24', 'PB': '25', 'PE': '26', 'AL': '27', 'SE': '28', 'BA': '29',
            'MG': '31', 'ES': '32', 'RJ': '33', 'SP': '35', 'PR': '41', 'SC': '42', 'RS': '43', 'MS': '50',
            'MT': '51', 'GO': '52', 'DF': '53'}
STOPWORDS = {'de', 'da', 'do', 'das', 'dos', 'e', 'estado', 'municipal', 'municipio', 'publica', 'publico'}
MIN_ISSUER_OVERLAP = 0.6
# Map status names are the public coverage map's; anything past "checked" needs iaia traces.
LOSS_BY_ROUTE = {'missing': 'route', 'registered': 'route_not_enrolled', 'enrolled': 'route_not_checked',
                 'checked': 'after_route_check'}
PAGE_LIMIT = 100
PAGE_BUDGET = 50


def _plain(text):
    return unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode().lower()


def edital_key(identifier):
    """Reduce '01/2026', '1/2026 - 2ª retificação' and '001/2026' to the same (number, year)."""
    found = re.match(r'\s*0*(\d+(?:\.\d+)*)\s*/\s*(\d{4})', identifier)
    return (found.group(1), found.group(2)) if found else None


def load_controls(reference):
    """Collect every control row from the reference's list sections, keeping the section name."""
    controls = []
    for section, rows in reference.items():
        if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) and 'deadline' in r for r in rows):
            continue
        for row in rows:
            if row.get('eligible') is False:
                continue
            if row.get('level') not in LEVEL_FIELDS:
                raise ValueError(f'Control {row.get("id")} has unknown level {row.get("level")}')
            required = CONTROL_FIELDS + LEVEL_FIELDS[row['level']]
            missing = [f for f in required if not isinstance(row.get(f), str) or not row[f]]
            if missing:
                raise ValueError(f'Control {row.get("id")} lacks {missing}')
            controls.append({**row, 'section': section})
    if not controls:
        raise ValueError('Reference contains no opening controls')
    if len({c['id'] for c in controls}) != len(controls):
        raise ValueError('Repeated control id')
    return controls


def _tokens(text):
    return {w for w in re.findall(r'[a-z0-9]+', _plain(text)) if w not in STOPWORDS and len(w) > 1}


def _same_issuer(control, institution):
    if control['level'] == 'municipal':
        return _plain(control['municipality']) in _plain(institution)
    wanted = _tokens(control['issuer'])
    return len(wanted & _tokens(institution)) >= MIN_ISSUER_OVERLAP * len(wanted)


def _matches(control, item):
    if any(a['source_url'] == control['original_url'] for a in item['acts']):
        return True
    wanted = edital_key(control['edital'])
    return (_same_issuer(control, item['institution']) and
            any(a['kind'] == 'edital' and edital_key(a['identifier']) == wanted for a in item['acts']))


def scope_of(control):
    """Build the coverage-map scope id the control belongs to."""
    power = POWERS.get(control['power'], control['power'])
    if control['level'] == 'municipal':
        return f"municipal:{power}:{control['ibge'][:2]}:{control['ibge']}"
    if control['level'] == 'state':
        return f"state:{power}:{UF_CODES[control['uf']]}:-"
    return f'federal:{power}:-:-'


def evaluate(controls, items, coverage_rows, as_of):
    """Classify each control as visible or missed and attribute misses to the coverage-map stage."""
    route = {row[0]: row[3] for row in coverage_rows}
    cases = []
    for control in controls:
        scope = scope_of(control)
        hits = [i for i in items if _matches(control, i)]
        status = route.get(scope, 'unknown')
        cases.append({
            'id': control['id'], 'section': control['section'], 'level': control['level'], 'scope': scope,
            'published_on': control['published_on'], 'deadline': control['deadline'],
            'open_at_measurement': datetime.fromisoformat(control['deadline']) > as_of,
            'visible': bool(hits), 'contest_ids': sorted(i['contest_id'] for i in hits),
            'lanes': sorted({i['match'] for i in hits}), 'route_status': status,
            'loss_stage': None if hits else LOSS_BY_ROUTE.get(status, 'unknown')})
    open_cases = [c for c in cases if c['open_at_measurement']]
    return {'as_of': as_of.isoformat(), 'controls': len(cases),
            'open_controls': len(open_cases), 'visible_while_open': sum(c['visible'] for c in open_cases),
            'duplicates': [c['id'] for c in cases if len(c['contest_ids']) > 1],
            'misses_by_loss_stage': dict(Counter(c['loss_stage'] for c in open_cases if not c['visible'])),
            'open_by_level': {level: {'open': sum(c['level'] == level for c in open_cases),
                                      'visible': sum(c['level'] == level and c['visible'] for c in open_cases)}
                              for level in sorted({c['level'] for c in open_cases})},
            'cases': cases}


def _fetch_json(url):
    with urlopen(url, timeout=20) as response:
        raw = response.read(16 * 1024 * 1024 + 1)
    if len(raw) > 16 * 1024 * 1024:
        raise ValueError(f'Response too large: {url}')
    return raw, json.loads(raw)


def capture(base):
    """Read every current and historical catalog page plus the coverage map, recording hashes."""
    items, pages = [], []
    for history in (0, 1):
        query = {'abrangencia': 'brasil', 'area': 'todas', 'history': history, 'limit': PAGE_LIMIT}
        for _ in range(PAGE_BUDGET):
            url = base.rstrip('/') + '/api/catalog/concursos?' + urlencode(query)
            raw, page = _fetch_json(url)
            items.extend(page['items'])
            pages.append({'url': url, 'sha256': sha256(raw).hexdigest(), 'contests': len(page['items'])})
            if not page['next_cursor']:
                break
            query['after'] = page['next_cursor']
        else:
            raise ValueError('Catalog pagination exceeded its page budget')
    raw, coverage = _fetch_json(base.rstrip('/') + '/cobertura.json')
    pages.append({'url': base.rstrip('/') + '/cobertura.json', 'sha256': sha256(raw).hexdigest()})
    return items, coverage['rows'], pages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference', type=Path, required=True)
    parser.add_argument('--base', default='http://localhost:18129')
    args = parser.parse_args()
    raw = args.reference.read_bytes()
    controls = load_controls(json.loads(raw))
    as_of = datetime.now(timezone.utc)
    items, coverage_rows, pages = capture(args.base)
    result = evaluate(controls, items, coverage_rows, as_of)
    result.update(reference_sha256=sha256(raw).hexdigest(), captured=pages,
                  evidence_kind='public API only; not cross-checked against signed receiver revisions')
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
