"""Compare the organizer's opening to the table changes authorized by a signed amendment."""

from collections import Counter
import re
from unicodedata import normalize

from rebuild.blind.handoff_html import normalized


_SCALAR = re.compile(r'\d+(?:[.,]\d+)*(?:h|%)?')
_TABLE = re.compile(r'\bTABELA\s+(\d+(?:\.\d+)*)\b', re.I)
_ATTRIBUTION = re.compile(r'\s+altera[çc][ãa]o oriunda da retifica[çc][ãa]o n[.º°o\s]*(\d{1,4})\.', re.I)
_VACANCY_HEADERS = re.compile(r'CARGO REQUISITO CHS ((?:(?:AC|PcD|PP|IND|QLS)(?: \(\d+%\))? )+)VENCIMENTO\b', re.I)
_VACANCY = r'(?:\d+(?: \+ CR)?|CR|[-–])'


def page_text(page):
    """Fold layout whitespace while preserving material text, accents and capitalization."""
    if not isinstance(page, str) or len(page) > 100000:
        raise ValueError('Bounded PDF page text required')
    return ' '.join(normalize('NFC', page).split())


def _changed_cells(old, new):
    if len(old) != len(new) or len(old) > 16000:
        raise ValueError('Consolidation changes text outside paired official table cells')
    changes = {i for i, (a, b) in enumerate(zip(old, new)) if a != b}
    if any(not _SCALAR.fullmatch(old[i]) or not _SCALAR.fullmatch(new[i]) for i in changes):
        raise ValueError('Consolidation has an unsupported nonnumeric change')
    return changes


def _tables(text):
    parts = _TABLE.split(text)
    ids = parts[1::2]
    if len(set(ids)) != len(ids):
        raise ValueError('Repeated table headings make cell positions ambiguous')
    return parts[0], dict(zip(ids, parts[2::2]))


def _comparable_cells(table, signed):
    # A reduced amendment can omit the opening's unchanged vacancy columns. Their
    # count, location and row values must be explicit on both opening versions.
    header = _VACANCY_HEADERS.search(table)
    if not header or not signed.upper().startswith('CARGO REQUISITO CHS VENCIMENTO '):
        return table, ()
    labels = re.findall(r'\b(?:AC|PcD|PP|IND|QLS)\b', header[1], re.I)
    if len(set(labels)) != len(labels):
        raise ValueError('Repeated vacancy column in opening')
    row = re.compile(r'(?<=\d[hH]) ((?:' + _VACANCY + r' ){' + str(len(labels)) + r'})(?=Inicial: R\$ )', re.I)
    tail = table[header.end():]
    vacancies = tuple(row.findall(tail))
    return table[:header.start(1)] + table[header.end(1):header.end()] + row.sub(' ', tail), (header[1], vacancies)


def _match_cells(earlier, later, official):
    before, after = official
    _changed_cells(before.split(), after.split())
    old, old_vacancies = _comparable_cells(earlier, before)
    new, new_vacancies = _comparable_cells(later, after)
    # Require the complete signed header, roles and cell labels in one contiguous
    # block. A subsequence can pair a role with the same number on a later row.
    old = ' ' + old.strip() + ' '
    new = ' ' + new.strip() + ' '
    block = ' ' + before + ' '
    if old_vacancies != new_vacancies or old.count(block) != 1 or old.replace(block, ' ' + after + ' ') != new:
        raise ValueError('Changed role or column differs from the signed amendment')


def _contrasts(amendment):
    contrasts = {}
    for page in amendment:
        page = page_text(page)
        first = re.split(r'\bITEM ORIGIN[ÁA]RIO\b', page, flags=re.I)
        if len(first) == 1 and not re.search(r'\bITEM RETIFICADO\b', page, re.I):
            continue
        if len(first) != 2 or len(parts := re.split(r'\bITEM RETIFICADO\b', first[1], flags=re.I)) != 2:
            raise ValueError('Official before-and-after sections are ambiguous')
        left, prior = _tables(parts[0])
        right, current = _tables(re.split(r'\bMedidas complementares:', parts[1], flags=re.I)[0])
        if left.strip() != right.strip() or list(prior) != list(current) or prior.keys() & contrasts.keys():
            raise ValueError('Official before-and-after table identities disagree')
        for key in prior:
            contrasts[key] = prior[key].strip(), current[key].strip()
    return {key: pair for key, pair in contrasts.items() if pair[0] != pair[1]}


