"""Synthetic A2.3 decisions, not application, transport or storage implementation."""
from dataclasses import dataclass, field


def _integer(value, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError("invalid integer")


def _id(value):
    if not isinstance(value, str) or not value or len(value) > 96:
        raise ValueError("invalid identifier")


@dataclass(frozen=True)
class Window:
    """Inclusive possible cutoff instants in synthetic integer ticks."""
    earliest: int
    latest: int

    def __post_init__(self):
        _integer(self.earliest)
        _integer(self.latest)
        if self.earliest > self.latest:
            raise ValueError("reversed cutoff")

    def relation(self, selected):
        """Compare a server selection instant with all possible cutoffs."""
        _integer(selected)
        if selected < self.earliest:
            return "before"
        if selected >= self.latest:
            return "after"
        return "ambiguous"


@dataclass(frozen=True)
class Offering:
    """Validated scoped projection; corrections replace it at a higher revision."""
    revision: int
    status: str
    registration: Window | None
    final_publication: Window | None = None

    def __post_init__(self):
        _integer(self.revision, 1)
        if self.status not in {"authorized", "current", "suspended", "cancelled", "final", "unknown"}:
            raise ValueError("invalid status")
        for window in (self.registration, self.final_publication):
            if window is not None and not isinstance(window, Window):
                raise ValueError("invalid window")
        if self.status == "final" and self.final_publication is None:
            raise ValueError("final publication required")

    def admission(self, now):
        """Allow new focus only when registration is certainly open."""
        _integer(now)
        if self.status == "authorized":
            return self.registration is None or self.registration.relation(now) == "before"
        return (self.status == "current" and self.registration is not None
                and self.registration.relation(now) == "before")

    def preservation(self, selected):
        """Classify existing selection without erasing its private notes."""
        _integer(selected)
        windows = (self.registration, self.final_publication)
        relations = [window.relation(selected) for window in windows if window is not None]
        if "after" in relations:
            return "history"
        if (self.status == "unknown" or "ambiguous" in relations
                or (self.registration is None and self.status != "authorized")):
            return "pending"
        return "protected"


@dataclass
class Workspace:
    """One contest slot with independently anchored role selections."""
    active: bool = True
    focuses: dict = field(default_factory=dict)
    citations: set = field(default_factory=set)


class Selections:
    """VPS transaction-order illustration; no threads or SQL atomicity claimed."""

    def __init__(self):
        self.offerings = {}
        self.workspaces = {}
        self.sequence = {}
        self.deleted = set()

    def publish(self, contest, role, offering):
        """Reject revision gaps/conflicts; retain old workspace anchors."""
        _id(contest)
        _id(role)
        if not isinstance(offering, Offering):
            raise ValueError("invalid offering")
        key = (contest, role)
        old = self.offerings.get(key)
        if old is not None and offering.revision <= old.revision:
            if offering.revision == old.revision and offering != old:
                raise ValueError("revision conflict")
            return "stale"
        expected = 1 if old is None else old.revision + 1
        if offering.revision != expected:
            raise ValueError("revision gap")
        self.offerings[key] = offering
        return "applied"

    def activate(self, owner, contest, role, now):
        """Admit a new focus/slot or return an existing active focus idempotently."""
        _id(owner)
        _id(contest)
        _id(role)
        _integer(now)
        if owner in self.deleted:
            return "denied_owner"
        offering = self.offerings[(contest, role)]
        key = (owner, contest)
        workspace = self.workspaces.get(key)
        if workspace is not None and workspace.active and role in workspace.focuses:
            return "existing"
        if not offering.admission(now):
            return "denied_cutoff"
        used = sum(w.active for (user, _), w in self.workspaces.items() if user == owner)
        if (workspace is None or not workspace.active) and used >= 3:
            return "denied_slots"
        if workspace is None:
            workspace = Workspace()
            self.workspaces[key] = workspace
        workspace.active = True
        # Adding a role cannot inherit the earlier role's pre-closure timestamp.
        if role not in workspace.focuses:
            workspace.focuses[role] = (now, offering.revision)
        self.sequence[contest] = self.sequence.get(contest, 1) + 1
        return "activated"

    def archive(self, owner, contest):
        """Release the slot while retaining selection and citation anchors."""
        _id(owner)
        _id(contest)
        self.workspaces[(owner, contest)].active = False

    def cite(self, owner, contest, evidence):
        """Record a cited dependency independent from active slot occupancy."""
        _id(owner)
        _id(contest)
        _id(evidence)
        if owner in self.deleted:
            raise ValueError("deleted owner")
        self.workspaces[(owner, contest)].citations.add(evidence)

    def erase_owner(self, owner):
        """Remove only this owner's illustration records, leaving public facts."""
        _id(owner)
        self.deleted.add(owner)
        self.workspaces = {k: w for k, w in self.workspaces.items() if k[0] != owner}


class Body:
    """iaia single-body critical-section illustration, with explicit reference sets."""

    def __init__(self, memberships, generation=1):
        _integer(generation, 1)
        if not isinstance(memberships, frozenset) or not memberships:
            raise ValueError("complete association inventory required")
        for association in memberships:
            _id(association)
        self.memberships = memberships
        self.generation = generation
        self.state = "available"
        self.references = set()
        self.scopes = {}
        self.fences = {}
        self.manifests = {}
        self.deleted = set()

    def scope(self, contest, revision, retired, through):
        """Invalidate an older cleanup proof whenever a scope decision changes."""
        _id(contest)
        _integer(revision, 1)
        _integer(through, 1)
        if type(retired) is not bool:
            raise ValueError("invalid retirement")
        if contest not in self.memberships:
            raise ValueError("unknown association")
        old = self.scopes.get(contest)
        if old is not None:
            if revision < old[0]:
                return "stale"
            if revision == old[0]:
                if retired != old[1]:
                    raise ValueError("scope conflict")
                if through <= old[2]:
                    return "stale"
            # A newer correction cannot be discarded for an older selection snapshot.
            through = max(through, old[2])
        self.scopes[contest] = (revision, retired, through)
        return "applied" if self.state == "available" else "refetch"

    def fence(self, contest, revision, through, required_grants):
        """Apply only with proof that every preceding grant intent was applied."""
        _id(contest)
        _integer(revision, 1)
        _integer(through, 1)
        if not isinstance(required_grants, frozenset):
            raise ValueError("invalid grant manifest")
        for owner, reference, evidence in required_grants:
            _id(owner)
            _id(reference)
            _id(evidence)
        key = (contest, revision, through, self.generation)
        if key in self.manifests and self.manifests[key] != required_grants:
            raise ValueError("manifest conflict")
        self.manifests[key] = required_grants
        if (not required_grants.issubset(self.references)
                or self.scopes[contest] != (revision, True, through)):
            return "hold"
        self.fences[contest] = (revision, through, self.generation)
        return "applied"

    def reference(self, owner, reference, evidence):
        """Acquire a current-generation reference, or request a separate refetch."""
        _id(owner)
        _id(reference)
        _id(evidence)
        if owner in self.deleted:
            return "denied_owner"
        if self.state != "available":
            return "refetch"
        self.references.add((owner, reference, evidence))
        return self.generation

    def release(self, owner, reference, evidence):
        """Remove only one owner's reference, preserving every other dependency."""
        _id(owner)
        _id(reference)
        _id(evidence)
        self.references.discard((owner, reference, evidence))

    def erase_owner(self, owner):
        """Tombstone an owner and release only their retention references."""
        _id(owner)
        self.deleted.add(owner)
        self.references = {ref for ref in self.references if ref[0] != owner}

    def claim(self, connected, gap):
        """Claim deletion only after all associated contests have current proofs."""
        if type(connected) is not bool or type(gap) is not bool:
            raise ValueError("invalid connectivity")
        if (not connected or gap or self.references
                or self.scopes.keys() != self.memberships):
            return "hold"
        for contest, (revision, retired, through) in self.scopes.items():
            if not retired or self.fences.get(contest) != (revision, through, self.generation):
                return "hold"
        if self.state == "available":
            self.state = "deleting"
            return self.generation
        return "hold"

    def finish(self, generation):
        """Complete/retry only this generation's previously claimed deletion."""
        _integer(generation, 1)
        if generation != self.generation or self.state not in {"deleting", "deleted"}:
            raise ValueError("stale delete")
        self.state = "deleted"
        return "deleted"

    def refetched(self):
        """Return a separate new generation; old deletion never targets it."""
        if self.state not in {"deleting", "deleted"}:
            raise ValueError("existing body requires reference")
        fresh = Body(self.memberships, self.generation + 1)
        fresh.scopes = self.scopes.copy()
        fresh.deleted = self.deleted.copy()
        return fresh
