"""Resolve municipal archive leads through the verified issuer and a dated edition."""

from datetime import date, timedelta
from functools import lru_cache
import gzip
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from rebuild.core.text import dates, normalized
from rebuild.core.urls import canonical_url
from rebuild.core.encoding import digest
from rebuild.core.urls import source_url
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_http import retain


SEEDS = Path(__file__).parents[1] / "inventory" / "municipal-archive-leads.json.gz"
_CAPTION = re.compile(r"(?:acess[ea] (?:o |ao )?)?(?:diario oficial|imprensa oficial|diario (?:da|de) justica(?: eletronico)?|diario (?:eletronico|legislativo))(?: municipal| do municipio| da prefeitura)?$")
_ISSUE = re.compile(r"\b(?:diario oficial|edicao|edital de publicacao)\b")


@lru_cache(maxsize=1)
def _directory(path):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return json.load(stream)


def seeds(scope, path=SEEDS):
    """Return leads only for the executive municipality identified by the directory."""
    level, power, uf, city = scope.split(":")
    if (level, power) != ("municipal", "executive") or not city.startswith(uf):
        return ()
    return _directory(path)["by_ibge"].get(city, ())


def _authority(url):
    return urlsplit(url).hostname.removeprefix("www.")


def same_archive(left, right):
    """Match journal candidates across www and terminal-slash variants while retaining the tenant and query."""
    a, b = source_url(left), source_url(right)
    return (a.hostname.removeprefix('www.') == b.hostname.removeprefix('www.')
            and a.path.rstrip('/') == b.path.rstrip('/') and a.query == b.query)


def _targets(links, portal, suggested, *, only_target=None):
    found = {}
    for caption, href in links:
        try:
            url = canonical_url(href, portal)
        except ValueError:
            continue
        same_site_journal = (_authority(url) == _authority(portal) and (not caption or re.fullmatch(r'diario oficial (?:imprensa municipal )?ver mais', caption))
                             and urlsplit(url).path.rstrip('/').rsplit('/',1)[-1].lower() in ('diariooficial','diario-oficial'))
        weekly = (_authority(url) == _authority(portal) and caption in ('digital', 'semanario digital')
                  and urlsplit(url).path.rstrip('/').endswith('/semanario-digital'))
        eligible = same_archive(url, only_target) if only_target else (
            _CAPTION.fullmatch(caption) or url in suggested or same_site_journal or weekly)
        if eligible:
            found[url] = "official_portal_referral"
    for url in suggested:
        if _authority(url) == _authority(portal) and (only_target is None or same_archive(url, only_target)):
            found.setdefault(url, "same_official_portal")
    return list(found.items())[:3]


def _editions(links, archive, today):
    candidates = set()
    for label, href in links:
        try:
            url = canonical_url(href, archive)
            date_values = dates(label)
        except ValueError:
            continue
        if (len(date_values) != 1 or _authority(url) != _authority(archive)
                or not (_ISSUE.search(label) or urlsplit(url).path.lower().endswith(".pdf"))):
            continue
        day, = date_values
        if (today - timedelta(days=90)).isoformat() <= day <= today.isoformat():
            candidates.add((day, url))
    return sorted(candidates, reverse=True)[:2]


def _verify_archive(scope, archive, authority, today, bodies, deadline, fetch, *, referred_by=None):
    from rebuild.inventory.municipal_portals import issuer_in_title
    from rebuild.listings.national_source_leads import municipal_identity
    from rebuild.listings.range_municipal_referral import journal_for, masthead, prove
    from rebuild.listings.source_discovery_worker import DirectoryLinks
    listing = fetch(archive, deadline)
    if (listing.url != archive or listing.status != 200 or
            "text/html" not in listing.headers.get("content-type", "").lower()):
        raise ValueError("municipal_archive_listing_unavailable")
    links = DirectoryLinks(listing.raw.decode("utf-8", "replace")).links
    expected = municipal_identity(scope)
    journal = (journal_for(listing, scope, referred_by)
               if referred_by and expected and issuer_in_title(expected, authority) else None)
    issuer = normalized(expected) if journal else authority
    if journal and 'dioe_client' in journal:
        from rebuild.listings import dioe_archive
        return dioe_archive.qualify(listing, journal, issuer, today, bodies, deadline, fetch)
    if journal and journal.get('format') == 'wordpress_weekly_journal':
        from rebuild.listings import weekly_journal
        return weekly_journal.qualify(listing, journal, issuer, today, bodies, deadline, fetch)
    route = {'scope': scope, 'edition_issuer': issuer, 'edition_journal': journal}
    for day, original in _editions(links, archive, today):
        response = fetch(original, deadline)
        if response.status != 200 or response.url != original or not response.raw.startswith(b"%PDF-"):
            continue
        pages = _pdf_text(response.raw, deadline, page=1)
        try:
            masthead(pages, route, date.fromisoformat(day))
        except ValueError:
            continue
        ready = prove(scope, issuer, listing, response, date.fromisoformat(day), bodies, deadline, fetch, journal=journal)
        return {"listing_sha256": retain(bodies, listing.raw), "edition_day": day, "daily_reader": ready,
                "original_url": original, "original_sha256": retain(bodies, response.raw)}
    raise ValueError("municipal_archive_dated_issuer_original_missing")


