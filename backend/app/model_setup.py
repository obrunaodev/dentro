"""Create an isolated Ollama alias whose template honors disabled reasoning."""
import argparse
import hashlib
import json
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def checked_template(template):
    """Close a forced reasoning prefix only when the request explicitly disables thinking."""
    if not isinstance(template, str):
        raise ValueError('Model has no text template')
    marker = '<think>\n{{ end }}\n{{- end }}'
    if template.count(marker) != 1:
        raise ValueError('Unrecognized template; inspect the installed model before changing it')
    # Older imported templates force this prefix regardless of Ollama's think:false request field.
    replacement = '<think>\n{{ if and $.IsThinkSet (not $.Think) }}\n</think>\n\n{{ end }}\n{{ end }}\n{{- end }}'
    return template.replace(marker, replacement)


def configure_alias(url, source, target):
    """Reuse installed weights in a distinct model alias without overwriting the source model."""
    if (not isinstance(url, str) or urlsplit(url).scheme not in ('http', 'https') or not urlsplit(url).hostname
            or any(not isinstance(value, str) or not value.strip() for value in (source, target)) or source == target):
        raise ValueError('A service URL and distinct source/target models are required')
    base = url.rstrip('/')
    request = Request(base + '/api/show', data=json.dumps({'model': source}).encode(), headers={'Content-Type': 'application/json'})
    with urlopen(request, timeout=30) as response:
        original = json.load(response)
    if not isinstance(original, dict):
        raise ValueError('Ollama returned invalid model metadata')
    template = checked_template(original.get('template'))
    payload = {'model': target, 'from': source, 'template': template, 'stream': False}
    request = Request(base + '/api/create', data=json.dumps(payload).encode(), headers={'Content-Type': 'application/json'})
    with urlopen(request, timeout=60) as response:
        result = json.load(response)
    if not isinstance(result, dict) or result.get('status') != 'success':
        raise ValueError('Ollama did not confirm creation of the alias')
    return {'source': source, 'target': target, 'status': result['status'],
            'template_sha256': hashlib.sha256(template.encode()).hexdigest()}


def main():
    """Configure an explicitly named local model alias using the existing Ollama API."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', required=True)
    parser.add_argument('--source', required=True)
    parser.add_argument('--target', required=True)
    arguments = parser.parse_args()
    print(json.dumps(configure_alias(arguments.url, arguments.source, arguments.target)))


if __name__ == '__main__':
    main()
