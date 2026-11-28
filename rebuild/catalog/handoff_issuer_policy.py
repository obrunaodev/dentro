"""Verify a reviewed institution's profile, gazette name and HTTPS homepage."""
from dataclasses import dataclass
from html import unescape
import re

from rebuild.institutions.normalize import EvidenceHTML, _canonical_profile_uri
from rebuild.institutions.source import MAX_RESPONSE
from rebuild.core.encoding import digest
from rebuild.core.urls import source_url
from rebuild.listings.range_archive import ArchiveHTML


_LABEL = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
_HEADING = re.compile(r'h[1-6]')
_DRUPAL_WEBSITE_FIELD = {'field--name-field-pagina-na-internet', 'field--type-link'}


def _root_host(url, scheme):
    match = (re.fullmatch(rf'{scheme}://({_LABEL}(?:\.{_LABEL})+)/?', url)
             if isinstance(url, str) and len(url)<=264 else None)
    if match is None:
        raise ValueError('A clean issuer DNS homepage is required')
    return source_url(f'https://{match[1]}/').hostname


@dataclass(frozen=True)
class IssuerPolicy:
    """Identify the independently reviewed C1 and gazette issuer sources."""
    institution_id: str
    directory_scope_key: str
    directory_policy_digest: str
    directory_provider: str
    profile_url: str
    profile_sha256: str
    registry_name: str
    site_href: str
    legal_name: str
    notice_acronym: str
    name_proof_sha256: str
    name_source_sha256: str

    def __post_init__(self):
        for value in (self.profile_sha256, self.directory_policy_digest, self.name_proof_sha256,
                      self.name_source_sha256):
            if not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{64}', value):
                raise ValueError('Exact issuer and profile proof digests are required')
        for value in (self.registry_name, self.legal_name):
            if not isinstance(value, str) or not 0 < len(value) <= 400 or not value.isprintable():
                raise ValueError('Bounded printed issuer labels are required')
        for value in (self.directory_scope_key, self.directory_provider, self.notice_acronym):
            if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', value):
                raise ValueError('Invalid reviewed issuer field token')
        source_url(self.profile_url)
        expected = 'institution:' + digest((self.directory_provider+'\0'+self.profile_url).encode())
        if self.institution_id != expected or any(char in self.profile_url for char in '?#\\'):
            raise ValueError('Exact provider-bound profile identity is required')
        if self.name_source_sha256 == self.profile_sha256:
            raise ValueError('An independent legal issuer-name source is required')
        _root_host(self.site_href, 'http')

    def anchor(self):
        """Return the existing C2 directory-anchor nomination."""
        return {'institution': {'institution_id': self.institution_id, 'directory_scope_key': self.directory_scope_key,
            'directory_policy_digest': self.directory_policy_digest, 'directory_provider': self.directory_provider,
            'directory_native_id': self.profile_url, 'name': self.registry_name}}


def _children(reader, parent):
    return [node for node in reader.nodes if node['parents'] and node['parents'][-1] is parent]


class _ProfileHTML(ArchiveHTML):
    def handle_starttag(self, tag, attrs):
        count = len(self.nodes)
        super().handle_starttag(tag, attrs)
        if len(self.nodes) == count:
            return
        names = [name for name, _ in attrs]
        node = self.nodes[-1]
        node['ambiguous_attrs'].update(name for name in set(names) if names.count(name)>1)
        node['class_tokens'] = {token for name,value in attrs if name=='class' for token in (value or '').split()}


def _site_anchor(text, policy):
    reader = _ProfileHTML(text)
    fields = [node for node in reader.nodes if _DRUPAL_WEBSITE_FIELD <= node['class_tokens']]
    if len(fields) != 1 or not fields[0]['parents'] or fields[0]['ambiguous_attrs']:
        raise ValueError('One explicit institution Site field is required')
    field = fields[0]
    ancestors = [node['tag'] for node in field['parents']]
    if 'body' not in ancestors or set(ancestors) & {'nav','header','footer','aside','template','noscript'}:
        raise ValueError('Institution Site field is outside the profile body')
    siblings = _children(reader, field['parents'][-1])
    headings = [node for node in siblings if _HEADING.fullmatch(node['tag'])]
    links = [node for node in reader.nodes if node['tag']=='a' and any(parent is field for parent in node['parents'])]
    if (len(headings)!=1 or ' '.join(' '.join(headings[0]['text']).split())!='Site'
            or siblings.index(headings[0])>=siblings.index(field)
            or len(links)!=1 or links[0]['parents'][-1] is not field or links[0]['ambiguous_attrs']
            or links[0]['attrs'].get('href')!=policy.site_href):
        raise ValueError('One exact reviewed Site anchor must follow its field heading')
    return links[0]['attrs']['href']


def _compact(text):
    return ''.join(unescape(text).casefold().split())


def verify(policy, profile, name_proof, notice_text, homepage, transport):
    """Bind the profile Site designation to a separately acquired issuer and gazette name."""
    if (type(policy) is not IssuerPolicy or type(profile) is not bytes or not 0<len(profile)<=MAX_RESPONSE
            or not isinstance(name_proof,str) or not 0<len(name_proof)<=8192
            or not isinstance(notice_text,str) or not 0<len(notice_text)<=4096 or not isinstance(transport,dict)):
        raise ValueError('Bounded reviewed institution profile is required')
    if digest(profile)!=policy.profile_sha256 or digest(name_proof.encode())!=policy.name_proof_sha256:
        raise ValueError('Profile or issuer-name proof digest differs')
    text = profile.decode('utf-8')
    _canonical_profile_uri({'parsed':EvidenceHTML(text),'metadata':{'url':policy.profile_url}})
    href = _site_anchor(text, policy)
    if (_root_host(href,'http')!=_root_host(homepage,'https')
            or transport.get('requested_url')!=homepage or transport.get('url')!=homepage
            or transport.get('hops')!=[{'url':homepage,'status':200}]):
        raise ValueError('Site host differs from the independently acquired HTTPS issuer homepage')
    full_name, acronym = _compact(policy.legal_name), _compact(policy.notice_acronym)
    printed_name = full_name+'–'+acronym
    opening = (rf'extratodoeditaln[º°][0-9]+/[0-9]{{4}},concursopúblicod[aoe]{re.escape(acronym)}\.'
               rf'[ao]?{re.escape(printed_name)},')
    registry_base, _, registry_acronym = policy.registry_name.rpartition(' - ')
    authority_text = _compact(name_proof)
    if (_compact(registry_base)!=full_name or _compact(registry_acronym) not in (acronym,acronym.partition('-')[0])
            or authority_text.count(printed_name+'–')!=1 or authority_text.count(full_name+'–')!=1
            or re.match(opening,_compact(notice_text)) is None):
        raise ValueError('Exact reviewed legal issuer name and acronym must open the gazette notice')
    return {'site_href':href,'issuer_homepage':homepage,'legal_name':policy.legal_name,
            'notice_acronym':policy.notice_acronym}
