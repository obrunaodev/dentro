"""Rank authorized PDF passages with term rarity and page diversity."""
import math
import json
import re
import unicodedata
from collections import Counter
from functools import lru_cache
from pathlib import Path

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


def _passages(documents):
    for document in documents:
        if not isinstance(document, dict) or any(not isinstance(document.get(key), str) for key in ('id', 'title')) or not isinstance(document.get('pages'), list):
            raise ValueError('Invalid authorized document')
        for page in document['pages']:
            if not isinstance(page, dict) or not isinstance(page.get('text'), str) or 'page' not in page:
                raise ValueError('Invalid authorized page')
            text = page['text'].strip()
            for offset in range(0, len(text), 1600):
                chunk = text[max(0, offset - 200):offset + 1800]
                yield {'document_id': document['id'], 'title': document['title'], 'page': page['page'],
                       'text': chunk, 'offset': offset, 'tokens': Counter(terms(chunk)),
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
    passages = list(_passages(documents))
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
    has_matches = any(passage['score'] > 0 for passage in ranked)
    selected, used, per_page, seen = [], 0, Counter(), set()
    for passage in ranked:
        key = (passage['document_id'], passage['page'])
        fingerprint = ' '.join(passage['text'].split())
        if fingerprint in seen or per_page[key] >= 2 or has_matches and passage['score'] == 0:
            continue
        if used + len(passage['text']) > budget:
            continue
        selected.append({key: value for key, value in passage.items() if key not in ('tokens', 'offset', 'primary', 'intent_matches')})
        used += len(passage['text'])
        per_page[key] += 1
        seen.add(fingerprint)
        if len(selected) >= 16:
            break
    return selected
