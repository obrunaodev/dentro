"""Convert qualified publisher and institution results into acquisition checkpoints."""
from rebuild.blind.handoff_html import normalized
from rebuild.listings import source_clic_index, source_sinj_archive
from rebuild.listings.range_content import PUBLICATION
from rebuild.listings.range_http import MAX_RESPONSE, retain


def scan_sinj(root, day, fetch, profile, deadline):
    """Keep edition provenance and page leads for exact-date act verification."""
    result = {'editions': [], 'publications': [], 'gaps': []}

    def request(url, _deadline):
        return fetch(url, parent=None if url == root else root, limit=MAX_RESPONSE)

    config = {'url': root, 'journal': profile['journal'], 'masthead': profile['masthead'],
              'regular_filename': profile.get('regular_filename')}
    try:
        for proof,pages in source_sinj_archive.scan(config,fetch.directory,deadline,request,(day,day)):
            text_hash = retain(fetch.directory,'\f'.join(pages).encode())
            result['editions'].append({**proof,'page_text_sha256':text_hash,'pages':len(pages)})
            for page,text in enumerate(pages,1):
                source = {'url':proof['edition_url'],'date':day.isoformat(),'page':page}
                if not text.strip():
                    result['gaps'].append({**source,'reason':'native_pdf_text_missing'})
                elif PUBLICATION.search(normalized(text)):
                    result['publications'].append({**source,'kind':'page_lead','pdf_sha256':proof['edition_sha256'],
                                                   'page_text_sha256':text_hash})
    except (KeyError, OSError, ValueError) as error:
        result['gaps'].append({'url':root,'reason':str(error)[:240]})
    return result


def scan_clic(root, fetch, profile, deadline):
    """Preserve organizer and opening referrals without inventing publication dates."""
    def request(url, _deadline):
        return fetch(url,parent=None if url == root else root)

    from rebuild.listings.clic_opening_documents import inspect

    inventory = source_clic_index.scan(root,profile['index_caption'],fetch.directory,deadline,request)
    documents,gaps = inspect(inventory,fetch,profile['opening_hosts'],deadline)
    gaps.append({'url':inventory['index_url'],'reason':'clic_opening_identity_requires_validation'})
    return {'editions': [], 'publications': [], 'gaps':gaps, 'contest_directory':inventory,
            'verified_opening_documents':documents,
            'registry_rows':len(inventory['leads'])}
