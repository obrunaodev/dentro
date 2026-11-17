"""Match personal preferences against cited facts for one exact offering."""
from dataclasses import dataclass
import re
import unicodedata

from rebuild.accounts.validation import CAREERS


CAREER_IDS = tuple(group['id'] for group in CAREERS['groups'])
_ADMITTED = frozenset({'concurso_estatutario', 'concurso_celetista'})
_ADMISSION = _ADMITTED | {'processo_seletivo_simplificado', 'non_concurso'}
_FIELDS = ('title', 'specialty', 'role_table_complete', 'ti_excluded', 'career', 'territory', 'admission')
_TITLE_SUFFIX = re.compile(r'(?:classe|nivel|referencia|padrao) [a-z0-9]{1,12}')


def _id(value):
    return type(value) is str and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}', value) is not None


def _words(value):
    normalized = ''.join(char for char in unicodedata.normalize('NFKD', value.casefold())
                         if not unicodedata.combining(char))
    return ' '.join(re.findall(r'[^\W_]+', normalized))


def _role_text(value):
    return type(value) is str and 1 <= len(value) <= 500 and value.isprintable() and bool(_words(value))


def _terms(value):
    if type(value) is not list or not 1 <= len(value) <= 512 or any(not _role_text(term) for term in value):
        raise ValueError('Bounded sourced IT terms required')
    return frozenset(map(_words, value))


def _alternatives(phrases):
    ordered = sorted(phrases, key=lambda phrase: (-len(phrase), phrase))
    return '|'.join(map(re.escape, ordered))


@dataclass(frozen=True)
class ItVocabulary:
    """Use reviewed lexical evidence separately for a title and linked specialty."""

    titles: frozenset[str]
    specialties: frozenset[str]
    generic_designation: re.Pattern
    negative_designation: re.Pattern
    ambiguous_titles: frozenset[str]
    excluded_examples: frozenset[str]


def it_vocabulary(reference):
    """Compile an explicitly supplied, upstream-verified copy of the sourced v1 vocabulary."""
    if (type(reference) is not dict or type(reference.get('schema_version')) is not int
            or reference['schema_version'] != 1 or type(reference.get('policy')) is not dict):
        raise ValueError('Versioned sourced IT reference required')
    policy = reference['policy']
    generic = _terms(policy.get('generic_role_families'))
    ambiguous = _terms(policy.get('ambiguous_aliases'))
    exclusions = _terms(policy.get('excluded_examples'))
    named = _terms(policy.get('specialties')) - generic
    title_terms = _terms(reference.get('role_terms')) | _terms(policy.get('additional_titles'))
    titles = title_terms - generic - ambiguous - exclusions
    if not named or not titles:
        raise ValueError('Sourced title and specialty terms are both required')
    families, specialties = _alternatives(generic), _alternatives(named)
    designation = re.compile(rf'(?:{families})(?: (?:de|da|do|em))? (?:{specialties})')
    negative = re.compile(rf'(?<!\w)(?:exceto|sem especialidade(?: de| em)?) (?:{specialties})$')
    return ItVocabulary(titles, named, designation, negative, ambiguous, exclusions)


@dataclass(frozen=True)
class Territory:
    """Use registry IDs for federal workplace or state/municipal jurisdiction."""

    level: str
    uf: str
    municipality: str | None = None

    def __post_init__(self):
        if (type(self.level) is not str or self.level not in ('federal', 'state', 'municipal')
                or type(self.uf) is not str or not re.fullmatch(r'[0-9]{2}', self.uf)
                or self.municipality is not None and (type(self.municipality) is not str
                    or not re.fullmatch(r'[0-9]{7}', self.municipality)
                    or self.municipality[:2] != self.uf)):
            raise ValueError('Invalid sourced territory')


@dataclass(frozen=True)
class ReviewedFact:
    """Carry one typed finding whose scope and citation were verified upstream."""

    offering_id: str
    citation_id: str
    field: str
    value: str | Territory | bool | tuple[str, bool]

    def __post_init__(self):
        if (not _id(self.offering_id) or not _id(self.citation_id)
                or type(self.field) is not str or self.field not in _FIELDS):
            raise ValueError('Exact offering and cited finding required')
        if not _valid_fact(self.field, self.value):
            raise ValueError('Invalid reviewed finding')


def _valid_fact(field, value):
    if field in ('title', 'specialty'):
        return _role_text(value)
    if field == 'role_table_complete':
        return type(value) is bool
    if field == 'ti_excluded':
        return value is True
    if field == 'territory':
        return type(value) is Territory
    if field == 'admission':
        return type(value) is str and value in _ADMISSION
    return (type(value) is tuple and len(value) == 2 and type(value[0]) is str
            and value[0] in CAREER_IDS and value[0] != 'ti' and type(value[1]) is bool)


