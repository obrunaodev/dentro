"""Rank authorized PDF passages with term rarity and page diversity."""
import math
import hashlib
import json
import re
import unicodedata
from collections import Counter
from functools import lru_cache
from pathlib import Path
from .semantic_search import semantic_scores

_STOPWORDS = set('a ao aos as com como da das de do dos e em entre essa esse esta este foi há na nas no nos o os ou para pela pelas pelo pelos por qual quais que se seu seus sua suas um uma quando onde quanto quais the is of on in to and what which'.split())


def terms(text):
    """Normalize search words without letting Portuguese function words dominate retrieval."""
    normalized = ''.join(char for char in unicodedata.normalize('NFKD', text.casefold()) if not unicodedata.combining(char))
    words = []
    for word in re.findall(r'\w+', normalized):
        if len(word) < 2 or word in _STOPWORDS:
            continue
        if word.endswith('oes'):
            word = word[:-3] + 'ao'
        elif len(word) > 4 and word.endswith('s'):
            word = word[:-1]
        words.append(word)
    return words


def document_passages(documents):
    """Yield page-located chunks with stable evidence hashes for search and indexing."""
    if not isinstance(documents, list):
        raise ValueError('Invalid authorized documents')
    for document in documents:
        if not isinstance(document, dict) or any(not isinstance(document.get(key), str) for key in ('id', 'title')) or not isinstance(document.get('pages'), list):
            raise ValueError('Invalid authorized document')
        for page in document['pages']:
            if not isinstance(page, dict) or not isinstance(page.get('text'), str) or 'page' not in page:
                raise ValueError('Invalid authorized page')
            text = page['text'].strip()
            for offset in range(0, len(text), 1600):
                start, end = max(0, offset - 200), min(len(text), offset + 1800)
                # Keep complete layout lines where possible, especially salary table rows.
                if start:
                    boundary = text.find('\n', start, min(offset, len(text)))
                    if boundary != -1:
                        start = boundary + 1
                boundary = text.rfind('\n', offset + 1400, end)
                if end < len(text) and boundary != -1:
                    end = boundary
                chunk = text[start:end]
                if not chunk.strip():
                    continue
                yield {'document_id': document['id'], 'title': document['title'], 'page': page['page'],
                       'text': chunk, 'offset': offset, 'tokens': Counter(terms(chunk)),
                       'evidence': {'start_char': start, 'end_char': end,
                           'text_sha256': hashlib.sha256(chunk.encode()).hexdigest(),
                           **{key: document[key] for key in ('sha256', 'url', 'published_at') if key in document},
                           **{key: page[key] for key in ('extraction_method', 'ocr_confidence') if key in page}},
                       'primary': document.get('is_primary_notice') is True}


@lru_cache(maxsize=1)
def _related_search_terms():
    path = Path(__file__).resolve().parents[1] / 'reference_data/retrieval_terms.json'
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict) or value.get('schema_version') != 1 or not isinstance(value.get('groups'), list):
        raise ValueError('Invalid retrieval vocabulary')
    groups = []
    for group in value['groups']:
        if (not isinstance(group, dict) or not isinstance(group.get('terms'), list)
                or any(not isinstance(term, str) or not term.strip() for term in group['terms'])
                or not isinstance(group.get('source_url'), str) or not group['source_url'].startswith('https://')):
            raise ValueError('Invalid sourced retrieval group')
        groups.append(frozenset(terms(' '.join(group['terms']))))
    return tuple(groups)


def select_passages(question, documents, budget=24000):
    """Search every supplied page and return a bounded, diverse set with original citations."""
    if not isinstance(question, str) or not isinstance(documents, list) or type(budget) is not int or budget < 1000:
        raise ValueError('Invalid passage query')
    query = set(terms(question))
    # Acronym expansion is linguistic; publisher names and user geography never enter the algorithm.
    if 'ti' in query:
        query.update(terms('tecnologia da informação informática sistemas software'))
    related_groups = [group for group in _related_search_terms() if query & group]
    for group in related_groups:
        query.update(group)
    passages = list(document_passages(documents))
    if not passages:
        return []
    frequency = Counter(token for passage in passages for token in passage['tokens'])
    average = sum(sum(passage['tokens'].values()) for passage in passages) / len(passages)
    for passage in passages:
        length = sum(passage['tokens'].values())
        score = 0
        for token in query & passage['tokens'].keys():
            count = passage['tokens'][token]
            rarity = math.log(1 + (len(passages) - frequency[token] + .5) / (frequency[token] + .5))
            score += rarity * count * 2.2 / (count + 1.2 * (.25 + .75 * length / max(average, 1)))
        passage['score'] = score
        passage['intent_matches'] = sum(bool(group & passage['tokens'].keys()) for group in related_groups)
    ranked = sorted(passages, key=lambda passage: (passage['intent_matches'],
                    passage['primary'] if related_groups else False, passage['score']), reverse=True)
    semantic = semantic_scores(question, passages)
    semantic_order = {digest: index for index, digest in enumerate(sorted(semantic, key=semantic.get, reverse=True), 1)}
    lexical_order = {id(passage): index for index, passage in enumerate(ranked, 1)}
    if semantic:
        ranked.sort(key=lambda passage: (passage['intent_matches'], passage['primary'] if related_groups else False,
            1 / (60 + lexical_order[id(passage)]) + (1 / (60 + semantic_order[passage['evidence']['text_sha256']])
                if passage['evidence']['text_sha256'] in semantic_order else 0)), reverse=True)
    has_matches = any(passage['score'] > 0 for passage in ranked)
    selected, used, per_page, seen = [], 0, Counter(), set()
    for passage in ranked:
        key = (passage['document_id'], passage['page'])
        fingerprint = ' '.join(passage['text'].split())
        semantic_rank = semantic_order.get(passage['evidence']['text_sha256'])
        if (fingerprint in seen or per_page[key] >= 2
                or has_matches and passage['score'] == 0 and (semantic_rank is None or semantic_rank > 16)):
            continue
        if used + len(passage['text']) > budget:
            continue
        selected.append({**{key: value for key, value in passage.items() if key not in ('tokens', 'offset', 'primary', 'intent_matches')},
                         'retrieval_mode': 'hybrid' if semantic else 'keyword'})
        used += len(passage['text'])
        per_page[key] += 1
        seen.add(fingerprint)
        if len(selected) >= 16:
            break
    return selected