def qualify(scope, institution, today, bodies, deadline, fetch, suggested, *, only_target=None):
    """Follow the scoped official portal and require matching index and original PDF evidence."""
    from rebuild.listings.source_discovery_worker import DirectoryLinks
    url = institution["root"]
    authority = normalized(institution["authority"])
    portal = (bodies / institution["root_sha256"]).read_bytes()
    if digest(portal) != institution["root_sha256"]:
        raise ValueError("municipal_issuer_portal_digest_mismatch")
    links = DirectoryLinks(portal.decode("utf-8", "replace")).links
    issues = []
    for archive, origin in _targets(links, url, suggested, only_target=only_target):
        try:
            evidence = _verify_archive(scope, archive, authority, today, bodies, deadline, fetch,
                                       referred_by=url if origin == 'official_portal_referral' else None)
        except (OSError, ValueError) as error:
            issues.append(str(error)[:240])
            continue
        proof = {**evidence, "root": archive, "root_sha256": evidence["listing_sha256"],
                 "authority": (evidence['daily_reader']['issuer'] if evidence['daily_reader'].get('edition_journal')
                               else institution["authority"]), "issuer_portal": url,
                 "issuer_portal_sha256": institution["root_sha256"], "referral": origin,
                 "verification": "issuer_portal_and_dated_edition"}
        return [("diario", archive, [scope], proof)], issues
    from rebuild.listings import archive_imprint, dioe_archive
    for archive, origin in _targets(links, url, suggested):
        if (origin != 'official_portal_referral' or _authority(archive) != _authority(url)
                or not any(dioe_archive.TENANT.fullmatch(u) for u in suggested)):
            continue
        try:
            from rebuild.listings.national_source_leads import municipal_identity
            delegated, chain = archive_imprint.resolve(archive, url, municipal_identity(scope), suggested, bodies, deadline, fetch)
            evidence = _verify_archive(scope, delegated, authority, today, bodies, deadline, fetch, referred_by=url)
        except (OSError, ValueError) as error:
            issues.append(str(error)[:240])
            continue
        proof = {**evidence, 'root': delegated, 'root_sha256': evidence['listing_sha256'],
                 'authority': evidence['daily_reader']['issuer'], 'issuer_portal': url,
                 'issuer_portal_sha256': institution['root_sha256'], 'referral': 'official_portal_referral',
                 'archive_imprint': chain, 'verification': 'issuer_portal_and_dated_edition'}
        return [('diario', delegated, [scope], proof)], issues
    return [], issues or ["no_qualified_municipal_archive_referral"]


def peer_links(scope, expected, base, raw, uf):
    """Take only explicit government links to the other local power from its verified sibling."""
    from rebuild.listings.source_discovery_worker import DirectoryLinks
    if not uf or not re.fullmatch("[A-Z]{2}", uf):
        return []
    suffixes = ("." + uf.lower() + ".gov.br", "." + uf.lower() + ".leg.br")
    labels = ({"camara", "camara municipal", "poder legislativo"} if ":legislative:" in scope
              else {"prefeitura", "prefeitura municipal", "poder executivo"})
    labels.add(normalized(expected))
    found = {}
    for label, href in DirectoryLinks(raw.decode("utf-8", "replace")).links:
        if label not in labels:
            continue
        try:
            target = canonical_url(href, base)
        except ValueError:
            continue
        if target != base and urlsplit(target).hostname.endswith(suffixes):
            found[target] = None
    return list(found)[:3]
