"""Propose jurisdiction-matched government portals for municipalities missing a direct directory."""

from functools import lru_cache
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urlencode, urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import canonical_url

PUBLIC_QUERY = "SELECT ?code ?site WHERE { ?town wdt:P1585 ?code ; wdt:P856 ?site . }"
QUERY_URL = "https://query.wikidata.org/sparql?" + urlencode({"query": PUBLIC_QUERY, "format": "json"})
HERE = Path(__file__).parent


@lru_cache(maxsize=1)
def _reported():
    raw = gzip.decompress((HERE / "reported-municipal-portals.json.gz").read_bytes())
    by_city = {}
    for row in json.loads(raw)["results"]["bindings"]:
        code = row["code"]["value"]
        try:
            url = canonical_url(row["site"]["value"])
        except ValueError:
            continue
        by_city.setdefault(code, set()).add(url)
    return by_city, sha256(raw).hexdigest()


@lru_cache(maxsize=2)
def _researched(name):
    path = HERE / name
    return json.loads(path.read_bytes())["by_scope"]


def leads(scope, town):
    """Keep supplementary nominations on the exact state-government namespace."""
    _, power, state, code = scope.split(":")
    if code != town["ibge_id"] or not code.startswith(state):
        return []
    direct = _researched("researched-municipal-portals.json").get(scope, [])
    reported, capture = _reported()
    refs = [(url, url, checksum, "official_site_capture") for url, checksum in direct]
    for url, observed in _researched("indexed-municipal-portals.json").get(scope, {}).items():
        # This digest identifies the nomination. The live issuer check supplies the primary proof.
        capture_id = sha256(json.dumps([scope, observed], ensure_ascii=False).encode()).hexdigest()
        refs.append((url, observed, capture_id, "indexed_government_url"))
    if power == "executive":
        refs.extend((url, QUERY_URL, capture, "community_nomination") for url in sorted(reported.get(code, ())))
    suffixes = tuple("." + town["uf"].lower() + "." + suffix for suffix in ("gov.br", "leg.br"))
    candidates = {}
    for url, source, checksum, basis in refs:
        if canonical_url(url) != url or not urlsplit(url).hostname.endswith(suffixes):
            continue
        if not re.fullmatch("[a-f0-9]{64}", checksum):
            raise ValueError("Missing portal research digest")
        prefix = "Prefeitura Municipal de " if power == "executive" else "Câmara Municipal de "
        candidates.setdefault(url, dict(scope=scope, authority=prefix+town["name"], url=url, seed_basis=basis,
                                        nomination_url=source, nomination_sha256=checksum))
    return list(candidates.values())[:3]


def issuer_in_title(authority, title):
    """Match the complete city name with ordinary portal qualifiers and Portuguese issuer variants."""
    name, title = normalized(authority), normalized(title)
    if (name.startswith("prefeitura") and re.search(r"\bcamara (?:municipal|de vereadores)\b", title)
            or name.startswith("camara") and re.search(r"\bprefeitura (?:municipal )?de ", title)):
        return False
    prefixes = {"prefeitura municipal de ": ("prefeitura municipal de ", "prefeitura de ", "municipio de "),
                "camara municipal de ": ("camara municipal de ", "camara de vereadores de ", "camara de ")}
    for prefix, variants in prefixes.items():
        if name.startswith(prefix):
            city = name[len(prefix):]
            markers = "|".join(re.escape(v + city) for v in variants)
            if prefix == "prefeitura municipal de ":
                markers += (r"|prefeitura (?:municipal )?(?:(?:da|de) )?estancia (?:turistica|balnearia|hidromineral)"
                            r" (?:de )?" + re.escape(city))
            return re.search(r"(?:^|[-|–—:]\s*|^portal (?:oficial )?(?:da |do )?)(?:" + markers + r")(?=$|\s*[-|–—:/,.(])", title) is not None
    return False
