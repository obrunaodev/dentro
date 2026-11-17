"""Versioned route activation with immutable old aliases and scoped evidence."""
from psycopg.types.json import Jsonb
from pathlib import Path
from datetime import date
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'institutions'))
from rebuild.institutions.source import canonical, digest
from rebuild.listings.protocol import validate_inputs
from rebuild.listings.route_proof import validate_policy, verify
from rebuild.listings.store import boundary


def identity(source, listing):
    if any(not isinstance(key, str) or not 1 <= len(key) <= 120 for key in (source, listing)):
        raise ValueError('Bounded source and listing identities required')


def register(connection, source, listing, policy, inputs):
    """Register an explicitly trusted firstparty policy and original route once."""
    boundary(connection)
    identity(source, listing)
    validate_policy(policy)
    validate_inputs(inputs)
    if inputs['adapter'] != policy['adapter']:
        raise ValueError('Original reader differs from authority policy')
    original = {'generation': 1, 'action': 'register', 'inputs': inputs, 'policy': policy}
    with connection.transaction():
        if inputs['adapter'] == 'qualified-direct-pdf-v1':
            from rebuild.listings.direct_authority import authority
            authority(connection, inputs)
            day = inputs['direct']['policy']['reader']['publication_date']
            if (policy['effective_from'], policy['effective_until']) != (day, day):
                raise ValueError('Direct route authority is limited to its qualified publication date')
        connection.execute('''INSERT INTO public.dentro_iaia_listing_route
            (source_key,listing_key,generation,policy,active_inputs,history)
            VALUES (%s,%s,1,%s,%s,%s) ON CONFLICT DO NOTHING''',
            (source, listing, Jsonb(policy), Jsonb(inputs), Jsonb([original])))
        stored = connection.execute('''SELECT policy,history->0 FROM public.dentro_iaia_listing_route
            WHERE source_key=%s AND listing_key=%s''', (source, listing)).fetchone()
        if stored != (policy, original):
            raise ValueError('Existing route policy or original identity differs')
    return 1


def current(connection, source, listing):
    """Read the generation, trusted policy and active route without holding locks."""
    boundary(connection)
    identity(source, listing)
    with connection.transaction():
        row = connection.execute('''SELECT generation,policy,active_inputs FROM public.dentro_iaia_listing_route
            WHERE source_key=%s AND listing_key=%s''', (source, listing)).fetchone()
    if row is None:
        raise ValueError('Unknown source route')
    return row


def recover(connection, source, listing, generation, inputs, day, **options):
    """Verify fresh independent evidence outside SQL, then atomically replace a route."""
    old_generation, policy, _ = current(connection, source, listing)
    if type(generation) is not int or generation < 1 or old_generation not in (generation, generation + 1):
        raise ValueError('Stale route proposal')
    if inputs.get('adapter') == 'qualified-direct-pdf-v1':
        validate_inputs(inputs)
        if (policy['adapter'] != inputs['adapter'] or not isinstance(day, str)
                or date.fromisoformat(day).isoformat() != day
                or not policy['effective_from'] <= day <= policy['effective_until'] or options):
            raise ValueError('Direct activation requires the exact dated reviewed route')
        reader = inputs['direct']['policy']['reader']
        evidence = {'qualification_id': inputs['direct']['qualification_id'], 'source_url': reader['source_url'],
                    'page_digest': reader['page_digest'], 'day': day}
        event = {'action': 'activate_direct', 'inputs': inputs, 'evidence': evidence,
                 'proposal': digest(canonical([generation, inputs, day]))}
        return _transition(connection, source, listing, generation, event)
    evidence = verify(policy, inputs, day, **options)
    event = {'action': 'activate', 'inputs': inputs, 'evidence': evidence,
             'proposal': digest(canonical([generation, inputs, day]))}
    return _transition(connection, source, listing, generation, event)


def revoke(connection, source, listing, generation, reason):
    """Disable future commits while retaining all routes and original evidence."""
    boundary(connection)
    identity(source, listing)
    if type(generation) is not int or generation < 1 or not isinstance(reason, str) or not 1 <= len(reason) <= 500:
        raise ValueError('Explicit generation and revocation reason required')
    return _transition(connection, source, listing, generation, {'action': 'revoke', 'reason': reason})


