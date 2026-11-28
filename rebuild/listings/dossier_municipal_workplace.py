"""Verify that every signed role is assigned to the issuer's municipal school network."""

import re
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urlsplit

from rebuild.core.text import normalized
from rebuild.core.encoding import digest
from rebuild.listings.range_content import _pdf_text
from rebuild.transport.http import MIB
from rebuild.listings.range_http import OfficialFetch
from rebuild.listings.range_pbh_roles import PRINT_IDENTITY, _print_roles, _words


_AREA = 'escolas e servicos pedagogicos publicos municipais de ensinos fundamental e medio da rede municipal de educacao'
_AREAS = re.compile(r'^\s*Cargo\s{2,}.*?(?P<area>Área de Atuação)\b', re.I)


def revision_pages(opening, storage, artifacts):
    """Recover exactly the consolidated municipal PDF attested by the accepted role inventory."""
    inventory = opening['facts'].get('it_role_inventory', {})
    source, checksum = inventory.get('revision_url'), inventory.get('revision_digest')
    if not source or not checksum:
        return None
    host = urlsplit(opening['source']['url']).hostname
    if urlsplit(source).hostname != host:
        raise ValueError('Municipal revision host differs from the signed opening')
    deadline = monotonic()+45
    raw = storage.read(checksum)
    if raw is None:
        with TemporaryDirectory(dir=artifacts) as directory:
            fetch = OfficialFetch(source, {'hosts':[host]}, Path(directory), deadline)
            response = fetch(source,limit=8*MIB)
            if response.url != source:
                raise ValueError('Municipal revision moved from its verified locator')
            raw = response.raw
    if digest(raw) != checksum:
        raise ValueError('Municipal revision differs from the signed role inventory')
    return _pdf_text(raw,deadline)


def _annex_scope(pages):
    source = '\n'.join(pages)
    match = re.findall(r'(?ims)^\s*ANEXO I\s*$\s*(.*?)^\s*ANEXO II\s*$',source)
    if len(match) != 1:
        return None
    lines=match[0].splitlines()
    headers=[(i,m) for i,line in enumerate(lines) if (m:=_AREAS.search(line))]
    if len(headers)!=1 or headers[0][0]==0:
        return None
    index,anchor=headers[0]
    total = re.search(r'Número de',lines[index-1][anchor.end():],re.I)
    if total is None:
        return None
    left,right=anchor.start('area'),anchor.end()+total.start()
    return normalized(' '.join(line[left:right].strip() for line in lines[index+4:]))


def municipal_roles(opening, original, revised, city):
    """Require a single named municipality and matching complete role/workplace annexes."""
    inventory=opening['facts']['it_role_inventory']
    role_inventory=inventory['rows']
    roles={_words(row['title'])+' de '+_words(row['specialty']):row for row in role_inventory}
    issuer=r'\bpoder executivo do municipio de '+re.escape(normalized(city))+r'[.,]'
    heading=normalized(revised[0])
    original_id=PRINT_IDENTITY.findall(normalized(original[0]))
    if (len(original_id)!=1 or PRINT_IDENTITY.findall(heading)!=original_id
            or not re.search(issuer,heading) or len(roles)!=len(role_inventory)
            or len(roles)==0 or _print_roles(revised)!=set(roles)
            or _annex_scope(revised)!=' '.join([_AREA]*len(roles))):
        return None
    return [row['title']+' — '+row['specialty'] for row in roles.values()]
