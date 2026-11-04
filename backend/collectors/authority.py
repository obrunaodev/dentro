"""Authorize contest publishers through explicit, archived links rather than arbitrary navigation."""
import re
from functools import lru_cache
from urllib.parse import urlsplit, urlencode

from .banks import normalized, public_url
from .namespaces import url_in_namespace

# These platforms publish social content, not official concurso documents.
SOCIAL_HOSTS = ('youtube.com', 'youtu.be', 'instagram.com', 'facebook.com', 'fb.com',
                'twitter.com', 'x.com', 'tiktok.com', 'linkedin.com', 'flickr.com', 't.me', 'whatsapp.com')
ROLES = ('gazette', 'institution', 'organizer', 'document')


def configured_publisher_roots(definition):
    """Build namespace grants from an explicit configured publishing scope."""
    if not isinstance(definition, dict) or not {'role', 'allowed_hosts', 'path_prefix', 'config'} <= definition.keys():
        raise ValueError('Publisher grant requires explicit namespace configuration')
    role = definition['role'] if definition['role'] in ('institution', 'organizer') else 'gazette'
    query = urlencode(definition['config'].get('namespace_query', {}))
    return [('https://' + host + definition['path_prefix'] + ('?' + query if query else ''), role)
            for host in definition['allowed_hosts']]


def source_host(url):
    """Return an eligible publisher host, rejecting social platforms and malformed URLs."""
    if not isinstance(url, str):
        return None
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return None
    if not host or any(host == domain or host.endswith('.' + domain) for domain in SOCIAL_HOSTS):
        return None
    return host.removeprefix('www.')


def publisher_role(url, roots, authorities):
    """Resolve only authorities connected by recorded evidence to the configured publisher."""
    host = source_host(url)
    if host is None:
        return None
    trusted = tuple((root, role) for root, role in roots if source_host(root) and role in ROLES)
    records = tuple((record['url'], record['role'], record['discovered_from']) for record in authorities
        if isinstance(record, dict) and record.get('role') in ROLES
        and isinstance(record.get('evidence'), str) and record['evidence'].strip()
        and isinstance(record.get('url'), str) and isinstance(record.get('discovered_from'), str))
    roles, exact = _publisher_permissions(trusted, records)
    grants = [(root, role) for root, role in roles if url_in_namespace(url, root)]
    if grants:
        # A document edge cannot downgrade a gazette publisher and bypass act isolation.
        return max(grants, key=lambda grant: len(grant[0]))[1]
    return 'document' if url.split('#', 1)[0] in exact else None


def legacy_evidence_role(url, roots, authorities):
    """Read retained legacy evidence using its previous root policy; never authorize acquisition."""
    host = source_host(url)
    if host is None:
        return None
    trusted = {source_host(root): role for root, role in roots if source_host(root) and role in ROLES}
    if host in trusted:
        return trusted[host]
    origins = [(urlsplit(root).scheme + '://' + urlsplit(root).netloc + '/', role) for root, role in roots]
    return publisher_role(url, origins, authorities)


@lru_cache(maxsize=32)
def _publisher_permissions(roots, records):
    # One immutable graph per evidence set; page links must not rebuild the same chain.
    trusted, exact = list(roots), set()
    for _ in range(len(records)):
        changed = False
        for candidate, role, parent in records:
            if not any(url_in_namespace(parent, root) for root, _ in trusted) and parent.split('#', 1)[0] not in exact:
                continue
            candidate_host = source_host(candidate)
            if candidate_host is None or not public_url(candidate):
                continue
            if role == 'document' and candidate.split('#', 1)[0] not in exact:
                exact.add(candidate.split('#', 1)[0]); changed = True
            elif role != 'document' and (candidate, role) not in trusted:
                trusted.append((candidate, role)); changed = True
        if not changed:
            break
    return tuple(trusted), frozenset(exact)


def link_authority(url, parent, label, context, roots, authorities, kind=None):
    """Require an explicit organizer declaration, institution identity, or an official document link."""
    if not public_url(url) or source_host(url) is None:
        return None
    parent_role = publisher_role(parent, roots, authorities)
    if parent_role not in ('gazette', 'institution', 'organizer', 'document'):
        return None
    text = normalized(label)
    institution_name = context.get('institution')
    if institution_name is None:
        institution_name = ''
    if not isinstance(institution_name, str):
        raise ValueError('Invalid institution name')
    institution = normalized(institution_name)
    tokens = {word for word in re.findall(r'[a-z0-9]+', institution)
              if len(word) >= 4 and word not in {'estado', 'municipal', 'federal', 'publica', 'empresa', 'tribunal'}}
    matches = bool(tokens) and (sum(word in text for word in tokens) >= min(2, len(tokens)))
    acronyms = re.findall(r'\b[A-Z]{2,12}(?:[-/][A-Z]{2,12})*\b', institution_name)
    matches = matches or any(re.sub(r'[^a-z0-9]', '', normalized(word)) in source_host(url).split('.') for word in acronyms)
    isolated = bool(context.get('diary_origin', {}).get('act_isolated') or context.get('act_isolated'))
    role = None
    if parent_role != 'gazette' or isolated:
        if re.search(r'\bdiario oficial\b', text):
            role = 'gazette'
        elif re.search(r'\bbanca\b|organizadora|organizador|executora|responsavel pela (?:execucao|organizacao)|'
                     r'(?:execucao|organizacao).{0,100}responsabilidade|executad[oa].{0,60}responsabilidade', text):
            role = 'organizer'
        elif matches and re.search(r'oficial|portal|site|endereco|concurso', text):
            role = 'organizer' if parent_role == 'organizer' else 'institution'
        elif parent_role in ('institution', 'organizer', 'document') and (kind or
                urlsplit(url).path.lower().endswith(('.html', '.htm'))
                and re.search(r'\bedital\b|\bretific\w*\b', text)):
            role = 'document'
    if role is None:
        return None
    return {'url': url, 'role': role, 'discovered_from': parent, 'evidence': label.strip() or url}


def merge_authorities(*groups):
    """Merge recorded authority evidence without multiplying it when discovery resumes."""
    import json
    records = {}
    for group in groups:
        if not isinstance(group, list) or any(not isinstance(record, dict) for record in group):
            raise ValueError('Invalid authority evidence list')
        for record in group:
            identity = json.dumps(record, ensure_ascii=False, sort_keys=True, allow_nan=False)
            records.setdefault(identity, record)
    return list(records.values())


def compact_authority_evidence(value):
    """Preserve every distinct proof while removing exact duplicates from nested snapshots."""
    if not isinstance(value, (dict, list)):
        raise ValueError('Invalid authority evidence snapshot')
    if isinstance(value, list):
        return [compact_authority_evidence(item) if isinstance(item, (dict, list)) else item for item in value]
    return {key: merge_authorities(item) if key == 'source_authorities' else
            compact_authority_evidence(item) if isinstance(item, (dict, list)) else item
            for key, item in value.items()}
