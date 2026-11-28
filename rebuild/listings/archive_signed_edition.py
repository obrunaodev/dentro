"""Revalidate a retained oversized CIGA edition after the current act links its canonical storage URL."""

from dataclasses import dataclass
from functools import partial
import hashlib
from pathlib import Path
import re

from rebuild.core.text import normalized
from rebuild.core.encoding import canonical, digest
from rebuild.listings.archive_catchup import BudgetFetch, DAY_BYTES
from rebuild.listings.publisher_rules import CIGA_SIGNED_PDF_LIMIT, ciga_signed_storage
from rebuild.transport.http import Response, SourceFailure
from rebuild.listings.range_retry_pages import RetryPages


@dataclass(frozen=True)
class _RetainedEdition(Response):
    evidence_sha256: str


def _registry_proof(db, advertised, storage):
    rows = db.execute("""SELECT DISTINCT ON (evidence->>'original_sha256') evidence,evidence_sha256
        FROM public.dentro_iaia_official_source_history WHERE kind='diario'
          AND evidence->>'verification'='ciga_entity_and_dated_original'
          AND evidence->>'pdf_kind'='publisher_signed_edition'
          AND evidence->>'original_url'=%s AND evidence->>'resolved_original_url'=%s
        ORDER BY evidence->>'original_sha256', recorded_at DESC LIMIT 2""", (advertised, storage)).fetchall()
    if not rows:
        return None
    if len(rows) != 1:
        raise SourceFailure('ciga_retained_edition_conflicting_revisions')
    evidence, proof = rows[0]
    checksum = evidence.get('original_sha256')
    if digest(canonical(evidence)) != proof or not isinstance(checksum, str) or not re.fullmatch('[a-f0-9]{64}', checksum):
        raise SourceFailure('ciga_retained_edition_registry_mismatch')
    return checksum, proof


def _retained(directory, checksum):
    path = directory / checksum
    if path.is_symlink():
        raise SourceFailure('ciga_retained_edition_invalid_path')
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return None
    if not DAY_BYTES < size <= CIGA_SIGNED_PDF_LIMIT:
        return None
    with path.open('rb') as source:
        raw = source.read(CIGA_SIGNED_PDF_LIMIT + 1)
    if (len(raw) != size or digest(raw) != checksum or not raw.startswith(b'%PDF-')
            or b'%%EOF' not in raw[-1024:]):
        raise SourceFailure('ciga_retained_edition_body_mismatch')
    return raw


class SignedEditionFetch(BudgetFetch):
    """Use the archive governor for every physical request, including conditional edition validation."""

    def __init__(self, root, profile, directory, deadline, *, publisher, discovery_bodies, **options):
        super().__init__(root, profile, directory, deadline, **options)
        if not isinstance(discovery_bodies, Path) or not discovery_bodies.is_absolute():
            raise ValueError('An absolute discovery body directory is required')
        self.discovery_bodies = discovery_bodies
        self.db = publisher.db
        self.governed = partial(publisher._request, self.network)
        self.network = self._edition_request
        if isinstance(self.cache, RetryPages):
            for key, row in tuple(self.cache.captures.items()):
                if row and row.get('revalidation'):
                    del self.cache.captures[key]
        self.signed_editions = self.ciga_reader and profile.get('protocol') == 'ciga-entity-daily'

    def _edition_request(self, url, method, body, headers, limit, deadline, **options):
        redirect = self.receipts[-1] if self.receipts else {}
        advertised = redirect.get('url', '')
        # OfficialFetch has checked both the referring issuer page and the exact
        # advertised redirect. A direct S3 link does not qualify for this shortcut.
        if (self.signed_editions and method == 'GET' and not headers and body is None
                and limit > DAY_BYTES and redirect.get('status') in (301, 302, 303, 307, 308)
                and ciga_signed_storage(advertised) == url):
            proof = _registry_proof(self.db, advertised, url)
            if proof and (raw := _retained(self.discovery_bodies, proof[0])) is not None:
                # The registry supplies the SHA-256. The S3-compatible publisher
                # must independently affirm the byte-derived strong entity tag.
                etag = '"' + hashlib.md5(raw, usedforsecurity=False).hexdigest() + '"'
                response = self.governed(url, 'HEAD', None, {'if-match': etag, 'cache-control': 'no-cache'},
                                         1, deadline, **options)
                meta = response.headers
                if (response.url != url or response.status != 200 or response.raw
                        or meta.get('etag') != etag or meta.get('content-length') != str(len(raw))
                        or meta.get('content-type', '').partition(';')[0].strip().lower() != 'application/pdf'
                        or meta.get('content-encoding', 'identity').lower() != 'identity'):
                    raise SourceFailure('ciga_retained_edition_revalidation_failed')
                return _RetainedEdition(url, raw, 200, meta, proof[1])
        return self.governed(url, method, body, headers, limit, deadline, **options)

    def _record(self, response, parent, method, *, cached=False):
        reused = isinstance(response, _RetainedEdition)
        checksum = super()._record(response, parent, method, cached=cached or reused)
        if reused:
            self.receipts[-1]['revalidation'] = dict(method='HEAD', status=200, etag=response.headers['etag'],
                    content_length=len(response.raw), transferred_bytes=0, registry_evidence_sha256=response.evidence_sha256)
        return checksum


def verify_page(act, edition, page, pages):
    """Bind the reused edition to the act and physical page printed in the current publication."""
    act_id = re.fullmatch(r'https://diariomunicipal[.]sc[.]gov[.]br/atos/([1-9][0-9]{0,12})', act)
    issue = re.search(r'_edicao_([0-9]+)_assinada[.]pdf$', edition)
    if not act_id or not issue or type(page) is not int or len(pages) != 1:
        raise SourceFailure('ciga_retained_edition_page_identity_missing')
    text = normalized(pages[0])
    if (not re.search(r'\bpublicacao n[.oº°]*\s*'+act_id[1]+r'\b', text)
            or not re.search(r'\bedicao n[.oº°]*\s*'+issue[1]+r'\s+pagina '+str(page)+r'\b', text)):
        raise SourceFailure('ciga_retained_edition_page_identity_mismatch')
