"""Bind an operator's reading order to exact original native word ranges."""
from dataclasses import asdict, dataclass, replace

from rebuild.extraction.queue import StaleWork
from rebuild.core.encoding import canonical, digest
from rebuild.catalog.act_assembly import MAX_PAGES, MAX_WORDS, NativeSource, _digest, _words


MAX_FRAGMENTS = 64
_MAX_ANNEXES = 16


@dataclass(frozen=True)
class WordRange:
    """Select half-open native word offsets and preserve the reviewed act or annex order."""

    page: int
    start: int
    stop: int
    part: int
    candidate_id: str
    decision_id: str
    decision_digest: str


@dataclass(frozen=True)
class ReviewLocators:
    """Select one exact origin receipt and its ordered native ranges."""

    receipt_binding: str
    fragments: tuple[WordRange, ...]

    @property
    def page_bounds(self):
        """Return the inclusive original PDF page bounds."""
        pages = [fragment.page for fragment in self.fragments]
        return min(pages), max(pages)


def _range(value):
    fields = {'page', 'start', 'stop', 'part', 'candidate_id', 'decision_id', 'decision_digest'}
    if (type(value) is not dict or set(value) != fields
            or any(type(value[key]) is not int for key in ('page', 'start', 'stop', 'part'))
            or not 1 <= value['page'] <= 2000 or not 0 <= value['start'] < value['stop'] <= MAX_WORDS
            or not 0 <= value['part'] <= _MAX_ANNEXES
            or not all(_digest(value[key]) for key in ('candidate_id','decision_id','decision_digest'))):
        raise ValueError('Bounded exact original word-range locators required')
    return WordRange(**value)


def _normalize(fragments):
    selected, by_page = [], {}
    for item in fragments:
        existing = by_page.setdefault(item.page, [])
        if any(not _same_candidate(item, old) or item.start < old.stop and old.start < item.stop for old in existing):
            raise ValueError('One review cannot reuse words or combine competing native checkpoints')
        existing.append(item)
        if selected and _same_candidate(selected[-1], item) and selected[-1].part == item.part and selected[-1].stop == item.start:
            selected[-1] = replace(selected[-1], stop=item.stop)
        else:
            selected.append(item)
    return tuple(selected)


def _same_candidate(left, right):
    return (left.page, left.candidate_id, left.decision_id, left.decision_digest) == (
        right.page, right.candidate_id, right.decision_id, right.decision_digest)


def reviewed_locators(value):
    """Validate a versioned reference-only review and canonicalize adjacent fragments."""
    if (type(value) is not dict or set(value) != {'version','receipt_binding','fragments'}
            or type(value['version']) is not int or value['version'] != 1 or not _digest(value['receipt_binding'])
            or type(value['fragments']) is not list or not 1 <= len(value['fragments']) <= MAX_FRAGMENTS):
        raise ValueError('Versioned reviewed scope locators required')
    fragments = tuple(_range(item) for item in value['fragments'])
    pages = {item.page for item in fragments}
    parts = [item.part for item in fragments]
    if (max(pages) - min(pages) >= MAX_PAGES or len(pages) != max(pages) - min(pages) + 1
            or sum(item.stop - item.start for item in fragments) > MAX_WORDS
            or parts != sorted(parts) or set(parts) != set(range(parts[-1] + 1))):
        raise ValueError('Review requires a bounded continuous page window and ordered act body and annexes')
    return ReviewLocators(value['receipt_binding'], _normalize(fragments))


def bind_scope(snapshot, locators):
    """Derive reviewed words from the exact native checkpoint and receipt without caller-supplied text."""
    source = NativeSource(**snapshot['source'])
    if source.receipt_binding != locators.receipt_binding:
        raise StaleWork('Reviewed scope has a different current acquired receipt')
    pages = {page['page']: page for page in snapshot['pages']}
    resolved = []
    for item in locators.fragments:
        page = pages.get(item.page)
        if page is None or page['state'] != 'native_evidence':
            raise StaleWork('Reviewed scope requires usable native evidence for every nominated page')
        if (page['candidate_id'], page['decision_id'], page['decision_digest']) != (
                item.candidate_id, item.decision_id, item.decision_digest) or item.stop > len(page['words']):
            raise StaleWork('Reviewed word range differs from the native checkpoint')
        words = page['words'][item.start:item.stop]
        if not _words(tuple(word['text'] for word in words), MAX_WORDS):
            raise ValueError('Reviewed scope includes ambiguous native word tokens')
        resolved.append({**asdict(item), 'words': words})
    proof = {'version': 1, 'source': asdict(source), 'native_policy_revision': snapshot['native_policy_revision'],
             'fragments': [asdict(item) for item in locators.fragments], 'ordered_word_digest': digest(canonical(resolved))}
    return proof, resolved


def scope_identity(document_digest, locators):
    """Identify physical scope independently of the native policy or source receipt."""
    positions = [[item.page,item.candidate_id,item.part,item.start,item.stop] for item in locators.fragments]
    return digest(canonical([1,document_digest,positions]))


def conflicts(left, right):
    """Hold overlapping word claims or native candidates whose page coordinates cannot be compared."""
    return any(a.page == b.page and (a.candidate_id != b.candidate_id or a.start < b.stop and b.start < a.stop)
               for a in left.fragments for b in right.fragments)
