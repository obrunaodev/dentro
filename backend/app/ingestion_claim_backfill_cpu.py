"""Read one archived institutional page for authorization claims in a CPU turn."""
import json
import sys

from .ingestion_authorization_quantity import authorization_quantities
from .ingestion_lead_links import lead_projection


def main():
    """Extract bounded claims from a previously verified scoped HTML archive."""
    with open(sys.argv[1], 'rb') as handle:
        body = handle.read(10 * 1024 * 1024 + 1)
    projection = lead_projection(body, sys.argv[2], json.loads(sys.argv[3]), json.loads(sys.argv[4]), json.loads(sys.argv[5]))
    if projection is None or not isinstance(projection.get('text'), str) or len(projection['text']) > 100000:
        raise ValueError('Archived institutional content is unavailable')
    print(json.dumps({'claims': authorization_quantities(projection['text'])}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