def _transition(connection, source, listing, generation, event):
    boundary(connection)
    with connection.transaction():
        connection.execute("SET LOCAL lock_timeout = '3s'")
        if event['action'] == 'activate_direct':
            from rebuild.listings.direct_authority import authority
            authority(connection, event['inputs'])
        row = connection.execute('''SELECT generation,history,active_inputs IS NOT NULL FROM public.dentro_iaia_listing_route
            WHERE source_key=%s AND listing_key=%s FOR UPDATE''', (source, listing)).fetchone()
        if row is None:
            raise ValueError('Unknown source route')
        if row[0] != generation:
            # Only the immediately preceding identical activation can acknowledge a lost receipt.
            previous = row[1][-1]
            if (event['action'] in ('activate', 'activate_direct') and row[0] == generation + 1
                    and previous.get('proposal') == event['proposal']):
                return row[0]
            raise ValueError('Stale route proposal')
        event = dict(event, generation=generation + 1)
        if event['action'] == 'activate':
            original = row[1][0]['inputs']
            if original['adapter'] == 'handoff-v1' and event['inputs']['handoff']['policy'] != original['handoff']['policy']:
                raise ValueError('Handoff scope expansion requires separately reviewed source enrollment')
            event['evidence'] = _archive_evidence(connection, event['evidence'])
        if event['action'] == 'activate_direct':
            original = row[1][0]['inputs']
            if original['adapter'] != 'qualified-direct-pdf-v1':
                raise ValueError('Direct activation requires separately enrolled direct authority')
            old, new = original['direct']['policy'], event['inputs']['direct']['policy']
            if (old['institution']['institution_id'], old['relationship']['publisher_key'], old['reader']['publication_date']) != (
                    new['institution']['institution_id'], new['relationship']['publisher_key'], new['reader']['publication_date']):
                raise ValueError('Direct issuer/publisher/date expansion requires new enrollment')
        active = event['inputs'] if event['action'] in ('activate', 'activate_direct') else None
        connection.execute('''UPDATE public.dentro_iaia_listing_route
            SET generation=%s,active_inputs=%s,history=history || %s::jsonb
            WHERE source_key=%s AND listing_key=%s''',
            (generation + 1, Jsonb(active) if active is not None else None, Jsonb([event]), source, listing))
        if row[2]:
            kind = 'route_revoked' if active is None else 'route_replaced'
            connection.execute('''INSERT INTO public.dentro_iaia_official_hold (kind,source_key,listing_key,route_generation)
                VALUES (%s,%s,%s,%s)''',(kind,source,listing,generation))
    return generation + 1


def _archive_evidence(connection, evidence):
    # Reuse the content-addressed source store; history references never duplicate raw bodies.
    documents = [(evidence['authority_sha256'], evidence['authority_raw'])]
    documents.extend((page['sha256'], page['raw']) for page in evidence['pages'])
    for checksum, raw in documents:
        connection.execute('''INSERT INTO public.dentro_iaia_institution_document(document_digest,raw_body)
            VALUES (%s,%s) ON CONFLICT DO NOTHING''', (checksum, bytes.fromhex(raw)))
    return {'day': evidence['day'], 'authority_sha256': evidence['authority_sha256'],
            'pages': [{'url': page['url'], 'sha256': page['sha256']} for page in evidence['pages']]}


def main():
    import argparse
    import json
    from rebuild.institutions.source import decode
    from rebuild.institutions.sync import connect
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('register', 'recover', 'revoke', 'status'))
    parser.add_argument('--source', required=True)
    parser.add_argument('--listing', required=True)
    parser.add_argument('--policy', type=Path)
    parser.add_argument('--inputs', type=Path)
    parser.add_argument('--generation', type=int)
    parser.add_argument('--day')
    parser.add_argument('--reason')
    parser.add_argument('--replay-directory', type=Path, help='Explicit synthetic authority.html/page-N.json transport')
    args = parser.parse_args()
    if args.action == 'register' and (args.policy is None or args.inputs is None):
        parser.error('Registration requires reviewed --policy and original --inputs')
    if args.action == 'recover' and (args.inputs is None or args.generation is None or args.day is None):
        parser.error('Recovery requires --inputs, --generation and --day')
    if args.action == 'revoke' and (args.generation is None or args.reason is None):
        parser.error('Revocation requires --generation and --reason')
    inputs = decode(args.inputs.read_bytes()) if args.inputs else None
    with connect() as connection:
        if args.action == 'register':
            result = register(connection, args.source, args.listing, decode(args.policy.read_bytes()), inputs)
        elif args.action == 'status':
            result = current(connection, args.source, args.listing)
        elif args.action == 'revoke':
            result = revoke(connection, args.source, args.listing, args.generation, args.reason)
        else:
            options = {}
            if args.replay_directory is not None:
                _, policy, _ = current(connection, args.source, args.listing)
                def replay(url, deadline):
                    name = 'authority.html' if url == policy['authority_url'] else f'page-{inputs["pages"].index(url)}.json'
                    path = args.replay_directory / name
                    if not path.is_file() or not 0 < path.stat().st_size <= 3 * 1024 * 1024:
                        raise ValueError('Missing or oversized route replay body')
                    return path.read_bytes()
                options['fetcher'] = replay
            result = recover(connection, args.source, args.listing, args.generation, inputs, args.day, **options)
        print(json.dumps({'action': args.action, 'result': result}))


if __name__ == '__main__':
    main()
