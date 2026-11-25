"""Resolve municipal archive leads through the verified issuer and a dated edition."""

from datetime import date, timedelta
from functools import lru_cache
import gzip
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import dates, normalized
from rebuild.blind.handoff_trust import canonical_url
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


def _targets(links, portal, suggested):
    found = {}
    for caption, href in links:
        try:
            url = canonical_url(href, portal)
        except ValueError:
            continue
        if _CAPTION.fullmatch(caption) or url in suggested:
            found[url] = "official_portal_referral"
    for url in suggested:
        if _authority(url) == _authority(portal):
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


def _verify_archive(scope, archive, authority, today, bodies, deadline, fetch):
    from rebuild.listings.source_discovery_worker import DirectoryLinks
    listing = fetch(archive, deadline)
    if (listing.url != archive or listing.status != 200 or
            "text/html" not in listing.headers.get("content-type", "").lower()):
        raise ValueError("municipal_archive_listing_unavailable")
    links = DirectoryLinks(listing.raw.decode("utf-8", "replace")).links
    # Require the exact issuer in the edition masthead, before the body of any unrelated act.
    for day, original in _editions(links, archive, today):
        response = fetch(original, deadline)
        if response.status != 200 or response.url != original or not response.raw.startswith(b"%PDF-"):
            continue
        pages = _pdf_text(response.raw, deadline, page=1)
        cover = "\n".join(pages[0].splitlines()[:15])
        if (not re.search(r"\bdiario (?:oficial|da justica|de justica|eletronico|legislativo)\b", normalized(cover)) or day not in dates(cover)
                or not any(normalized(line).strip(" -|") == authority for line in cover.splitlines())):
            continue
        from rebuild.listings.range_municipal_referral import prove
        ready = prove(scope, authority, listing, response, date.fromisoformat(day), bodies, deadline, fetch)
        return {"listing_sha256": retain(bodies, listing.raw), "edition_day": day, "daily_reader": ready,
                "original_url": original, "original_sha256": retain(bodies, response.raw)}
    raise ValueError("municipal_archive_dated_issuer_original_missing")


def qualify(scope, institution, today, bodies, deadline, fetch, suggested):
    """Follow the scoped official portal and require matching index and original PDF evidence."""
    from rebuild.listings.source_discovery_worker import DirectoryLinks
    url = institution["root"]
    authority = normalized(institution["authority"])
    portal = (bodies / institution["root_sha256"]).read_bytes()
    links = DirectoryLinks(portal.decode("utf-8", "replace")).links
    issues = []
    for archive, origin in _targets(links, url, suggested):
        try:
            evidence = _verify_archive(scope, archive, authority, today, bodies, deadline, fetch)
        except (OSError, ValueError) as error:
            issues.append(str(error)[:240])
            continue
        proof = {**evidence, "root": archive, "root_sha256": evidence["listing_sha256"],
                 "authority": institution["authority"], "issuer_portal": url,
                 "issuer_portal_sha256": institution["root_sha256"], "referral": origin,
                 "verification": "issuer_portal_and_dated_edition"}
        return [("diario", archive, [scope], proof)], issues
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
