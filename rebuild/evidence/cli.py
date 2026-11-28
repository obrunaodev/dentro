"""Promote an explicit bounded source's acquired C versions to verified public objects."""
import argparse
import json
import os
from pathlib import Path

from rebuild.institutions.sync import connect
from rebuild.institutions.sync import boundary
from rebuild.evidence.storage import PublicStorage
from rebuild.evidence.store import promote


def eligible(connection, source, listing, limit):
    """List a bounded explicit source cohort; candidates never supply decision authority."""
    boundary(connection)
    if (any(not isinstance(value, str) or not 1 <= len(value) <= 120 for value in (source, listing))
            or type(limit) is not int or not 1 <= limit <= 100):
        raise ValueError('Explicit bounded C source cohort required')
    with connection.transaction():
        # This bounds the cohort to current observations; load_version() still
        # validates the receipt, original bytes and route fence for every item.
        return connection.execute('''SELECT v.native_id,v.item_digest FROM public.dentro_iaia_listing_edition_version v
            WHERE v.source_key=%s AND v.listing_key=%s AND v.item->>'download_status'='acquired'
              AND EXISTS (SELECT 1 FROM public.dentro_iaia_listing_scan s
                JOIN public.dentro_iaia_listing_route r ON r.source_key=s.source_key AND r.listing_key=s.listing_key
                  AND r.generation=s.route_generation AND r.active_inputs IS NOT NULL
                JOIN public.dentro_iaia_listing_item i ON i.scan_id=s.scan_id
                  AND i.native_id=v.native_id || ':' || v.item_digest AND i.item=v.item
                JOIN public.dentro_iaia_discovery_candidate d ON d.scan_id=s.scan_id AND d.publication_id=v.native_id
                WHERE s.source_key=v.source_key AND s.listing_key=v.listing_key
                  AND s.inputs->>'adapter' IN ('handoff-v1','qualified-direct-pdf-v1') AND d.document->>'download_status'='acquired')
            ORDER BY v.native_id,v.item_digest LIMIT %s''', (source, listing, limit)).fetchall()


def main():
    """Use only iaia and public-bucket credentials for the existing C-to-D storage bridge."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True)
    parser.add_argument('--listing', required=True)
    parser.add_argument('--limit', type=int, default=10)
    args = parser.parse_args()
    storage = PublicStorage(Path(os.environ['S3_PUBLIC_CREDENTIAL_FILE']),
                            endpoint=os.environ['S3_PUBLIC_ENDPOINT'], bucket=os.environ['S3_PUBLIC_BUCKET'])
    with connect() as connection:
        versions = eligible(connection, args.source, args.listing, args.limit)
        results = [promote(connection, storage, args.source, args.listing, publication, checksum)
                   for publication, checksum in versions]
    print(json.dumps({'source': args.source, 'listing': args.listing, 'promoted_versions': len(results), 'results': results}))


if __name__ == '__main__':
    main()
