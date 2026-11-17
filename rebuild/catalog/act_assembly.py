"""Identify scoped acts from bounded native evidence supplied by a trusted reader."""

from dataclasses import dataclass
import re


MAX_PAGES = 8
MAX_WORDS = 12_000
MAX_TEXT_BYTES = 256 * 1024
MAX_ACTS = 32
MAX_ANCHOR_WORDS = 32
SHA256 = re.compile(r'[0-9a-f]{64}')


@dataclass(frozen=True)
class NativeSource:
    """Retain the current receipt separately from the immutable observed bytes."""

    source_key: str
    origin_id: str
    receipt_binding: str
    document_digest: str
    run_id: str


@dataclass(frozen=True)
class NativePage:
    """A complete native word sequence in original tool order for one PDF page."""

    page: int
    candidate_id: str
    decision_id: str
    words: tuple[str, ...]


@dataclass(frozen=True)
class ActBoundary:
    """Exact reviewed first and last anchors on their original PDF pages."""

    first_page: int
    first_words: tuple[str, ...]
    last_page: int
    last_words: tuple[str, ...]


@dataclass(frozen=True)
class ActSpan:
    """Half-open original native word coordinates and the immutable decision they cite."""

    page: int
    start: int
    stop: int
    candidate_id: str
    decision_id: str
    words: tuple[str, ...]


@dataclass(frozen=True)
class ActEvidence:
    """One contiguous candidate act supported by the nominated source spans."""

    source: NativeSource
    spans: tuple[ActSpan, ...]


@dataclass(frozen=True)
class Assembly:
    """A supported candidate or a pending boundary with its reason."""

    boundary: ActBoundary
    act: ActEvidence | None
    reason: str | None


def _words(words, limit):
    return (type(words) is tuple and 0 < len(words) <= limit
            and all(type(word) is str and 0 < len(word) <= 512
                    and not any(char.isspace() or ord(char) < 32 or 0xd800 <= ord(char) <= 0xdfff
                                or char == '\ufffd' for char in word) for word in words))


def _valid_page(page):
    return type(page) is int and 1 <= page <= 2000


def _digest(value):
    return type(value) is str and bool(SHA256.fullmatch(value))


def _inputs(source, pages, boundaries):
    if (type(source) is not NativeSource or type(source.source_key) is not str
            or not 1 <= len(source.source_key) <= 128 or not source.source_key.isprintable()
            or not all(_digest(value) for value in (source.origin_id, source.receipt_binding,
                                                   source.document_digest, source.run_id))):
        raise ValueError('Bounded native source receipt required')
    if (type(pages) is not tuple or len(pages) > MAX_PAGES
            or any(type(page) is not NativePage or not _valid_page(page.page)
                   or not _digest(page.candidate_id) or not _digest(page.decision_id)
                   or not _words(page.words, MAX_WORDS) for page in pages)):
        raise ValueError('Bounded complete native pages required')
    if len({page.page for page in pages}) != len(pages) or sum(len(page.words) for page in pages) > MAX_WORDS:
        raise ValueError('Unique native pages within the total word budget required')
    if sum(len(word.encode()) for page in pages for word in page.words) > MAX_TEXT_BYTES:
        raise ValueError('Native page text exceeds the total byte budget')
    if (type(boundaries) is not tuple or not 1 <= len(boundaries) <= MAX_ACTS
            or any(type(boundary) is not ActBoundary or not _valid_page(boundary.first_page)
                   or not _valid_page(boundary.last_page) or not 0 <= boundary.last_page - boundary.first_page < MAX_PAGES
                   or not _words(boundary.first_words, MAX_ANCHOR_WORDS)
                   or not _words(boundary.last_words, MAX_ANCHOR_WORDS) for boundary in boundaries)):
        raise ValueError('Bounded exact act boundaries required')


def _anchor_offsets(words, anchor):
    matches = []
    size = len(anchor)
    for index in range(len(words) - size + 1):
        if words[index:index + size] == anchor:
            matches.append(index)
            if len(matches) == 2:
                break
    return matches


def _assemble(source, by_page, boundary):
    pages = range(boundary.first_page, boundary.last_page + 1)
    if any(page not in by_page for page in pages):
        return Assembly(boundary, None, 'native_page_missing')
    first, last = boundary.first_page, boundary.last_page
    starts = _anchor_offsets(by_page[first].words, boundary.first_words)
    ends = _anchor_offsets(by_page[last].words, boundary.last_words)
    if len(starts) != 1 or len(ends) != 1:
        return Assembly(boundary, None, 'anchor_missing_or_ambiguous')
    start, end = starts[0], ends[0]
    if first == last and end < start + len(boundary.first_words):
        return Assembly(boundary, None, 'anchors_out_of_order')
    spans = []
    for number in pages:
        page = by_page[number]
        left = start if number == first else 0
        right = end + len(boundary.last_words) if number == last else len(page.words)
        spans.append(ActSpan(number, left, right, page.candidate_id, page.decision_id, page.words[left:right]))
    return Assembly(boundary, ActEvidence(source, tuple(spans)), None)


def _bounds(assembly):
    first, last = assembly.act.spans[0], assembly.act.spans[-1]
    return (first.page, first.start), (last.page, last.stop)


def assemble_acts(source, pages, boundaries):
    """Resolve unique reviewed boundaries and hold all candidates sharing words."""
    _inputs(source, pages, boundaries)
    by_page = {page.page: page for page in pages}
    results = [_assemble(source, by_page, boundary) for boundary in boundaries]
    ranges = {index: _bounds(result) for index, result in enumerate(results) if result.act is not None}
    for index, (start, stop) in ranges.items():
        if any(other != index and start < other_stop and other_start < stop
               for other, (other_start, other_stop) in ranges.items()):
            results[index] = Assembly(results[index].boundary, None, 'overlapping_act_boundaries')
    return tuple(results)
