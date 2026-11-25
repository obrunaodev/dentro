"""Freeze Querido Diário URL leads by IBGE identity for primary-source verification."""

from collections import defaultdict
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sys

from rebuild.blind.handoff_trust import canonical_url
from rebuild.listings.national_source_leads import INVENTORY

DIRECTORY = "https://api.queridodiario.org.br/cities"
CREDIT = "Querido Diário, Open Knowledge Brasil (CC BY 4.0)"


def build(raw, inventory=INVENTORY):
    """Join community-reported publication URLs to current executive municipality IDs."""
    with gzip.open(inventory, "rt", encoding="utf-8") as stream:
        towns = {r["ibge_id"]: r for r in json.load(stream)["municipalities"]
                 if r["municipal_status"] != "special_locality"}
    records = defaultdict(set)
    for item in json.loads(raw)["cities"]:
        code = item["territory_id"]
        if code not in towns or towns[code]["uf"] != item["state_code"]:
            continue
        for reported in item.get("publication_urls", []):
            try:
                records[code].add(canonical_url(reported))
            except ValueError:
                continue
    return {"source": DIRECTORY, "attribution": CREDIT, "sha256": sha256(raw).hexdigest(),
            "by_ibge": {k: sorted(v) for k, v in sorted(records.items()) if v}}


if __name__ == "__main__":
    value = build(Path(sys.argv[1]).read_bytes())
    Path(sys.argv[2]).write_bytes(gzip.compress(json.dumps(value, ensure_ascii=False,
                                          separators=(",", ":")).encode(), mtime=0))
