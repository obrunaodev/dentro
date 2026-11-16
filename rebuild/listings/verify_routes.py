"""Exercise the normal route and listing CLIs using clearly synthetic transport."""
import json
from pathlib import Path
import subprocess
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'institutions'))
from rebuild.institutions.sync import connect


def command(module, *args):
    result = subprocess.run([sys.executable, '-m', module, *args], check=True, capture_output=True, text=True)
    return json.loads(result.stdout)


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fresh', action='store_true', help='Reset only the named synthetic CLI fixture')
    args = parser.parse_args()
    if args.fresh:
        with connect() as connection, connection.transaction():
            connection.execute("DELETE FROM public.dentro_iaia_listing_edition_version WHERE source_key='c33-cli-fixture'")
            for table in ('item', 'page'):
                connection.execute(f'''DELETE FROM public.dentro_iaia_listing_{table} WHERE scan_id IN
                    (SELECT scan_id FROM public.dentro_iaia_listing_scan WHERE source_key='c33-cli-fixture')''')
            connection.execute("DELETE FROM public.dentro_iaia_listing_scan WHERE source_key='c33-cli-fixture'")
            connection.execute("DELETE FROM public.dentro_iaia_listing_route WHERE source_key='c33-cli-fixture'")
    directory = Path(__file__).parent / 'fixtures' / 'moved'
    common = ['--source', 'c33-cli-fixture', '--listing', 'moved']
    route = 'rebuild.listings.routes'
    command(route, 'register', *common, '--policy', str(directory / 'policy.json'), '--inputs', str(directory / 'old-inputs.json'))
    status = command(route, 'status', *common)['result']
    if status[0] == 1:
        before = command('rebuild.listings.runner', *common, '--active-route', '--replay-directory', str(directory))
        assert before['pages'][0]['new_versions'] == 1
    for _ in range(2):
        result = command(route, 'recover', *common, '--inputs', str(directory / 'new-inputs.json'),
                         '--generation', '1', '--day', '2026-11-16', '--replay-directory', str(directory))
        assert result['result'] == 2
        after = command('rebuild.listings.runner', *common, '--active-route', '--replay-directory', str(directory))
        assert all(page['new_versions'] == 0 for page in after['pages'])
    with connect() as connection, connection.transaction():
        row = connection.execute('''SELECT generation,jsonb_array_length(history),history->0->'inputs'->'pages'
            FROM public.dentro_iaia_listing_route WHERE source_key='c33-cli-fixture' AND listing_key='moved' ''').fetchone()
        count = connection.execute('''SELECT count(*) FROM public.dentro_iaia_listing_edition_version
            WHERE source_key='c33-cli-fixture' AND listing_key='moved' ''').fetchone()[0]
    assert row == (2, 2, ['https://old.example.org/date/2026-11-10']) and count == 1
    print('PASS: synthetic C3.3 normal CLI move/replay; generation=2 history=2 durable_versions=1')


if __name__ == '__main__':
    main()
