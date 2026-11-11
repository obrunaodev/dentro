"""Recognize separately bounded gazette acts across finite physical-page batches."""
import copy
import re
import hashlib

from collectors.banks import normalized
from .ingestion_storage import identity
from .structural_lines import boundary_page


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
    recipe = identity(boundary)
    if state.get('heading') and state['heading']['recipe'] != recipe:
        raise ValueError('Pending heading recipe changed')
    for page in pages:
        if (not isinstance(page, dict) or type(page.get('page')) is not int or page['page'] < 1
                or not isinstance(page.get('text'), str) or not isinstance(page.get('validation'), dict)):
            raise ValueError('Invalid gazette page evidence')
        previous=state.get('last_page')
        if previous is None and state['open'] is not None:previous=state['open']['end']['page']
        if previous is not None and page['page']!=previous+1:
            _close_act(state,completed,False,'noncontiguous_boundary')
        state['last_page']=page['page']
        if state.get('heading') and page['page'] != state['heading']['last_page'] + 1:
            _reject_heading(state, completed, gaps, 'noncontiguous_heading')
        if page['validation'].get('accepted') is not True:
            _reject_heading(state, completed, gaps, 'unreadable_heading')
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
        structural,protected,fence=boundary_page(page,state.get('boundary_fence'))
        if fence is None:state.pop('boundary_fence',None)
        else:state['boundary_fence']=fence
        for number, line in enumerate(page['text'].splitlines(), 1):
            if ignored is not None and ignored.search(line):
                continue
            locator = {'page': page['page'], 'line': number, 'text_sha256': page_hash}
            if number in protected:
                _reject_heading(state,completed,gaps,'literal_block_in_heading')
                if state['open'] is not None:_append_literal_line(state['open'],line,locator)
                continue
            matching=structural.get(number,line)
            if number not in structural and _unproven_heading(line,boundary):
                _reject_heading(state,completed,gaps,'unproven_structural_boundary')
                _close_act(state,completed,False,'unproven_structural_boundary')
                gaps.append({**locator,'reason':'unproven_structural_boundary'})
                continue
            if _annex_line(state, completed, gaps, line, locator, evidence, boundary, end,matching):
                continue
            if _heading_line(state, completed, gaps, line, locator, evidence, boundary, start, end, structural.get(number)):
                continue
            _consume_line(state, completed, gaps, line, locator, start, end, issuer, evidence,matching)
        waiting=state.get('heading',{}).get('preceding')
        _retain_annex_references(completed + ([state['open']] if state['open'] is not None else [])
                                 + ([waiting] if waiting is not None else []),page)
    if at_end:
        _reject_heading(state, completed, gaps, 'incomplete_heading')
        closing=None
        if pages and pages[-1]['validation'].get('accepted') is True:
            last=pages[-1]
            closing={'kind':'edition_end','locator':{'page':last['page'],'line':len(last['text'].splitlines()),
                'text_sha256':hashlib.sha256(last['text'].encode()).hexdigest()},
                'page_evidence':evidence,'literal':last['text'].splitlines()[-1] if last['text'].splitlines() else '',
                'total_pages':last['page']}
        confirmed=end is None and closing is not None and 'boundary_fence' not in state
        reason='unclosed_code_fence' if 'boundary_fence' in state else 'edition_end' if end is None else 'missing_end_marker'
        _close_act(state,completed,confirmed,reason,closing)
    return {'cursor': state, 'acts': completed, 'gaps': gaps}


def _unproven_heading(line,boundary):
    match=re.fullmatch(r' {0,3}#{1,6}[ \t]+(.+?)\s*',line)
    if match is None:return False
    return any(re.search(boundary[key],match[1]) is not None for key in
               ('start_pattern','heading_start_pattern','section_end_pattern','annex_start_pattern','end_pattern') if key in boundary)


def _retain_annex_references(acts, page):
    for act in acts:
        if any(ref['start']['page'] == page['page'] for ref in act.get('annex_references', [])):
            links = page.get('_pdf_internal_links', [])
            if len(links) > 32 or sum(len(items) for items in act.get('pdf_links', {}).values()) + len(links) > 128:
                act['annex_reference_overflow'] = True
            else:
                act.setdefault('pdf_links', {})[str(page['page'])] = links
            for ref in act['annex_references']:
                if ref['start']['page'] == page['page']:
                    label = normalized(' '.join(re.sub(r'^\s*Ver Anexo:\s*', '', ref['text'], flags=re.I).split()))
                    ref['page_occurrences'] = normalized(' '.join(page['text'].split())).count(label)


