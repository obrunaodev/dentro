"""Capture bounded live transport and declared HTML-scope checks without activating ingestion."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import time


def check_source(source):
    """Use the crawler's bounded public transport and HTML parser for one explicit canary URL."""
    from collectors.deadline_fetch import fetch
    from collectors.sources import LIMIT
    from app.ingestion_inspection_cpu import inspect_page
    if (not isinstance(source, dict) or not isinstance(source.get('id'), str)
            or not isinstance(source.get('url'), str) or not isinstance(source.get('selector'), dict)):
        raise ValueError('Each canary needs an id, public URL and declared HTML selector')
    started = time.monotonic()
    result = {'id': source['id'], 'requested_url': source['url'],
              'started_at': datetime.now(timezone.utc).isoformat(), 'counts_as_covered': False}
    try:
        exact = [source['url'], *source.get('observed_redirects', [])]
        body = fetch(source['url'], timeout=20, limit=LIMIT, permission={'roots': [], 'exact': exact})
        result.update(sha256=hashlib.sha256(body).hexdigest(), bytes=len(body),
                      http_evidence=dict(body.http_evidence))
        try:
            parsed = inspect_page(body, result['http_evidence']['final_url'], source['selector'])
            result.update(scope_readable=True, text_characters=len(parsed['text']), observed_links=len(parsed['links']),
                notice_references=sorted(set('/'.join(pair) for pair in re.findall(
                    r'(?i)edital\s*(?:n[.oº° ]*)?(\d+)\s*/\s*((?:19|20)\d{2})', parsed['text']))))
        except ValueError as error:
            result.update(scope_readable=False, parser_error=str(error)[:300])
    except Exception as error:
        result.update(transport_error=type(error).__name__ + ': ' + str(error)[:300])
    result['elapsed_seconds'] = round(time.monotonic() - started, 3)
    return result


def main():
    """Write a transport/parser receipt; these checks never certify enumeration or catalog eligibility."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    sources = json.loads(args.manifest.read_text())
    if not isinstance(sources, list) or not 1 <= len(sources) <= 6:
        raise ValueError('A bounded live canary accepts one to six explicit sources')
    receipt = {'purpose': 'Live crawler transport and HTML-scope checks; not enumeration or cutover acceptance',
               'checked_at': datetime.now(timezone.utc).isoformat(), 'sources': [check_source(source) for source in sources]}
    args.output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'sources': len(sources), 'transport_successes': sum('http_evidence' in item for item in receipt['sources']),
                      'readable_scopes': sum(item.get('scope_readable') is True for item in receipt['sources'])}))


if __name__ == '__main__':
    main()
