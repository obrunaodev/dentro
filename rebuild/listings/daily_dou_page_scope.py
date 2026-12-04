"""Locate the words an official DOU article owns on ordered printed pages."""
from collections import Counter
from dataclasses import dataclass
import re
import unicodedata


ANCHOR = 8
MAX_OPENING_ANCHOR = 32
HEADING_MIN = 4
HEADING_GAP = 12
JOIN_OVERLAP = 2
CLOSURE = 12
# The longest repeated ending measured so far, 204/2026 of 2026-12-02, becomes unique at 43 words.
MAX_CLOSURE = 64
# Edital Específico 13/CNU of 2026-11-26, the longest act measured so far, has 146,041 words.
MAX_TOKENS = 160000


def tokens(text):
    """Compare source words across PDF punctuation, case and compatibility glyphs."""
    plain = unicodedata.normalize('NFKD', text.casefold())
    return tuple(re.findall(r'[^\W_]+', ''.join(c for c in plain if not unicodedata.combining(c))))


def windows(words, width):
    """Yield each bounded lexical window and its position."""
    return ((index, words[index:index + width]) for index in range(len(words) - width + 1))


def _distinct_ending(article, repeats):
    # Each repeat is a text and the offset where it holds the act's last CLOSURE words; the ending grows leftward
    # until every repeat differs, or None when one still matches at MAX_CLOSURE words.
    width = CLOSURE
    while repeats and width < min(MAX_CLOSURE, len(article)):
        width += 1
        repeats = [(text, offset) for text, offset in repeats
                   if offset + CLOSURE - width >= 0 and text[offset + CLOSURE - width] == article[-width]]
    return None if repeats else article[-width:]


def closing_phrase(article, others=()):
    """Return the act's shortest ending of at least CLOSURE words that neither it nor its section repeats."""
    # A signature can repeat the heading's words, and a table can end two lists with the same row, so the last
    # CLOSURE words may also sit earlier in the act.
    tail = article[-CLOSURE:]
    repeats = [(article, offset) for offset, phrase in windows(article[:-1], CLOSURE) if phrase == tail]
    own = _distinct_ending(article, repeats)
    if own is None:
        raise ValueError('Unique closing phrase required within the logical DOU article')
    # One issuer can print near-identical acts with the same signature on one page (44 and 45/2026 of UFRGS on
    # 2026-12-02), so another act's ending can sit where this act's ending is sought. When no longer ending
    # sets the act apart, its own ending stands, as before.
    shared = [(other, offset) for other in others for offset, phrase in windows(other, CLOSURE) if phrase == tail]
    section = _distinct_ending(article, repeats + shared) if shared else own
    return own if section is None else section


def unique_anchors(words, others=()):
    """Index article phrases that can anchor independently printed evidence once."""
    index = {}
    for offset, phrase in windows(words, ANCHOR):
        index[phrase] = None if phrase in index else offset
    # An issuer often prints near-identical acts side by side, so a phrase another act of the same printed
    # section also contains can sit in that act's text on the page; it anchors nothing.
    shared = {}
    for other in others:
        for offset, phrase in windows(other, ANCHOR):
            if phrase in index:
                shared.setdefault(phrase, []).append((other, offset))
                index[phrase] = None
    prefix = words[:ANCHOR]
    if prefix in index and index[prefix] is None:
        # Later self-citations and other acts' headings can repeat the opening. Only a prefix that no other
        # text continues the same way may reestablish offset zero.
        repeats = [(words, offset) for offset, phrase in windows(words, ANCHOR) if offset and phrase == prefix]
        repeats += shared.get(prefix, [])
        for width in range(ANCHOR + 1, min(MAX_OPENING_ANCHOR, len(words)) + 1):
            prefix = words[:width]
            if all(text[offset:offset + width] != prefix for text, offset in repeats):
                index[prefix] = 0
                break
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


def _printed_words(native):
    # A glyph the PDF sets apart splits a word in two ("v agas", "confe f"); the adjacent pair still prints it.
    words = Counter(native)
    words.update(left + right for left, right in zip(native, native[1:])
                 if left.isalpha() and right.isalpha() and min(len(left), len(right)) <= 2 and len(left + right) >= 4)
    return words


