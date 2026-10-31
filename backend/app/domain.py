"""Catalog eligibility rules shared by ingestion, review, and publication."""
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Opportunity:
    id: str
    title: str
    institution: str
    jurisdiction: Literal['federal', 'state', 'municipal']
    status: Literal['authorized', 'published', 'closed']
    role_status: Literal['confirmed_it', 'unconfirmed', 'other']
    workplace: str | None
    regime: Literal['statutory', 'clt', 'unknown']
    selection_kind: Literal['concurso', 'simplified', 'unknown']
    source_url: str
    observation_id: int | None = None
    registration_deadline: str | None = None
    verification: Literal['reviewed', 'automatic_evidence'] = 'reviewed'
    evidence: dict | None = None
    requires_review: bool = False
    details: dict | None = None
    lifecycle: dict | None = None


def publication_category(item: Opportunity) -> str:
    """Keep uncertain evidence separate from verified matching opportunities."""
    if item.selection_kind == 'simplified' or item.role_status == 'other':
        return 'excluded'
    if item.requires_review:
        return 'review'
    uncertain = (
        item.selection_kind != 'concurso'
        or item.regime == 'unknown'
        or (item.jurisdiction == 'federal' and item.workplace is None)
    )
    if item.role_status == 'unconfirmed':
        if item.selection_kind != 'concurso':
            return 'review'
        return 'unconfirmed' if item.status == 'authorized' else 'review'
    return 'review' if uncertain else 'confirmed'
