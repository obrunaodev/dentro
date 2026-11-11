"""Match layout headings through retained same-page structure without rewriting approved text."""
import re
from collections import Counter


def heading_views(page):
    """Return raw-line matching views only for uniquely supported Docling headings."""
    if not isinstance(page,dict) or not isinstance(page.get('text'),str) or type(page.get('page')) is not int:
        raise ValueError('Invalid structural page')
    layout=page.get('layout',{})
    if not isinstance(layout,dict):raise ValueError('Invalid structural layout')
    if layout.get('engine')!='docling':return {}
    blocks=layout.get('blocks',[])
    if not isinstance(blocks,list) or len(blocks)>20000:raise ValueError('Invalid structural blocks')
    headings=set()
    for block in blocks:
        if not isinstance(block,dict):raise ValueError('Invalid structural block')
        proofs=block.get('prov',[])
        if (block.get('label')=='section_header' and isinstance(block.get('text'),str)
                and proofs and all(isinstance(p,dict) and p.get('page_no')==page['page'] for p in proofs)):
            headings.add(block['text'].strip())
    lines=page['text'].splitlines()
    counts=Counter(line.strip() for line in lines)
    result={}
    for number,line in enumerate(lines,1):
        match=re.fullmatch(r' {0,3}#{1,6}[ \t]+(.+?)\s*',line)
        if match and match[1] in headings and counts[line.strip()]==1:
            result[number]=match[1]
    return result