def _displaced_closure(article, native, matches, article_stop):
    printed_words = _printed_words(native)
    # A classification table can print outside the anchored run, before or after it. Every article word from the
    # first anchor to the end is still printed on this page, so the act ends here.
    if not Counter(article[matches[0][0]:]) - printed_words:
        return True
    # Columns can print the body out of anchor order, so the whole anchored span must corroborate it instead.
    body = Counter(article[matches[0][0]:article_stop])
    printed = Counter(native[min(offset for _, offset, _ in matches):
                             max(offset + width for _, offset, width in matches)])
    if sum((body & printed).values()) * 10 < sum(body.values()) * 9:
        return False
    # A tail of CLOSURE words or more printed as one phrase would already carry the literal closing phrase.
    tail = article[article_stop:]
    if not tail or any(phrase == tail for _, phrase in windows(native, len(tail))):
        return True
    # INLABS reads a table row by row and the page may print it column by column, with the signature set apart,
    # so every remaining word must still be printed here once the body's corroborated words are taken out.
    return not Counter(tail) - (printed_words - (body & printed))


def _shortest_run(words, need):
    missing, have, best, left = sum(need.values()), Counter(), None, 0
    for right, word in enumerate(words):
        have[word] += 1
        if have[word] <= need[word]:
            missing -= 1
        while not missing:
            if best is None or right + 1 - left < best[1] - best[0]:
                best = left, right + 1
            have[words[left]] -= 1
            if have[words[left]] < need[words[left]]:
                missing += 1
            left += 1
    return best


def _unanchored_closure(article, native, positions, resume):
    # A table can continue on the next page in another word order, so none of its phrases is printed there as
    # INLABS reads it. The page closes the act when every remaining word is printed on it, and the act owns the
    # shortest run of the page that holds each remaining word printed whole.
    rest = Counter(article[resume:])
    need = rest & Counter(native)
    if sum(need.values()) < CLOSURE or rest - _printed_words(native):
        return None
    start, stop = _shortest_run(native, need)
    return PrintedScope(resume, len(article), start, stop, positions[start][0], positions[stop - 1][1], True)


def _interleaved_opening(article, native, source, offset):
    # The page can print the previous act's signature between a short heading ("EDITAL Nº 321/2026") and the body.
    # The heading opens the act only when it is printed once, and the article's words from the heading's end
    # to the first unique anchor are printed in order right before that anchor, a few words after the heading.
    for heading in range(source, HEADING_MIN - 1, -1):
        lead = source - heading
        if offset < lead or native[offset - lead:offset] != article[heading:source]:
            continue
        found = [at for at, phrase in windows(native, heading) if phrase == article[:heading]]
        if len(found) == 1 and 0 < offset - lead - (found[0] + heading) <= HEADING_GAP:
            return 0, found[0], heading
    return None


def _displaced_heading(article, native, positions, words, source, offset):
    # The PDF can store a heading after the body printed below it ("EDITAL Nº 332/DICS..." after the signature).
    # The heading opens the act when it is printed once on the page, the article's words from the heading's end to
    # the first unique anchor are printed in order right before that anchor, and the heading's last line sits at
    # most one line above the first of those words, over the same column.
    for heading in range(source, HEADING_MIN - 1, -1):
        lead = source - heading
        if offset < lead or native[offset - lead:offset] != article[heading:source]:
            continue
        found = [at for at, phrase in windows(native, heading) if phrase == article[:heading]]
        if len(found) != 1:
            continue
        left = words[positions[found[0]][0]]['bbox']
        last = words[positions[found[0] + heading - 1][1] - 1]['bbox']
        body = words[positions[offset - lead][0]]['bbox']
        # A centred heading can start right of the body's first word (175/PROGEP-UFMS of 2026-12-03), so the column
        # is the body's first line through the first anchor phrase.
        through = positions[min(offset + ANCHOR, len(positions)) - 1][1]
        reach = max(word['bbox'][2] for word in words[positions[offset - lead][0]:through]
                    if word['bbox'][1] < body[3] and body[1] < word['bbox'][3])
        if 0 <= body[1] - last[3] <= last[3] - last[1] and left[0] < reach and body[0] < last[2]:
            return 0, found[0], heading
    return None


