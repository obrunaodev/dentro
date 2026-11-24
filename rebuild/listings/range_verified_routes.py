"""Convert qualified publisher and institution results into acquisition checkpoints."""
from rebuild.listings import source_clic_index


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