def _annex_line(state, completed, gaps, line, locator, evidence, boundary, end,matching):
    pattern = boundary.get('annex_start_pattern', r'^Anexo:\s*(?P<label>.*\b(?:Edital|Concurso)\b.*)$')
    match = re.fullmatch(pattern, matching.strip())
    if match is None:
        return False
    _reject_heading(state, completed, gaps, 'incomplete_heading')
    annex_continuation=state['open'] is not None and state['open'].get('is_annex') is True
    # A detached annex proves its own start, not where the parent publication ended.
    confirmed=end is None and annex_continuation
    reason='next_annex' if confirmed else 'annex_boundary_requires_parent_end'
    _close_act(state,completed,confirmed,reason,_closing('next_annex',line,locator,evidence))
    act = _start_act(match, line, locator)
    act.update(is_annex=True, annex_label=matching.strip(), page_evidence={str(locator['page']): evidence})
    _append_line(act, line, locator)
    state['open'] = act
    return True


def _reject_heading(state, completed, gaps, reason):
    pending = state.pop('heading', None)
    if pending is None:
        return
    preceding=pending.get('preceding')
    if preceding is not None:
        preceding.update(boundary_confirmed=False,reason='unverified_next_heading')
        completed.append(preceding)
    packets = pending['lines']
    first, last = packets[0]['locator'], packets[-1]['locator']
    completed.append({'native_id': None, 'issuer': None, 'title': packets[0]['line'][:180],
        'start': first, 'end': last, 'excerpt': '\n'.join(item['line'] for item in packets)[:6000],
        'has_concurso': False, 'boundary_confirmed': False, 'reason': reason, 'unit_key': None,
        'page_evidence': {str(item['locator']['page']): item['evidence'] for item in packets}})
    gaps.append({**first, 'reason': reason})


def _heading_line(state, completed, gaps, line, locator, evidence, boundary, start, end, structural=None):
    section = boundary.get('section_end_pattern')
    if section and re.fullmatch(section, line.strip() if structural is None else structural):
        _reject_heading(state, completed, gaps, 'incomplete_heading')
        act = state['open']
        # Closing evidence is retained separately from owned content and checked by grants.
        confirmed = act is not None
        if act is not None:
            act['closing_evidence']={'kind':'section_end','locator':dict(locator),'page_evidence':dict(evidence),
                'literal':line,'matching_view':line.strip() if structural is None else structural}
        _close_act(state, completed, confirmed, 'section_end' if confirmed else 'external_section_boundary')
        return True
    trigger = boundary.get('heading_start_pattern')
    if trigger is None:
        return False
    if re.search(trigger, line if structural is None else structural):
        _reject_heading(state, completed, gaps, 'conflicting_heading')
        preceding=state['open']
        _close_act(state, completed, end is None, 'next_act' if end is None else 'missing_end_marker',
                   _closing('next_act',line,locator,evidence))
        state['heading'] = {'recipe': identity(boundary), 'lines': [], 'last_page': locator['page']}
        if preceding is not None:
            state['heading']['preceding']=completed.pop()
    pending = state.get('heading')
    if pending is None:
        return False
    if not line.strip():
        return True
    pending['lines'].append({'line':line,'matching_line':line if structural is None else structural,'locator':locator,'evidence':evidence})
    pending['last_page'] = locator['page']
    text = ' '.join(item.get('matching_line',item['line']).strip() for item in pending['lines'])
    text = re.sub(r'\s*/\s*', '/', text)
    match = start.fullmatch(text) if start is not None else None
    if len(text) > 4096 or len(pending['lines']) > boundary.get('heading_max_lines', 8):
        _reject_heading(state, completed, gaps, 'heading_limit')
    elif match is not None:
        act = _start_act(match, text, pending['lines'][0]['locator'])
        if 'identity_template' in boundary:
            fields = match.groupdict()
            if any(value is None for value in fields.values()):
                _reject_heading(state, completed, gaps, 'incomplete_heading_identity')
                return True
            act['native_id'] = boundary['identity_template'].format_map(fields)
            if not act['native_id'].strip() or len(act['native_id']) > 500:
                _reject_heading(state, completed, gaps, 'unbounded_heading_identity')
                return True
        act['page_evidence'] = {}
        for packet in pending['lines']:
            act['page_evidence'][str(packet['locator']['page'])] = packet['evidence']
            _append_line(act, packet['line'], packet['locator'])
        preceding=pending.get('preceding')
        if preceding is not None:
            preceding['closing_evidence']['supporting_pages']={str(packet['locator']['page']):packet['evidence'] for packet in pending['lines']}
            completed.append(preceding)
        state['open'] = act
        state.pop('heading')
    return True


