"""Decide bounded act matches and explicit authorization links for the catalog."""

from dataclasses import dataclass
from datetime import date
from uuid import RFC_4122, UUID

from rebuild.catalog.act_assembly import ActEvidence, ActSpan, _anchor_offsets, _words


MONTHS = ('janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto',
          'setembro', 'outubro', 'novembro', 'dezembro')
AUTHORIZATION_CLAUSE = ('CONFORME', 'AUTORIZADO', 'PELA')
OPERATIVE_AUTHORIZATION = (
    ('fica', 'autorizada', 'a', 'realização', 'de', 'concurso', 'público'),
    ('autorizar', 'a', 'realização', 'de', 'concurso', 'público'),
)
AUTHORIZATION_ACT_TYPES = frozenset({'portaria', 'decreto', 'resolução', 'despacho', 'lei'})
OPERATIVE_STARTS = (('art.', '1º'), ('resolve:',))


@dataclass(frozen=True)
class ActIdentity:
    """Reviewed identity fields for an exact native act, before opaque ID allocation."""

    issuer_id: str
    subject_id: str
    kind: str
    number: str
    act_date: date
    edition_key: str | None
    heading: tuple[str, ...]
    evidence: ActEvidence


@dataclass(frozen=True)
class MirrorDecision:
    """Whether two scoped observations prove a shared act identity."""

    state: str
    reason: str


@dataclass(frozen=True)
class KnownAct:
    """An existing opaque identity with one current scoped observation."""

    act_id: UUID
    observation: ActIdentity


@dataclass(frozen=True)
class ActMatch:
    """An exact existing identity, a pending association, or no known match."""

    state: str
    act_id: UUID | None


@dataclass(frozen=True)
class AuthorizationLink:
    """A single evidenced authorization-to-contest association."""

    authorization_act_id: UUID
    contest_id: UUID
    opening_act_id: UUID
    reference: ActSpan
    authorization_evidence: ActEvidence
    opening_evidence: ActEvidence


def _label(value):
    return type(value) is str and 1 <= len(value) <= 96 and value.isprintable() and value == value.strip()


def _opaque_id(value):
    return type(value) is UUID and value.version == 4 and value.variant == RFC_4122


def _heading_matches(act):
    stamp = act.act_date
    date_words = ('de', str(stamp.day), 'de', MONTHS[stamp.month - 1], 'de', str(stamp.year))
    return (act.number in (word.rstrip(',') for word in act.heading[:-6])
            and tuple(word.casefold() for word in act.heading[-6:]) == date_words
            and act.evidence.spans[0].words[:len(act.heading)] == act.heading)


def _validate(act):
    if (type(act) is not ActIdentity or type(act.evidence) is not ActEvidence or not act.evidence.spans
            or type(act.act_date) is not date or act.kind not in ('authorization', 'opening', 'amendment', 'homologation')
            or not all(_label(value) for value in (act.issuer_id, act.subject_id, act.number))
            or (act.edition_key is not None and not _label(act.edition_key))
            or not _words(act.heading, 32) or not _heading_matches(act)):
        raise ValueError('Reviewed identity with exact in-act heading required')


def _coordinates(act):
    return tuple((span.page, span.start, span.stop) for span in act.evidence.spans)


def _literal(act):
    return tuple(word for span in act.evidence.spans for word in span.words)


def _grants_authorization(act):
    if act.heading[0].casefold().split('/', 1)[0] not in AUTHORIZATION_ACT_TYPES:
        return False
    body = tuple(word.casefold() for word in _literal(act)[len(act.heading):])
    for start in OPERATIVE_STARTS:
        for clause in OPERATIVE_AUTHORIZATION:
            prefix, last = start + clause[:-1], clause[-1]
            if any(body[index + len(prefix)].rstrip('.,;:') == last for index in _anchor_offsets(body, prefix)
                   if index + len(prefix) < len(body)):
                return True
    return False


def compare_mirror(left, right):
    """Require the same scoped act and its full literal, holding conflicting observations."""
    _validate(left)
    _validate(right)
    a, b = left.evidence.source, right.evidence.source
    same_document = a.document_digest == b.document_digest
    same_location = same_document and _coordinates(left) == _coordinates(right)
    if (left.issuer_id, left.kind, left.number) != (right.issuer_id, right.kind, right.number):
        if same_location:
            return MirrorDecision('pending', 'conflicting_identity_on_identical_span')
        return MirrorDecision('distinct', 'different_issuer_kind_or_number')
    # A government authorization can precede and cover several contest editions.
    editionless_authorization = left.kind == 'authorization' and left.edition_key == right.edition_key is None
    if not editionless_authorization and (left.edition_key is None or right.edition_key is None):
        return MirrorDecision('pending', 'edition_evidence_missing')
    if (left.subject_id, left.act_date, left.edition_key) != (right.subject_id, right.act_date, right.edition_key):
        return MirrorDecision('pending', 'conflicting_scope_or_date')
    if _literal(left) != _literal(right):
        return MirrorDecision('pending', 'scoped_literal_differs')
    if same_location:
        return MirrorDecision('exact', 'same_document_and_act_span')
    if same_document:
        return MirrorDecision('pending', 'different_act_spans_in_same_document')
    if a.source_key == b.source_key or a.origin_id == b.origin_id or a.receipt_binding == b.receipt_binding:
        return MirrorDecision('pending', 'independent_origins_required')
    return MirrorDecision('exact', 'independent_origins_and_equal_scoped_literal')


def match_existing_act(observation, candidates):
    """Reuse only a single exact opaque identity with no plausible competing identity."""
    _validate(observation)
    if (type(candidates) is not tuple or len(candidates) > 32
            or any(type(item) is not KnownAct or not _opaque_id(item.act_id) for item in candidates)):
        raise ValueError('Bounded known act identities required')
    exact, pending = set(), set()
    for item in candidates:
        state = compare_mirror(observation, item.observation).state
        if state == 'exact':
            exact.add(item.act_id)
        elif state == 'pending':
            pending.add(item.act_id)
    if len(exact) == 1 and not pending:
        return ActMatch('exact', next(iter(exact)))
    if exact or pending:
        return ActMatch('pending', None)
    return ActMatch('unmatched', None)


def _authorization_passage(authorization, opening):
    clause = AUTHORIZATION_CLAUSE + authorization.heading
    matches = []
    for span in opening.evidence.spans:
        offsets = _anchor_offsets(span.words, clause)
        if len(offsets) > 1:
            return None
        if not offsets:
            continue
        start = offsets[0]
        matches.append(ActSpan(span.page, span.start + start, span.start + start + len(clause),
                               span.candidate_id, span.decision_id, clause))
    return matches[0] if len(matches) == 1 else None


def link_authorization(authorization_act_id, authorization, contest_id, opening_act_id, opening):
    """Propose one association from an exact operative clause in the opening act."""
    identities = (authorization_act_id, contest_id, opening_act_id)
    if not all(_opaque_id(value) for value in identities) or len(set(identities)) != len(identities):
        raise ValueError('Distinct opaque act and contest IDs required')
    _validate(authorization)
    _validate(opening)
    if (authorization.kind != 'authorization' or opening.kind != 'opening' or opening.edition_key is None
            or authorization.subject_id != opening.subject_id or opening.act_date < authorization.act_date
            or not _grants_authorization(authorization)):
        return None
    reference = _authorization_passage(authorization, opening)
    if reference is None:
        return None
    return AuthorizationLink(authorization_act_id, contest_id, opening_act_id, reference,
                             authorization.evidence, opening.evidence)