def _bounded(article, native, positions, matches, endings, end):
    article_start, print_start, _ = matches[0]
    article_end, print_end, width = matches[-1]
    article_stop, print_stop = article_end + width, print_end + width
    closed = bool(endings)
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
    start = min(offset for _, offset, _ in matches)
    # A displaced heading can be stored after the closing phrase; the act still owns it.
    stop = max(end if endings else 0, max(offset + width for _, offset, width in matches))
    return PrintedScope(article_start, article_stop, print_start, print_stop,
                        positions[start][0], positions[stop - 1][1], closed)


def _lone_before_heading(matches):
    # An earlier act on the first page can print, in its own table, eight words of this act's later text
    # ("completo curso tecnico na area de biologia 01" above EDITAL Nº 437). Printed text gives runs of overlapping
    # phrases; a lone phrase printed before the heading that alone reaches past every other anchor is suspect.
    heading, placed = matches[0][1], {source for source, _, _ in matches}
    lone = [row for row in matches if row[1] < heading and not {row[0] - 1, row[0] + 1} & placed]
    reach = max((row[0] for row in matches if row not in lone), default=0)
    return [row for row in lone if row[0] > reach]


def _within_page(matches, words):
    # A summary table can list cities in the order a much later clause names them (2/2026-IFG of 2026-12-03, 18,946
    # article words apart on a page of 1,364). A page prints roughly its own words of the act, but a stored
    # manifest already places 1,904 article words on a page of 1,603 (223/2026 of 2026-11-17), so only anchors more
    # than twice the page's words apart are taken as coincidence: keep the most anchors that fit in that span.
    best, left = (0, 0), 0
    for right, (source, _, width) in enumerate(matches):
        while source + width - matches[left][0] > 2 * words:
            left += 1
        if right + 1 - left > best[1] - best[0]:
            best = left, right + 1
    return matches[best[0]:best[1]]


def _whole_act(article, native, positions, offset):
    # A short act can share every phrase but its heading with a sibling act of the same section, and print its
    # table in another word order (61 and 62/2026-UFCA of 2026-12-03). The page closes the act when the words
    # printed from its unique heading on are exactly the article's words.
    stop = offset + len(article)
    if stop > len(native) or Counter(native[offset:stop]) != Counter(article):
        return None
    return PrintedScope(0, len(article), offset, stop, positions[offset][0], positions[stop - 1][1], True)


def _printed_closings(native, closing):
    # INLABS can join two printed lines into one word ("RepúblicaPresidente" in 77-MPU of 2026-11-17), so the
    # closing phrase is found by its letters, from one printed word boundary to another.
    target, found = ''.join(closing), []
    for start, word in enumerate(native):
        if not target.startswith(word):
            continue
        joined, stop = word, start + 1
        while len(joined) < len(target) and stop < len(native):
            joined, stop = joined + native[stop], stop + 1
        if joined == target:
            found.append((start, stop))
    return found


def printed_scope(article, anchor_index, native, positions, first, resume=None, words=None, closing=None):
    """Require unique printed opening and closure anchors, then bound this page's support."""
    printed = _printed_closings(native, closing_phrase(article) if closing is None else closing)
    if len(printed) > 1:
        raise ValueError('DOU printed article closure cannot be located unambiguously')
    endings = [start for start, _ in printed]
    end = printed[0][1] if printed else len(native)
    matches = [(source, offset, ANCHOR) for offset, phrase in windows(native[:end], ANCHOR)
               if (source := anchor_index.get(phrase)) is not None]
    if anchor_index.get(article[:ANCHOR]) is None:
        for width in range(ANCHOR + 1, min(MAX_OPENING_ANCHOR, len(article)) + 1):
            prefix = article[:width]
            if anchor_index.get(prefix) == 0:
                matches.extend((0, offset, width) for offset, phrase in windows(native[:end], width)
                               if phrase == prefix)
                break
    counts = Counter(source for source, _, _ in matches)
    matches = sorted(row for row in matches if counts[row[0]] == 1)
    matches = _within_page(matches, len(native))
    displaced = None
    if first and not counts[0] and matches and matches[0][0] < MAX_OPENING_ANCHOR:
        opening = _interleaved_opening(article, native[:end], *matches[0][:2])
        if opening is None and words is not None:
            opening = displaced = _displaced_heading(article, native, positions, words, *matches[0][:2])
        if opening is not None:
            matches.insert(0, opening)
            counts[0] = 1
    if len(matches) < 4 and not first and not counts[0] and resume is not None:
        closing = _unanchored_closure(article, native, positions, resume)
        # None: the page neither places nor closes the act, but most of its words are the act's remaining words,
        # so it can sit between two pages that do. check_join decides once the next placed page is known.
        if closing is not None or sum((Counter(native) & Counter(article[resume:])).values()) * 2 >= len(native):
            return closing
    if first and len(matches) < 4 and counts[0] == 1 and matches[0][0] == 0:
        whole = _whole_act(article, native, positions, matches[0][1])
        if whole is not None:
            return whole
    if len(matches) < 4 or counts[0] != int(first) or first and matches[0][0] != 0:
        raise ValueError('DOU printed page does not establish its place in the exact article')
    lone = _lone_before_heading(matches) if first and displaced is None else []
    if lone and len(matches) - len(lone) >= 4:
        # The page that does not close the act without the lone phrase leaves its words to the next page.
        trimmed = _bounded(article, native, positions, [row for row in matches if row not in lone], endings, end)
        if not trimmed.closure:
            return trimmed
    return _bounded(article, native, positions, matches, endings, end)


