"""Accept Qwen route advice only when it cites an exact observed official link."""
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import ListingHTML
from rebuild.blind.handoff_trust import canonical_url
from rebuild.institutions.source import digest
from rebuild.listings.dossier_analysis import model_quote


def advise(proof_url, raw, missing_kind, infer=model_quote):
    """Return one source-linked proposal from an already verified document."""
    if missing_kind not in ('diario','orgao','banca'):
        raise ValueError('Unknown source route kind')
    if canonical_url(proof_url) != proof_url:
        raise ValueError('A canonical official evidence URL is required')
    listing = ListingHTML(raw.decode('utf-8'))
    links = {}
    for node in listing.links:
        label = ' '.join(' '.join(node['text']).split())
        if not label or len(label) > 200:
            continue
        try:
            url = canonical_url(node['attrs']['href'],proof_url)
        except ValueError:
            continue
        if len(url) > 512 or url == proof_url or (missing_kind != 'banca'
                and not urlsplit(url).hostname.endswith(('.gov.br','.leg.br','.jus.br','.mp.br'))):
            continue
        links[f'{label} | {url}'] = url
    excerpt = []
    length = 0
    for line in links:
        length += len(line)+1
        if length > 4800:
            break
        excerpt.append(line)
    if not excerpt:
        return {'status':'unresolved'}
    selection = infer('\n'.join(excerpt), (
        f'Qual linha indica a rota oficial de {missing_kind} para concursos públicos? '
        'Copie uma linha inteira. Se não houver evidência, retorne vazio.'
    ))
    if not isinstance(selection,str) or selection not in excerpt:
        return {'status':'unresolved'}
    return {'status':'proposed','url':links[selection],'reference_url':proof_url,
            'evidence_sha256':digest(raw),'quote':selection}
