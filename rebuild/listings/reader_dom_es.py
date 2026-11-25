"""Replay municipal originals from the DOM/ES calendar, edition index and act metadata."""

from datetime import date
from time import monotonic

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import canonical, digest
from rebuild.listings import source_dom_es as dom
from rebuild.listings.national_source_leads import INVENTORY, _index
from rebuild.listings.range_content import _pdf_text


def authority(target):
    """Bind the enrolled publisher to its verified IBGE municipality and power."""
    scope = target['root']['scope']
    level, power, uf, code = scope.split(':')
    proof, entity = target['publisher_evidence'], target['profile']['entity']
    town = _index(INVENTORY, INVENTORY.stat().st_mtime_ns)[0].get(code)
    if (level != 'municipal' or power not in ('executive', 'legislative') or not town or town['uf'] != 'ES'
            or not code.startswith(uf) or target['url'] != dom.ROOT or proof.get('root') != dom.ROOT
            or proof.get('verification') != 'dated_municipal_edition_and_original'
            or entity.get('branch') != power or proof.get('branch') != power
            or any(normalized(value or '') != normalized(town['name']) for value in (entity.get('city'), proof.get('city')))):
        raise ValueError('DOM/ES issuer does not match the current municipal enrollment')
    name = 'Câmara Municipal de ' if power == 'legislative' else 'Prefeitura Municipal de '
    return name + town['name']


def reconstruct(payload, item, directory, target):
    """Re-read each retained edge of the official chain and compare the exact original and text."""
    from rebuild.listings.reader_act_evidence import _capture

    issuer = authority(target)
    stamp = date.fromisoformat(payload['day'])
    root, receipts = target['url'], payload['requests']
    calendar = dom._BASE + 'edicoes_from_data/' + stamp.isoformat() + '.json?subtheme=dom'
    parents, _, _ = _capture(receipts, root, directory)
    if None not in parents:
        raise ValueError('DOM/ES official landing page was not captured as the root')
    deadline = monotonic() + 20

    def captured(url, _deadline):
        previous = root if url == calendar else calendar
        if '/publicacoes_ver_info/' in url:
            previous = dom.ORIGIN + '/portal/visualizacoes/view_html_diario/' + url.removesuffix('.json').rsplit('/', 1)[1]
        elif '/publicacoes_ver_conteudo/' in url:
            previous = url.replace('/publicacoes_ver_conteudo/', '/publicacoes_ver_info/') + '.json'
        parents, _, response = _capture(receipts, url, directory)
        if previous not in parents:
            raise ValueError('DOM/ES capture lacks its official referring page')
        return response

    entity = target['profile']['entity']
    matches = [w for w in dom.witnesses(stamp, None, deadline, captured)
               if w['branch'] == entity['branch'] and normalized(w['city']) == normalized(entity['city'])
               and item['url'] == dom._BASE + f"publicacoes_ver_conteudo/{w['act']}/{w['edition']}"]
    if len(matches) != 1:
        raise ValueError('The dated DOM/ES edition does not uniquely list this original for the scoped issuer')
    row = dom.original(matches[0], None, deadline, captured)
    if row['original_sha256'] != item['document_sha256'] or item['kind'] != row['type'] + '_article':
        raise ValueError('DOM/ES original differs from the verified edition')
    raw = (directory / row['original_sha256']).read_bytes()
    text = dom.original_html_text(raw) if row['type'] == 'html' else '\n'.join(_pdf_text(raw, deadline))
    if digest(text.encode()) != item.get('text_sha256'):
        raise ValueError('Retained text differs from the DOM/ES original')
    source = dict(url=row['original_url'], document_digest=row['original_sha256'],
                  proof_id=digest(canonical([target['root']['scope'], row])))
    return issuer, text, source
