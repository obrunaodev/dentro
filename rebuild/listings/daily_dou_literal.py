"""Locate exact act-owned evidence in the retained printed DOU words."""
from rebuild.listings.daily_dou_page_scope import ANCHOR, printed_tokens, tokens, unique_anchors, windows


def _next_line(words, start, stop):
    left, top, _, bottom = words[start]['bbox']
    _, last_top, right, _ = words[stop - 1]['bbox']
    if abs(top - last_top) > 1.5 or bottom <= top:
        return ()
    # Keep the continuation within the horizontal extent of its first line, excluding
    # neighboring table columns even when Poppler interleaves their reading order.
    below = [(index, word['bbox'][1]) for index, word in enumerate(words)
             if index >= stop and word['bbox'][0] >= left - 1.5 and word['bbox'][2] <= right + 1.5
             and 1.5 < word['bbox'][1] - top <= 1.8 * (bottom - top)]
    if not below:
        return ()
    first = min(y for _, y in below)
    return tuple(index for index, y in below if y - first <= 1.5)


def _selected_tokens(words, indices):
    return printed_tokens([words[index] for index in indices])[0]


def _locations(words, wanted):
    native, positions = printed_tokens(words)
    direct = [tuple(range(positions[offset][0], positions[offset + len(wanted) - 1][1]))
              for offset, phrase in windows(native, len(wanted)) if phrase == wanted]
    if direct:
        return direct
    for length in range(len(wanted) - 1, 3, -1):
        wrapped = []
        for offset, phrase in windows(native, length):
            if phrase != wanted[:length]:
                continue
            start, stop = positions[offset][0], positions[offset + length - 1][1]
            tail = _next_line(words, start, stop)
            if tail and _selected_tokens(words, tail) == wanted[length:]:
                wrapped.append((*range(start, stop), *tail))
        if wrapped:
            return wrapped
    return []


def _role_in_scope(record, words, article, wanted):
    scope = record['scope']
    owned = article[scope['article_start']:scope['article_stop']]
    occurrences = [index for index, phrase in windows(owned, len(wanted)) if phrase == wanted]
    if not occurrences:
        return []
    start, stop = scope['start'], scope['stop']
    selected = words[start:stop]
    native, positions = printed_tokens(selected)
    index = unique_anchors(owned)
    anchors = [(source, positions[offset][0]) for offset, phrase in windows(native, ANCHOR)
               if (source := index.get(phrase)) is not None]

    # A shared caption is only article-owned where its nearby printed words also
    # identify the same portion of the logical act.
    def corroborated(match):
        return any(match[0] - 32 <= printed <= match[-1] + 32
                   and any(offset - 32 <= source <= offset + len(wanted) + 32
                           and (source < offset or source + ANCHOR > offset + len(wanted))
                           for offset in occurrences)
                   for source, printed in anchors)

    return [[start + index for index in match] for match in _locations(selected, wanted)
            if _selected_tokens(selected, match) == wanted and corroborated(match)]


def literal_proof(candidate, literal, *, page=None):
    """Find an article literal on one validated relative page, preserving its native word indices."""
    if type(candidate) is not dict or type(literal) is not str or not 1 <= len(literal) <= 2048:
        raise ValueError('One bounded literal and complete DOU candidate are required')
    wanted, article = tokens(literal), tokens(candidate['article_text'])
    if not 2 <= len(wanted) <= 160 or (page is not None and (type(page) is not int or page < 1)):
        raise ValueError('Bounded DOU literal and relative page required')
    results = []
    for record, words in zip(candidate['manifest']['pages'], candidate['native_words'], strict=True):
        if page is not None and page != record['page']:
            continue
        locations = _role_in_scope(record, words, article, wanted)
        if locations:
            # Repeated identical captions on the same reviewed page describe one literal.
            results.append((record, min(locations)))
    if len(results) != 1:
        raise ValueError('Literal does not resolve to one article-owned printed DOU page')
    record, indices = results[0]
    return {'page': record['page'], 'printed_page': record['printed_page'],
            'sha256': record['sha256'], 'start': indices[0], 'stop': indices[-1] + 1,
            'word_indexes': indices}
