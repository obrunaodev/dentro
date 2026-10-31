"""Identify complete opening PDFs by their exact extracted non-whitespace text."""
import hashlib
import unicodedata
from urllib.parse import urlsplit

from .evidence_text import opening_document


def complete_notice_text_hash(document):
    """Hash a complete standalone opening PDF without changing any non-whitespace character."""
    if not isinstance(document, dict):
        raise ValueError('Invalid notice document')
    if document.get('status') != 'extracted' or document.get('kind') not in ('edital', 'notice'):
        return None
    url = document.get('url')
    if not isinstance(url, str) or not (document.get('media_type') == 'application/pdf'
                                       or urlsplit(url).path.casefold().endswith('.pdf')):
        return None
    pages = document.get('pages')
    if not isinstance(pages, list) or not pages or len(pages) >= 1000:
        return None
    previous = 0
    for page in pages:
        if (not isinstance(page, dict) or type(page.get('page')) is not int
                or page['page'] != previous + 1 or page['page'] >= 1000 or not isinstance(page.get('text'), str)
                or not page['text'].strip()):
            return None
        previous = page['page']
    if document.get('truncated') is True or document.get('partial') is True:
        return None
    if not opening_document(document, _normalized):
        return None
    text = ''.join(''.join(page['text'].split()) for page in pages)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _normalized(text):
    folded = ''.join(char for char in unicodedata.normalize('NFKD', text.casefold())
                     if not unicodedata.combining(char))
    return ' '.join(folded.split())