def compare_table_version(original, consolidated, amendment, amendment_number):
    """Require each changed table to reproduce the full signed row and column context."""
    if not original or len(original) != len(consolidated) or type(amendment_number) is not int:
        raise ValueError('Consolidation page count or amendment number differs')
    contrasts = _contrasts(amendment)
    applied = set()
    for earlier, later in zip(original, consolidated):
        first, second = page_text(earlier), page_text(later)
        if first == second:
            continue
        left, old = _tables(first)
        right, new = _tables(second)
        if left != right or list(old) != list(new):
            raise ValueError('Consolidation changed material outside the signed amendment tables')
        for key, table in old.items():
            if table == new[key]:
                continue
            marker = _ATTRIBUTION.match(new[key])
            if key in applied or key not in contrasts or not marker or int(marker[1]) != amendment_number:
                raise ValueError('Changed table lacks its distinct signed amendment attribution')
            _match_cells(table, new[key][marker.end():], contrasts[key])
            applied.add(key)
    if not applied or applied != contrasts.keys():
        raise ValueError('Consolidated changes lack the complete official amendment table')


def compare_visible_changes(original, consolidated, raw_original, raw_consolidated):
    """Require the same changes on each physical page in reading order and in PDF object order."""
    if len({len(original), len(consolidated), len(raw_original), len(raw_consolidated)}) != 1:
        raise ValueError('Inconsistent PDF page count')
    for pages in zip(original, consolidated, raw_original, raw_consolidated):
        deltas = []
        for earlier, later in (pages[:2], pages[2:]):
            left, right = page_text(earlier), page_text(later)
            if left == right:
                deltas.append(Counter())
                continue
            before = left.split()
            after = _ATTRIBUTION.sub('', right).split()
            deltas.append(Counter((before[i], after[i]) for i in _changed_cells(before, after)))
        if deltas[0] != deltas[1]:
            raise ValueError('Visible changes differ from the signed table cells on this page')


def same_amendment(archived, offered, signed):
    """Accept identical page text or a single identified signing annotation on the last page."""
    if not archived or len(archived) != len(offered):
        return False
    left, right = list(map(page_text, archived)), list(map(page_text, offered))
    if left == right:
        return True
    if left[:-1] != right[:-1]:
        return False
    marker = 'Assinado de forma digital por '
    prefix, sep, annotated = left[-1].partition(marker)
    if not sep or not right[-1].startswith(prefix):
        return False
    tail = right[-1][len(prefix):]
    if len(tail) < 24 or not annotated.endswith(tail):
        return False
    stamp = normalized(annotated[:-len(tail)])
    name = re.match(r"([a-z'-]+(?: [a-z'-]+){1,8}?) (?:presidente|prefeit[oa])\b", normalized(tail))
    fields = re.fullmatch(r"([a-z ':0-9-]+) dados: " + re.escape(signed.replace('-', '.')) +
                          r" \d{2}:\d{2}:\d{2} ([a-z ':0-9-]*?)[+-]\d{2}'\d{2}'", stamp)
    if not name or not fields or len(stamp) > 320:
        return False
    words = Counter(re.findall(r'[a-z]+', fields[1] + ' ' + fields[2]))
    printed = Counter(name[1].split())
    # Numeric material outside the named signer's CPF is never an annotation.
    for field in (fields[1], fields[2]):
        if not re.fullmatch(r"[a-z '-]*", re.sub(r'(?<=[a-z]):[0-9]{11}\b', '', field)):
            return False
    return words in (printed, printed + printed)
