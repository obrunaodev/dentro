"""Validate and read public organizer research leads for source discovery."""
import argparse
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from rebuild.institutions.source import source_url

SEEDS = Path(__file__).with_name('national-organizer-seeds.json')


def load(path=SEEDS):
    """Return organizer leads keyed by stable seed ID without activating routes."""
    if not 0 < path.stat().st_size <= 1024 * 1024:
        raise ValueError('Organizer seed file exceeds its size boundary')
    data = json.loads(path.read_bytes())
    if data['schema_version'] != 1 or data['coverage'] != 'open':
        raise ValueError('Unsupported organizer inventory contract')
    records = {}
    for row in data['organizers']:
        key = row['id']
        if not re.fullmatch('[a-z0-9-]{1,48}', key) or key in records or not row['name']:
            raise ValueError('Invalid or duplicate organizer ID')
        if not row['evidence']:
            raise ValueError('Organizer requires public evidence')
        for proof in row['evidence']:
            source_url(proof['url'])
            if proof['kind'] not in ('official_market_research', 'official_contest_record'):
                raise ValueError('Unknown organizer evidence type')
            if not proof['issuer'] or (proof['kind'] == 'official_contest_record' and not proof['contest']):
                raise ValueError('Organizer evidence lacks issuer or contest identity')
        if 'known_public_route' in row:
            source_url(row['known_public_route'])
            if row['route_kind'] not in ('public_site', 'contest_event'):
                raise ValueError('Unknown organizer route type')
        if 'route_referral_url' in row:
            source_url(row['route_referral_url'])
        records[key] = row
    return records


def route_leads(records, hostname):
    """Match an exact host listed in research for subsequent authority checks."""
    hostname = hostname.lower()
    return [row for row in records.values() if 'known_public_route' in row
            and urlsplit(row['known_public_route']).hostname == hostname]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host')
    args = parser.parse_args()
    records = load()
    print(json.dumps(route_leads(records, args.host) if args.host else list(records.values()),
                     ensure_ascii=False))


if __name__ == '__main__':
    main()
