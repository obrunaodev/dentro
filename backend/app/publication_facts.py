"""Combine evidence about unchanged documents without combining users' private interests."""
import json
from dataclasses import replace

from .assessment import normalized
from .domain import Opportunity


def merge_unchanged_notice(previous, incoming):
    """Retain literal roles and workplaces only when both observations identify identical notice bytes."""
    if not isinstance(previous, dict) or not isinstance(incoming, Opportunity):
        raise ValueError('Invalid shared publication facts')
    before, after = previous.get('details'), incoming.details
    if not before or not after or not after.get('notice_sha256') or before.get('notice_sha256') != after['notice_sha256']:
        return incoming
    roles = {normalized(role['title']): role for role in before.get('it_roles', []) + after.get('it_roles', [])}
    workplaces = dict.fromkeys(part for value in (previous.get('workplace'), incoming.workplace)
                               if value for part in value.split('/'))
    evidence = dict(incoming.evidence or {})
    for field in ('role_status', 'workplace'):
        passages = {json.dumps(passage, sort_keys=True): passage for passage in
                    (previous.get('evidence') or {}).get(field, []) + evidence.get(field, [])}
        if passages:
            evidence[field] = list(passages.values())
    return replace(incoming, details={**after, 'it_roles': list(roles.values())},
                   workplace='/'.join(workplaces) if workplaces else None, evidence=evidence)
