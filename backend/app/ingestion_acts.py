"""Recognize separately bounded gazette acts across finite physical-page batches."""
import copy
import re
import hashlib

from collectors.banks import normalized
from .ingestion_storage import identity


def advance_acts(cursor, pages, boundary, at_end=False):
    """Retain an unfinished act between turns without assigning the whole edition to it."""
    if not isinstance(cursor, dict) or not isinstance(pages, list) or not isinstance(boundary, dict) or type(at_end) is not bool:
        raise ValueError('Invalid gazette act batch')
    state, completed, gaps = copy.deepcopy(cursor), [], []
    state.setdefault('open', None)
    start = re.compile(boundary['start_pattern']) if 'start_pattern' in boundary else None
    end = re.compile(boundary['end_pattern']) if 'end_pattern' in boundary else None
    ignored = re.compile(boundary['ignore_pattern']) if 'ignore_pattern' in boundary else None
    issuer = re.compile(boundary['issuer_pattern']) if 'issuer_pattern' in boundary else None
    if issuer is not None and 'issuer' not in issuer.groupindex:
        raise ValueError('Issuer pattern requires a named issuer group')
    for page in pages:
        if (not isinstance(page, dict) or type(page.get('page')) is not int or page['page'] < 1
                or not isinstance(page.get('text'), str) or not isinstance(page.get('validation'), dict)):
            raise ValueError('Invalid gazette page evidence')
        if page['validation'].get('accepted') is not True:
            _close_act(state, completed, False, 'unreadable_boundary')
            gaps.append({'page': page['page'], 'reason': 'unreadable_page'})
            continue
        page_hash = hashlib.sha256(page['text'].encode()).hexdigest()
        stage = page.get('_page_stage', 'native')
        if stage not in ('native', 'layout', 'ocr', 'vision'):
            raise ValueError('Invalid gazette page stage')
        evidence = {'stage': stage, 'text_sha256': page_hash}
        if 'decision_id' in page['validation']:
            evidence.update({key:page['validation'][key] for key in ('candidate_id','decision_id','policy_id')})
        if state['open'] is not None:
            state['open'].setdefault('page_evidence', {})[str(page['page'])] = evidence
        for number, line in enumerate(page['text'].splitlines(), 1):
            if ignored is not None and ignored.search(line):
                continue
            locator = {'page': page['page'], 'line': number, 'text_sha256': page_hash}
            _consume_line(state, completed, gaps, line, locator, start, end, issuer, evidence)
    if at_end:
        _close_act(state, completed, end is None, 'edition_end' if end is None else 'missing_end_marker')
    return {'cursor': state, 'acts': completed, 'gaps': gaps}


def _consume_line(state, completed, gaps, line, locator, start, end, issuer, evidence):
    if len(line) > 20000:
        _close_act(state, completed, False, 'unbounded_text_line')
        gaps.append({**locator, 'reason': 'unbounded_text_line'})
        return
    begins = start.search(line) if start is not None else None
    finishes = end.fullmatch(line.strip()) if end is not None else None
    if begins is not None:
        _close_act(state, completed, end is None, 'next_act' if end is None else 'missing_end_marker')
        state['open'] = _start_act(begins, line, locator)
        state['open']['page_evidence'] = {str(locator['page']): evidence}
    if state['open'] is not None:
        if issuer is not None:
            match = issuer.search(line)
            if match is not None:
                found = match.group('issuer')
                if not isinstance(found, str) or not found.strip() or len(found.strip()) > 500:
                    raise ValueError('Invalid captured act issuer')
                found = found.strip()
                current = state['open'].get('issuer')
                if current is not None and normalized(current) != normalized(found):
                    state['open']['issuer_conflict'] = True
                elif not state['open'].get('issuer_conflict'):
                    state['open']['issuer'] = found
        _append_line(state['open'], line, locator)
    elif re.search(r'\b(?:concurso(?:s)?|edital)\b', normalized(line)):
        completed.append({'native_id': None, 'issuer': None, 'title': line[:180], 'start': locator, 'end': locator,
            'excerpt': line[:6000], 'has_concurso': True, 'boundary_confirmed': False, 'reason': 'act_boundary_unknown'})
        gaps.append({**locator, 'reason': 'act_boundary_unknown'})
    if finishes is not None and state['open'] is not None:
        matches = finishes.groupdict().get('id') in (None, state['open']['native_id'])
        _close_act(state, completed, matches, 'explicit_end' if matches else 'conflicting_act_identifier')


def _start_act(match, line, locator):
    fields = match.groupdict()
    return {'native_id': fields.get('id'), 'issuer': fields.get('issuer'), 'title': line.strip()[:180],
            'start': locator, 'end': locator, 'excerpt': '', 'tail': '', 'has_concurso': False, 'candidate_evidence': None}


def _append_line(act, line, locator):
    act['end'] = locator
    act['excerpt'] = (act['excerpt'] + '\n' + line)[:6000].strip()
    text = normalized(act['tail'] + ' ' + line)
    act['has_concurso'] |= re.search(r'\bconcurso(?:s)?\b', text) is not None
    keyword = re.search(r'\b(?:concurso(?:s)?|edital)\b', line, re.I)
    if act.get('candidate_evidence') is None and keyword is not None:
        act['candidate_evidence'] = {**locator, 'literal': line[max(0, keyword.start() - 100):keyword.end() + 500]}
    act['tail'] = text[-300:]


def _close_act(state, completed, confirmed, reason):
    act = state['open']
    if act is None:
        return
    if 'page_evidence' in act:
        first, last = act['start']['page'], act['end']['page']
        act['page_evidence'] = {key: value for key, value in act['page_evidence'].items() if first <= int(key) <= last}
    act.pop('tail')
    conflict = act.pop('issuer_conflict', False)
    if conflict:
        act['issuer'] = None
        reason = 'conflicting_issuer'
    act.update(boundary_confirmed=confirmed and not conflict and bool(act['issuer']) and bool(act['native_id']), reason=reason)
    act['unit_key'] = 'act:' + identity({'issuer': act['issuer'], 'native_id': act['native_id']}) if act['issuer'] and act['native_id'] else None
    completed.append(act)
    state['open'] = None
