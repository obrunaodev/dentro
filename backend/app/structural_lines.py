"""Match layout headings through retained same-page structure without rewriting approved text."""
import re
from collections import Counter


def heading_views(page, protected=None):
    """Return raw-line matching views only for uniquely supported Docling headings."""
    if not isinstance(page,dict) or not isinstance(page.get('text'),str) or type(page.get('page')) is not int:
        raise ValueError('Invalid structural page')
    layout=page.get('layout',{})
    if not isinstance(layout,dict):raise ValueError('Invalid structural layout')
    if layout.get('engine')!='docling' or page.get('_page_stage')!='layout':return {}
    blocks=layout.get('blocks',[])
    if not isinstance(blocks,list) or len(blocks)>20000:raise ValueError('Invalid structural blocks')
    headings=Counter()
    for block in blocks:
        if not isinstance(block,dict):raise ValueError('Invalid structural block')
        proofs=block.get('prov',[])
        if (block.get('label')=='section_header' and isinstance(block.get('text'),str)
                and proofs and all(isinstance(p,dict) and p.get('page_no')==page['page'] for p in proofs)):
            headings[block['text'].strip()]+=1
    lines=page['text'].splitlines()
    if protected is not None and (not isinstance(protected,set) or any(type(n) is not int or not 1<=n<=len(lines) for n in protected)):
        raise ValueError('Invalid protected line positions')
    if protected is None:protected,_=protected_lines(lines)
    counts=Counter(line.strip() for number,line in enumerate(lines,1) if number not in protected)
    literal_counts=Counter(re.sub(r'^ {0,3}#{1,6}[ \t]+','',line).strip() for number,line in enumerate(lines,1) if number not in protected)
    result={}
    for number,line in enumerate(lines,1):
        match=re.fullmatch(r' {0,3}#{1,6}[ \t]+(.+?)\s*',line)
        if (number not in protected and match and headings[match[1]]==1
                and counts[line.strip()]==1 and literal_counts[match[1]]==1):
            result[number]=match[1]
    return result


def protected_lines(lines, fence=None):
    """Track fenced literal examples across physical-page and worker-batch boundaries."""
    if not isinstance(lines,list) or any(not isinstance(line,str) for line in lines):
        raise ValueError('Invalid structural lines')
    if fence is not None and (not isinstance(fence,dict) or set(fence)!={'marker','width'}
            or fence['marker'] not in ('`','~') or type(fence['width']) is not int or not 3<=fence['width']<=20000):
        raise ValueError('Invalid retained code fence')
    protected=set()
    for number,line in enumerate(lines,1):
        match=re.fullmatch(r' {0,3}(`{3,}|~{3,})(.*)',line)
        if match and len(match[1])>20000:raise ValueError('Code fence exceeds structural bound')
        if fence is not None:
            protected.add(number)
            if match and match[1][0]==fence['marker'] and len(match[1])>=fence['width'] and not match[2].strip():
                fence=None
        elif match and (match[1][0]=='~' or '`' not in match[2]):
            fence={'marker':match[1][0],'width':len(match[1])}
            protected.add(number)
    return protected,fence


def boundary_page(page, fence=None):
    """Return matching views and literal-line exclusions without changing approved content."""
    if not isinstance(page,dict) or not isinstance(page.get('text'),str):
        raise ValueError('Invalid structural page')
    protected,fence=protected_lines(page['text'].splitlines(),fence)
    views={number:text for number,text in heading_views(page,protected).items() if number not in protected}
    return views,protected,fence
