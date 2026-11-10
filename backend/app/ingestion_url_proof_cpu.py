"""Revalidate one retained URL proof in a bounded CPU child."""
import json
import sys

from pypdf import PdfReader

from .positional_url_evidence import pinned_pdf, quality_with_url_proof


def main():
    """Regenerate proof from archived bytes without consulting the model."""
    with open(sys.argv[2], 'rb') as source:
        raw = source.read(12 * 1024 * 1024 + 1)
    if len(raw) > 12 * 1024 * 1024:
        raise ValueError('URL proof input exceeds limit')
    saved = json.loads(raw)
    page = saved['page']
    with pinned_pdf(sys.argv[1], saved['digest']) as pinned:
        total = len(PdfReader(pinned).pages)
        if not 1 <= page['page'] <= total <= 10000:
            raise ValueError('Invalid physical page count')
        _, check = quality_with_url_proof(pinned, saved['digest'], page, saved['native'], revalidate=True)
    print(json.dumps({'total_pages': total, 'first_page': page['page']}), flush=True)
    print(json.dumps({'page': page['page'], 'text': '', 'validation': check}), flush=True)


if __name__ == '__main__':
    main()
