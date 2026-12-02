"""Locate the words an official DOU article owns on ordered printed pages."""
from collections import Counter
from dataclasses import dataclass
import re
import unicodedata


ANCHOR = 8
CLOSURE = 12
MAX_TOKENS = 60000


def tokens(text):
    """Compare source words across PDF punctuation, case and compatibility glyphs."""
    plain = unicodedata.normalize('NFKD', text.casefold())
    return tuple(re.findall(r'[^\W_]+', ''.join(c for c in plain if not unicodedata.combining(c))))


def windows(words, width):
    """Yield each bounded lexical window and its position."""
    return ((index, words[index:index + width]) for index in range(len(words) - width + 1))


def unique_anchors(words):
    """Index article phrases that can anchor independently printed evidence once."""
    index = {}
    for offset, phrase in windows(words, ANCHOR):
        index[phrase] = None if phrase in index else offset
    return index


@dataclass(frozen=True)
class PrintedScope:
    """Relate the observed word envelope to the supported logical article interval."""
    article_start: int
    article_stop: int
    print_start: int
    print_stop: int
    start: int
    stop: int
    closure: bool


def _touching_letters(left, right):
    a, b = left['bbox'], right['bbox']
    return (left['text'].isalpha() and right['text'].isalpha()
            and abs(a[1] - b[1]) <= 0.1 and abs(a[3] - b[3]) <= 0.1 and abs(a[2] - b[0]) <= 0.15)


def printed_tokens(words):
    """Preserve native indices, including glyph fragments printed as one word."""
    lexemes, positions = [], []
    start = 0
    while start < len(words):
        stop = start + 1
        while stop < len(words) and _touching_letters(words[stop - 1], words[stop]):
            stop += 1
        text = ''.join(word['text'] for word in words[start:stop])
        for lexeme in tokens(text):
            lexemes.append(lexeme)
            positions.append((start, stop))
        start = stop
    return tuple(lexemes), tuple(positions)


def _displaced_closure(article, native, matches, article_stop):
    # Columns can print the body out of anchor order, so the whole anchored span must corroborate it instead.
    body = Counter(article[matches[0][0]:article_stop])
    offsets = [offset for _, offset in matches]
    printed = Counter(native[min(offsets):max(offsets) + ANCHOR])
    if sum((body & printed).values()) * 10 < sum(body.values()) * 9:
        return False
    # A tail of CLOSURE words or more printed as one phrase would already carry the literal closing phrase.
    tail = article[article_stop:]
    if not tail or any(phrase == tail for _, phrase in windows(native, len(tail))):
        return True
    # INLABS reads a table row by row and the page may print it column by column, with the signature set apart,
    # so every remaining word must still be printed here once the body's corroborated words are taken out.
    return not Counter(tail) - (Counter(native) - (body & printed))


def printed_scope(article, anchor_index, native, positions, first):
    """Require unique printed opening and closure anchors, then bound this page's support."""
    endings = [offset for offset, phrase in windows(native, CLOSURE) if phrase == article[-CLOSURE:]]
    closed = bool(endings)
    if len(endings) > 1:
        raise ValueError('DOU printed article closure cannot be located unambiguously')
    end = endings[0] + CLOSURE if endings else len(native)
    matches = [(source, offset) for offset, phrase in windows(native[:end], ANCHOR)
               if (source := anchor_index.get(phrase)) is not None]
    counts = Counter(source for source, _ in matches)
    matches = sorted((source, offset) for source, offset in matches if counts[source] == 1)
    if len(matches) < 4 or counts[0] != int(first) or first and matches[0][0] != 0:
        raise ValueError('DOU printed page does not establish its place in the exact article')
    (article_start, print_start), (article_end, print_end) = matches[0], matches[-1]
    article_stop, print_stop = article_end + ANCHOR, print_end + ANCHOR
    if endings:
        # The next edital may reproduce much of the article's language on the same page.
        # The complete literal closing phrase, not a shorter shared anchor, ends the act.
        article_stop, print_stop = len(article), end
    elif _displaced_closure(article, native, matches, article_stop):
        # The INLABS text ends with the signature block or a short annex, which the printed page often sets apart
        # from the body, so the literal closing phrase never appears. The body is printed on this page up to
        # its last words, and the remaining words are printed on this page too, so the act ends here.
        closed, article_stop = True, len(article)
    elif article_stop == len(article):
        raise ValueError('DOU printed continuation lacks the complete article closure')
    start = min(offset for _, offset in matches)
    stop = end if endings else max(offset for _, offset in matches) + ANCHOR
    return PrintedScope(article_start, article_stop, print_start, print_stop,
                        positions[start][0], positions[stop - 1][1], closed)


def check_join(article, left, left_words, right, right_words):
    """Corroborate gaps between unique anchors against the consecutive printed pages."""
    distance = right.article_start - left.article_stop
    if distance < 0:
        raise ValueError('DOU printed pages overlap or contradict the logical article order')
    if distance <= 12:
        return
    gap = Counter(article[left.article_stop:right.article_start])
    printed = Counter(left_words[left.print_stop:] + right_words[:right.print_start])
    # Tables can repeat their column labels for hundreds of words. Check those intervening
    # words even when their exact position cannot be determined using a unique phrase.
    if sum((gap & printed).values()) * 10 < distance * 9:
        raise ValueError('DOU consecutive pages do not corroborate the logical continuation')
