"""Use the optional internal CPU search service without widening document permissions."""
import json
import math
import os
from urllib.error import URLError
from urllib.request import Request, urlopen


def semantic_scores(question, passages):
    """Score only hashes derived from the caller's authorized document passages."""
    if not isinstance(question, str) or not isinstance(passages, list):
        raise ValueError('Invalid semantic query')
    url = os.environ.get('DENTRO_SEMANTIC_URL')
    if not url:
        return {}
    hashes = list(dict.fromkeys(passage['evidence']['text_sha256'] for passage in passages))
    if len(hashes) > 20000:
        return {}
    request = Request(url.rstrip('/') + '/score', data=json.dumps({'question': question, 'hashes': hashes}).encode(),
                      headers={'Content-Type': 'application/json'})
    try:
        with urlopen(request, timeout=8) as response:
            result = json.load(response)
        scores = result['scores']
        allowed = set(hashes)
        if (not isinstance(scores, dict) or any(key not in allowed or type(value) not in (int, float)
                or not math.isfinite(value) or not -1.001 <= value <= 1.001 for key, value in scores.items())):
            return {}
        return scores
    except (OSError, URLError, ValueError, KeyError, TypeError):
        # Keyword search remains available during indexing or a CPU service restart.
        return {}


def index_passages(passages):
    """Send bounded passage batches to the internal CPU embedding service."""
    if not isinstance(passages, list):
        raise ValueError('Invalid semantic index passages')
    url = os.environ.get('DENTRO_SEMANTIC_URL')
    if not url:
        return
    for start in range(0, len(passages), 16):
        request = Request(url.rstrip('/') + '/index', data=json.dumps({'texts': [
            passage['text'] for passage in passages[start:start + 16]]}).encode(),
            headers={'Content-Type': 'application/json'})
        with urlopen(request, timeout=120) as response:
            result = json.load(response)
        if not isinstance(result, dict) or type(result.get('indexed')) is not int:
            raise ValueError('Invalid semantic index acknowledgement')
