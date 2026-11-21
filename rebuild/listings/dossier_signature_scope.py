"""Recognize a complete administrative amendment within a PDF with gazette copies."""

import re

from rebuild.blind.handoff_html import normalized


_PROCESS = r'\d{5}\.\d{6}/20\d{2}-\d{2}'
_DECLARATION = re.compile(r'\bprocesso n[ºo°.]?\s*(' + _PROCESS + r')\b')
_REFERENCE = re.compile(r'\breferencia:\s*processo n[ºo°.]?\s*(' + _PROCESS + r')\s+sei n[ºo°.]?\s*(\d+)\s*$')


def signed_amendment_prefix(rows, identifier):
    """Return verified pages up to their matching SEI signature and closing reference."""
    if not re.fullmatch(r'\d{1,6}/20\d{2}', identifier) or not rows or rows[0][1] != 'indexed':
        return None
    first = normalized(rows[0][2])
    heading = r'\bedital(?: [a-z]{2,20})? n[ºo°.]?\s*' + re.escape(identifier) + r'\b'
    if not re.search(heading, first) or 'edital de retificacao' not in first:
        return None
    process = _DECLARATION.findall(first)
    if len(process) != 1:
        return None
    texts = []
    for index, (_, state, text, _) in enumerate(rows):
        if state != 'indexed':
            return None
        texts.append(text)
        page = normalized(text)
        footer = _REFERENCE.search(page)
        if footer and footer[1] == process[0] and re.search(
                r'\bdocumento assinado eletronicamente\b.*\bcodigo verificador\s+' +
                re.escape(footer[2]) + r'\s+e\s+o\s+codigo crc\b', page):
            # Only a verified gazette heading can establish that a reproduction follows the signed act.
            following = rows[index+1:index+2]
            if following and following[0][1] == 'indexed' and re.match(
                    r'^secao [123] issn [0-9-]+ n[ºo°.]?\s*\d+', normalized(following[0][2])):
                return texts
            return None
    return None
