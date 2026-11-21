"""Reconcile a collective opening and later official results at the printed role-code level."""
from collections import defaultdict
import re

from rebuild.blind.handoff_html import normalized
from rebuild.events.homologation_scope import homologation_scope

_CODE = r'B[1-9][0-9]*-[0-9]{2,4}-[A-Z]{1,4}'
_DETAIL = re.compile(rf'^ *\(({_CODE})\) *[-–—] *([^\n]+)', re.M)
_RESULT = re.compile(rf'^ *\(({_CODE})\) +([^\n]+)', re.M)
_DETAIL_GROUP = re.compile(r'^ *Bloco Temático +(\d+) *[-–—] *\((B\d+-\d{2,4})\) *[-–—] *(.*)$',
                           re.I|re.M)
_TABLE_GROUP = re.compile(r'^ *(B[1-9][0-9]*-[0-9]{2,4}) *[-–—] *(?![A-Z]{1,4}[ \t]{2,})([^\W\d_][^\n]+)', re.M)
_TABLE_ROW = re.compile(r'^ *(B[1-9][0-9]*-[0-9]{2,4})- *([A-Z]{1,4})[ \t]{2,}[^\n]*'
                        r'(?:[ \t]+[0-9]+){3}[ \t]*$',re.M)
_BLOCK = re.compile(r'anexo [ivxlcdm]+, que contempla o bloco tematico ([1-9][0-9]*)')
_RESULT_HEADING = re.compile(r'^ *RESULTADO (?:DEFINITIVO|PRELIMINAR) DA CLASSIFICAÇÃO FINAL\b[^\n]*',
                             re.M|re.I)
_DEFERRED = re.compile(r'serao homologados apos a conclusao.{0,150}os seguintes cargos, indicados por seus respectivos codigos:')
_GENERAL_HEADING = re.compile(r'^ *EDITAL\s+(?:[A-Z]+\s+)?N[º°o.]?\s*(\d+),\s+DE\s+([^\n]+)', re.I|re.M)
_SCOPED_LIST = re.compile(r'sao submetidos as referidas fases e etapa, os seguintes cargos:')


def _block(code):
    return int(code.split('-',1)[0][1:])


def _codes(text):
    return set(re.findall(r'\b' + _CODE + r'\b', re.sub(r'-\s*\n\s*', '-', text)))


def _allocation_tables(text, block):
    boundary = re.search(r'^ *DETALHAMENTO DE CARGOS,', text, re.M|re.I)
    if boundary is None:
        return {}
    tables = text[:boundary.start()]
    groups = list(_TABLE_GROUP.finditer(tables))
    result = {}
    for offset, heading in enumerate(groups):
        end = groups[offset+1].start() if offset+1 < len(groups) else len(tables)
        section = tables[heading.end():end]
        if not re.search(r'c[oó]d\.? +cargos?',section,re.I):
            continue
        for row in _TABLE_ROW.finditer(section):
            if row[1] == heading[1] and _block(row[1]) == block:
                result.setdefault(row[1]+'-'+row[2],set()).add(heading[2].strip())
    return {code:next(iter(names)) for code,names in result.items() if len(names)==1}


def opening_inventory(opening, annexes, *, include_workplaces=False):
    """Build an allocation universe from the opening annexes and report exact ownership conflicts."""
    expected = {int(number) for number in _BLOCK.findall(normalized(opening[:16000]))}
    gaps = [f'opening_block_unverified:{block}' for block in sorted(expected ^ set(annexes))]
    if not expected:
        gaps.append('opening_block_scope_unverified')
    allocations = {}
    for block, text in sorted(annexes.items()):
        # Poppler sometimes pads the suffix to align it with a separate PDF cell.
        text = re.sub(r'(\(B[1-9][0-9]*-[0-9]{2,4}-)[ \t]+(?=[A-Z]{1,4}\))', r'\1', text)
        details = list(_DETAIL.finditer(text))
        tables = _allocation_tables(text,block)
        groups = list(_DETAIL_GROUP.finditer(text))
        missing = (_codes(text)|tables.keys()) - {row[1] for row in details}
        gaps.extend(f'opening_role_detail_unverified:{code}' for code in sorted(missing-tables.keys()))
        for code in sorted(missing & tables.keys()):
            allocations[code] = {'organ':tables[code],'role':None,'block':block}
        if not details:
            gaps.append(f'opening_block_roles_unverified:{block}')
        for position, row in enumerate(details):
            code, institution = row[1], row[2].strip()
            if _block(code) != block:
                preceding = next((group for group in reversed(groups) if group.end() <= row.start()), None)
                corrected = preceding[2] + '-' + code.rsplit('-',1)[1] if preceding is not None else ''
                if (preceding is None or int(preceding[1]) != block or _block(preceding[2]) != block
                        or corrected not in tables or normalized(preceding[3]) != normalized(institution)
                        or normalized(tables[corrected]) != normalized(institution)
                        or any(detail[1] == corrected for detail in details)
                        or corrected not in missing or allocations[corrected]['role'] is not None):
                    gaps.append(f'opening_role_ownership_conflict:{code}')
                    continue
                code = corrected
            elif code in allocations:
                gaps.append(f'opening_role_ownership_conflict:{code}')
                continue
            end = details[position+1].start() if position+1 < len(details) else len(text)
            segment = text[row.end():min(end,row.end()+500)]
            title = re.search(r'^ *Cargo:\s*(.+)', segment,re.M)
            allocations[code] = {'organ':institution,'role':title[1].strip() if title else None,'block':block}
            if include_workplaces:
                detail = text[row.end():end]
                allocations[code]['workplaces'] = re.findall(
                    r'^ *Loca(?:l|is) de exerc[ií]cio:[ \t]*([^\n]+'
                    r'(?:(?<=,)\n[ \t]+[^\n:]+|'
                    r'\n[ \t]+(?=[A-Z]{2}(?:[.;,]|[ \t]+ou\b))[^\n]+)?)',
                    detail, re.M|re.I)
                specialties = re.findall(r'^ *Especialidade:[ 	]*([^\n]+)', detail, re.M|re.I)
                allocations[code]['specialty'] = specialties[0].strip() if len(specialties) == 1 else None
    return allocations, gaps


