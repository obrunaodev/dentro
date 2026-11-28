"""Precompute national discovery demand from available official paths, without network I/O."""

from collections import Counter
import json
from pathlib import Path

from rebuild.listings.national_registry_batch import scopes
from rebuild.listings.national_source_leads import institution_candidates, municipal_peer, publisher_candidates
from rebuild.listings.municipal_archive_referrals import SEEDS, seeds


def seed_pairs(keys, roots, institutions, publishers):
    """Queue only kinds with a discovery path, including archives referred by municipal portals."""
    explicit = set()
    for rule in roots:
        explicit.update((key, "orgao") for key in rule["organization_scopes"])
        if "publisher_caption" in rule or "archive" in rule:
            explicit.update((key, "diario") for key in rule["scopes"])
    for key in keys:
        portal = institutions(key) or (key, "orgao") in explicit
        peer = municipal_peer(key) if not portal else None
        portal = portal or (peer and institutions(peer))
        if portal:
            yield key, "orgao"
        if publishers(key) or (key, "diario") in explicit or portal or seeds(key):
            yield key, "diario"


def enqueue(connection, pairs, *, archive_inventory=SEEDS):
    """Record missing scope/kind pairs and independent local leads in bounded transactions."""
    from rebuild.listings import supplemental_archive
    inserted = Counter()
    for offset in range(0, len(pairs), 256):
        group = pairs[offset:offset + 256]
        with connection.transaction():
            connection.execute("SELECT pg_advisory_xact_lock(1313093)")
            rows = connection.execute("""
                INSERT INTO public.dentro_iaia_official_source_discovery (scope,kind,requested_on)
                SELECT r.scope,r.kind,(clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date
                FROM unnest(%s::text[],%s::text[]) AS r(scope,kind)
                WHERE NOT EXISTS (SELECT 1 FROM public.dentro_iaia_official_source_history h
                                  WHERE h.scope=r.scope AND h.kind=r.kind)
                ON CONFLICT (scope,kind) DO NOTHING RETURNING kind""",
                tuple(map(list, zip(*group)))).fetchall()
            inserted.update(row[0] for row in rows)
            supplemental = supplemental_archive.enqueue(connection, group, archive_inventory)
            if supplemental:
                inserted["supplemental_diario"] += supplemental
    return dict(inserted)


def main():
    """Audit all geography offline or admit its missing evidenced paths to the live work queue."""
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--enqueue", action="store_true")
    args = parser.parse_args()
    root_policy = json.loads(Path(__file__).with_name("source_discovery_roots.json").read_bytes())
    keys = scopes()
    pairs = list(seed_pairs(keys, root_policy["roots"], institution_candidates, publisher_candidates))
    report = {"applicable_scopes": len(keys), "with_discovery_path": dict(Counter(kind for _, kind in pairs))}
    if args.enqueue:
        from rebuild.institutions.sync import connect
        with connect() as connection:
            report["new_requests"] = enqueue(connection, pairs)
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