@dataclass(frozen=True)
class Preference:
    """Select a union of approved career IDs within the explicit territory filters."""

    careers: tuple[str, ...]
    territories: tuple[Territory, ...]

    def __post_init__(self):
        if (type(self.careers) is not tuple or len(self.careers) > len(CAREER_IDS)
                or any(type(group) is not str or group not in CAREER_IDS for group in self.careers)
                or len(self.careers) != len(set(self.careers))
                or type(self.territories) is not tuple or len(self.territories) > 64
                or any(type(territory) is not Territory for territory in self.territories)):
            raise ValueError('Invalid preference filters')


@dataclass(frozen=True)
class RoleMatch:
    """Report verified labels and the independent admission and preference decisions."""

    offering_id: str
    career_groups: tuple[str, ...]
    it_status: str
    career_match: str
    territorial_match: str
    admission: str
    match: str


def _it_title(title, vocabulary):
    parts = list(map(_words, re.split(r'\s+[-–—]\s+', title)))
    # A controlled trailing class label does not change the role designation.
    while len(parts) > 1 and _TITLE_SUFFIX.fullmatch(parts[-1]):
        parts.pop()
    designation = ' '.join(parts)
    negative = vocabulary.negative_designation.search(designation)
    base = designation[:negative.start()].rstrip() if negative else designation
    affirmative = base not in vocabulary.ambiguous_titles and (
        base in vocabulary.titles or vocabulary.generic_designation.fullmatch(base) is not None
    )
    return affirmative, negative is not None or designation in vocabulary.excluded_examples


def _it(fields, vocabulary):
    titles = set(map(_words, fields['title']))
    specialties = set(map(_words, fields['specialty']))
    if len(titles) > 1 or len(specialties) > 1:
        return 'unresolved'
    title_findings = tuple(_it_title(value, vocabulary) for value in fields['title'])
    title_positive = any(positive for positive, _ in title_findings)
    title_negative = any(negative for _, negative in title_findings)
    reviewed_negative = bool(fields['ti_excluded'])
    linked_ti = bool(specialties & vocabulary.specialties)
    if title_positive or linked_ti:
        conflict = title_negative or reviewed_negative or (specialties and not linked_ti)
        return 'unresolved' if conflict else 'confirmed'
    if reviewed_negative or (title_negative and fields['role_table_complete'] == {True}):
        return 'excluded'
    return 'unresolved'


def _any_status(states):
    if 'confirmed' in states:
        return 'confirmed'
    return 'unresolved' if 'unresolved' in states else 'excluded'


def _territory(places, selected):
    if not selected:
        return 'excluded'
    jurisdictions = {(place.level, place.uf) for place in places}
    cities = {place.municipality for place in places if place.municipality is not None}
    if len(jurisdictions) != 1 or len(cities) > 1:
        return 'unresolved'
    targets = tuple(target for target in selected if (target.level, target.uf) in jurisdictions)
    if any(target.municipality is None or target.municipality in cities for target in targets):
        return 'confirmed'
    return 'unresolved' if targets and not cities else 'excluded'


def match_offering(offering_id, facts, preference, vocabulary):
    """Evaluate only facts bound to the selected offering, holding ambiguous decisions."""
    if (not _id(offering_id) or type(facts) is not tuple or len(facts) > 256
            or any(type(fact) is not ReviewedFact for fact in facts)
            or type(preference) is not Preference or type(vocabulary) is not ItVocabulary):
        raise ValueError('Typed and bounded exact-offering input required')
    fields = {field: set() for field in _FIELDS}
    for fact in facts:
        if fact.offering_id == offering_id:
            fields[fact.field].add(fact.value)

    it_status = _it(fields, vocabulary)
    confirmed = {group for group, present in fields['career'] if present}
    excluded = {group for group, present in fields['career'] if not present}
    states = {group: 'confirmed' if group in confirmed and group not in excluded
              else 'excluded' if group in excluded and group not in confirmed else 'unresolved'
              for group in CAREER_IDS}
    states['ti'] = it_status
    career_groups = tuple(group for group in CAREER_IDS if states[group] == 'confirmed')
    career_match = _any_status({states[group] for group in preference.careers})
    territorial_match = _territory(fields['territory'], preference.territories)
    admission = 'unresolved'
    if len(fields['admission']) == 1:
        admission = 'confirmed' if fields['admission'] <= _ADMITTED else 'excluded'
    gates = {career_match, territorial_match, admission}
    match = 'excluded' if 'excluded' in gates else 'unresolved' if 'unresolved' in gates else 'confirmed'
    return RoleMatch(offering_id, career_groups, it_status, career_match, territorial_match, admission, match)