def _list_after(text, pattern):
    # The codes belong only to the numbered operative subsection, never a later annex.
    header = normalized(text[:12000])
    entry = pattern.search(header)
    if entry is None:
        raise ValueError('Operative role scope is missing')
    tail = re.split(r'\b[1-9][0-9]*\.\s+[a-z]',header[entry.end():],maxsplit=1)[0]
    found = _codes(re.sub(r'-\s+', '-', tail.upper()))
    if not found:
        raise ValueError('Operative role list is empty')
    return found


def _reports(opening, general, scoped):
    identity = re.search(r'edital\s+([a-z]+)\s*n[º°o.]?\s*([0-9]+)/([0-9]{4})', normalized(opening[:2000]))
    if identity is None:
        raise ValueError('Opening reference is unavailable')
    marker = re.compile(r'\bedital\s+' + re.escape(identity[1]) + r'\s*n[º°o.]?\s*'
                        + '/'.join(identity.groups()[1:]) + r'\b')
    leading = [normalized(text[:4000]) for text in (general,*scoped)]
    if not all(marker.search(text) for text in leading):
        raise ValueError('A result does not cite the exact opening')
    if ('fica homologado o resultado definitivo da classificacao final' not in leading[0]
            or not re.search(r'cargos/especialidades que nao possuem fases ou etapa ainda nao concluidas',leading[0])
            or any(homologation_scope(re.split(r'(?m)^\s*1\.\s+',text,maxsplit=1)[0]) != 'partial'
                   for text in scoped)):
        raise ValueError('Operative homologação scope is unverified')
    return _list_after(general,_DEFERRED), [_list_after(text,_SCOPED_LIST) for text in scoped]


def _general_codes(general, annexes):
    heading = _GENERAL_HEADING.search(general[:3500])
    if heading is None:
        raise ValueError('General result heading is unavailable')
    reference = re.compile(r'\banexo [ivxlcdm]+ do edital n[º°o.]?\s*' + heading[1]
                           + r', de ' + re.escape(normalized(heading[2])) + r'\b')
    codes, gaps = defaultdict(set), []
    for block, text in annexes.items():
        if not reference.search(normalized(text[:8500])):
            gaps.append(f'general_result_annex_identity_unverified:{block}')
            continue
        observed = list(_RESULT.finditer(text))
        header = text[:min(observed[0].start(),8500)] if observed else ''
        labels = [normalized(match[0]) for match in _RESULT_HEADING.finditer(header)]
        if not labels or any(not label.startswith('resultado definitivo ') for label in labels):
            gaps.append(f'general_result_annex_final_status_unverified:{block}')
            continue
        if any(_block(row[1])!=block for row in observed):
            gaps.append(f'general_result_annex_scope_unverified:{block}')
            continue
        for row in observed:
            codes[row[1]].add(row[2].strip())
    return codes, gaps


def reconcile(opening, opening_annexes, general, general_annexes, scoped):
    """Produce per-role closure evidence and keep the parent open through any unresolved coverage."""
    allocations, gaps = opening_inventory(opening,opening_annexes)
    scoped = (scoped,) if isinstance(scoped,str) else tuple(scoped)
    deferred, declared = _reports(opening,general,scoped)
    scoped_codes = set().union(*declared)
    result_titles, issues = _general_codes(general,general_annexes)
    general_codes = set(result_titles)
    gaps.extend(issues)
    later = set().union(*(codes & {code for code,_ in _RESULT.findall(text)}
                          for codes,text in zip(declared,scoped)))
    gaps.extend(f'general_result_block_missing:{block}' for block in sorted(set(opening_annexes)-set(general_annexes)))
    gaps.extend(f'result_without_opening_allocation:{code}' for code in sorted((general_codes|scoped_codes)-allocations.keys()))
    gaps.extend(f'scoped_result_without_deferred_role:{code}' for code in sorted(scoped_codes-deferred))
    by_organ = defaultdict(list)
    labels = {}
    for code, row in sorted(allocations.items()):
        basis = ('scoped' if code in deferred & scoped_codes & later else
                 'general' if code in general_codes-deferred else None)
        label = labels.setdefault(normalized(row['organ']),row['organ'])
        titles = result_titles.get(code, ())
        title = row['role'] or (next(iter(titles)) if basis and len(titles)==1 else None)
        by_organ[label].append({'code':code,'role':title,'homologation':basis})
        if basis is None:
            gaps.append(f'role_homologation_unverified:{code}')
    return {'parent_finalized':bool(allocations) and not gaps,'organs':dict(by_organ),'gaps':gaps}
