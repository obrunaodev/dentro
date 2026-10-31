"""Download the manifest's public seed inputs; never import or run downloaded Python files."""
import argparse
import concurrent.futures
import gzip
import json
import sys
from pathlib import Path
from urllib.request import Request, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from collectors.sources import SafeRedirect
from collectors.transport import PublicHTTPSHandler
from collectors.transport import transport_url
from collectors.banks import public_url
from build_reference_data import links


def download(cache, item):
    path = cache / item['file']
    if not path.resolve().is_relative_to(cache.resolve()):
        raise ValueError('Seed file is outside the cache')
    url = item.get('download_url', item['url'])
    url = transport_url(url)
    if not public_url(url):
        raise ValueError('Seed URL must be public HTTPS')
    request = Request(url, headers={'User-Agent': 'Dentro-reference-data/1.0'})
    with build_opener(SafeRedirect(), PublicHTTPSHandler()).open(request, timeout=40) as response:
        body = response.read(8 * 1024 * 1024 + 1)
    if len(body) > 8 * 1024 * 1024:
        raise ValueError('Seed response exceeds size limit')
    if body.startswith(b'\x1f\x8b'):
        body = gzip.decompress(body)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)


def fetch_inputs(cache, manifest):
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda item: download(cache, item), manifest['upstreams']))
    municipal = manifest['municipal_directory']
    tree = json.loads((cache / municipal['tree_file']).read_text())
    scripts = [{'file': municipal['folder'] + '/' + item['path'].removeprefix(municipal['tree_prefix']),
                'url': municipal['raw_root'] + item['path']} for item in tree['tree']
               if item['type'] == 'blob' and item['path'].startswith(municipal['tree_prefix']) and item['path'].endswith('.py')]
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda item: download(cache, item), scripts))
    court = manifest['court_directory']
    profiles = list(dict.fromkeys((url, label) for url, label in links(cache / court['file'])
                    if url.startswith(court['profile_prefix']) and any(term in label for term in court['label_terms'])))
    (cache / court['index']).write_text(json.dumps(profiles, ensure_ascii=False))
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda pair: download(cache, {'file': court['folder'] + f'/{pair[0]}.html', 'url': pair[1][0]}), enumerate(profiles)))
    print(json.dumps({'upstreams': len(manifest['upstreams']), 'municipal_scripts': len(scripts), 'court_profiles': len(profiles)}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--manifest', type=Path, default=Path(__file__).resolve().parents[1] / 'backend/reference_data/research_manifest.json')
    args = parser.parse_args()
    fetch_inputs(args.cache, json.loads(args.manifest.read_text()))