def _consume_line(state, completed, gaps, line, locator, start, end, issuer, evidence,matching):
    if len(line) > 20000:
        _close_act(state, completed, False, 'unbounded_text_line')
        gaps.append({**locator, 'reason': 'unbounded_text_line'})
        return
    begins = start.search(matching) if start is not None else None
    finishes = end.fullmatch(matching.strip()) if end is not None else None
    if begins is not None:
        _close_act(state, completed, end is None, 'next_act' if end is None else 'missing_end_marker',
                   _closing('next_act',line,locator,evidence))
        state['open'] = _start_act(begins, line, locator)
        state['open']['page_evidence'] = {str(locator['page']): evidence}
    if state['open'] is not None:
        if issuer is not None:
            match = issuer.search(matching)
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
        _close_act(state, completed, matches, 'explicit_end' if matches else 'conflicting_act_identifier',
                   _closing('explicit_end',line,locator,evidence))


def _start_act(match, line, locator):
    fields = match.groupdict()
    return {'native_id': fields.get('id'), 'issuer': fields.get('issuer'), 'title': line.strip()[:180],
            'start': locator, 'end': locator, 'excerpt': '', 'tail': '', 'has_concurso': False, 'candidate_evidence': None}


def _append_literal_line(act,line,locator):
    # Preserve examples as document content without granting them structural or concurso evidence.
    act['end']=locator
    act['excerpt']=(act['excerpt']+'\n'+line)[:6000].strip()
    act['tail']=''


def _append_line(act, line, locator):
    act['end'] = locator
    if re.match(r'^\s*Ver Anexo:', line, re.I):
        references = act.setdefault('annex_references', [])
        if len(references) < 32:
            references.append({'start': locator, 'end': locator, 'text': line[:1000]})
        else:
            act['annex_reference_overflow'] = True
    elif act.get('annex_references') and re.fullmatch(r'\s*\d+\s*/\s*\d{4}\s*', line):
        ref = act['annex_references'][-1]
        if ref['end']['page'] == locator['page'] and ref['end']['line'] + 1 == locator['line']:
            ref.update(end=locator, text=ref['text'] + ' ' + line)
    act['excerpt'] = (act['excerpt'] + '\n' + line)[:6000].strip()
    text = normalized(act['tail'] + ' ' + line)
    act['has_concurso'] |= re.search(r'\bconcurso(?:s)?\b', text) is not None
    keyword = re.search(r'\b(?:concurso(?:s)?|edital)\b', line, re.I)
    if act.get('candidate_evidence') is None and keyword is not None:
        act['candidate_evidence'] = {**locator, 'literal': line[max(0, keyword.start() - 100):keyword.end() + 500]}
    act['tail'] = text[-300:]


def _closing(kind,line,locator,evidence):
    return {'kind':kind,'locator':dict(locator),'page_evidence':dict(evidence),'literal':line}


def _close_act(state, completed, confirmed, reason, closing=None):
    act = state['open']
    if act is None:
        return
    if closing is not None:
        act['closing_evidence']=closing
    if 'page_evidence' in act:
        first, last = act['start']['page'], act['end']['page']
        act['page_evidence'] = {key: value for key, value in act['page_evidence'].items() if first <= int(key) <= last}
    act.pop('tail')
    conflict = act.pop('issuer_conflict', False)
    if conflict:
        act['issuer'] = None
        reason = 'conflicting_issuer'
    if act.get('is_annex'):
        act['annex_boundary_confirmed'] = confirmed and not conflict
    act.update(boundary_confirmed=confirmed and not conflict and bool(act['issuer']) and bool(act['native_id']), reason=reason)
    act['unit_key'] = 'act:' + identity({'issuer': act['issuer'], 'native_id': act['native_id']}) if act['issuer'] and act['native_id'] else None
    completed.append(act)
    state['open'] = None