def held_closure(article, resume, left_tail, held):
    """Whether held pages, with the last placed page's words after its placed run, print every remaining word."""
    # A closing table can start after the last placed run and fill the next pages in another word order than
    # INLABS reads it, so no single page prints all of it (18/2026 of MAPA, pages 2 to 4 of 2026-11-24).
    return not Counter(article[resume:]) - _printed_words(left_tail + sum(held, ()))


def check_join(article, left, left_words, right, right_words, between=()):
    """Corroborate gaps between unique anchors against the consecutive printed pages, and any pages between them."""
    distance = right.article_start - left.article_stop
    # A page-foot token can equal the next page's first word ("etc. 3" above "3.2.2") and stretch the last anchor
    # by a word or two; a longer overlap means the pages repeat the article.
    if distance < -JOIN_OVERLAP:
        # The printer can repeat a block across a page break (the end of Anexo X and all of Anexo XI of
        # 2/PROGEP/UFMT, on pages 88 and 89 of 2026-11-18). The pages agree only when that block ends the left
        # page's placed words and opens the right page's, printed whole both times, and the right page goes on.
        # A shorter repeat than one anchor phrase is no printed block, only pages that contradict each other.
        repeat = article[right.article_start:left.article_stop]
        if (not ANCHOR <= len(repeat) <= left.print_stop or right.article_stop <= left.article_stop
                or not left_words[left.print_stop - len(repeat):left.print_stop] == repeat
                == right_words[right.print_start:right.print_start + len(repeat)]):
            raise ValueError('DOU printed pages overlap or contradict the logical article order')
        return
    gap = Counter(article[left.article_stop:right.article_start])
    # A table can fill a page in another word order than INLABS reads it, so the page places nothing of its own.
    # It continues the act only when most of its words are the act's words between the two placed pages.
    if any(sum((Counter(page) & gap).values()) * 2 < len(page) for page in between):
        raise ValueError('DOU printed page does not establish its place in the exact article')
    if distance <= 12:
        return
    printed = Counter(left_words[left.print_stop:] + right_words[:right.print_start] + sum(between, ()))
    # Tables can repeat their column labels for hundreds of words. Check those intervening
    # words even when their exact position cannot be determined using a unique phrase.
    if sum((gap & printed).values()) * 10 >= distance * 9:
        return
    # A table can also print its rows in another order than INLABS reads them, inside the run its anchors span
    # (10/UFRA, 1/CESCON/UFOPA, 30/INPA and 7/UFGD of 2026-11-19 to 12-02). Any word of the two pages that their
    # placed intervals do not need can then print the gap.
    spare = ((Counter(left_words) - Counter(article[left.article_start:left.article_stop]))
             + (Counter(right_words) - Counter(article[right.article_start:right.article_stop]))
             + Counter(sum(between, ())))
    if sum((gap & spare).values()) * 10 < distance * 9:
        raise ValueError('DOU consecutive pages do not corroborate the logical continuation')
