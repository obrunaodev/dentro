"""Reuse versioned immutable PDF metadata without borrowing a page quality decision."""
import json
import re

VERSION = 1


def cached_link_pages(repo, digest, first, count):
    """Read at most eight metadata pages under the exact immutable PDF digest."""
    if not isinstance(digest,str) or not re.fullmatch('[a-f0-9]{64}',digest) or type(first) is not int or first<1 or type(count) is not int or not 1<=count<=8:
        raise ValueError('Invalid cached PDF link range')
    with repo.connection() as db:
        rows=db.execute('SELECT page,payload FROM gazette_pdf_link_pages WHERE digest=? AND version=? AND page>=? AND page<?',
                        (digest,VERSION,first,first+count)).fetchall()
    return {row['page']:json.loads(row['payload']) for row in rows}


def metadata_packet(output, digest, first, count):
    """Check a supervised metadata packet and leave native page packets intact."""
    if (not isinstance(output,str) or len(output.encode())>10*1024*1024 or not isinstance(digest,str)
            or not re.fullmatch('[a-f0-9]{64}',digest) or type(first) is not int or not 1<=first<=10000
            or type(count) is not int or not 1<=count<=8):
        raise ValueError('Invalid PDF metadata response')
    head, separator, remainder=output.partition('\n')
    packet=json.loads(head)
    if (not separator or not isinstance(packet,dict) or packet.get('kind')!='pdf_internal_links'
            or type(packet.get('version')) is not int or packet['version']!=VERSION or packet.get('digest')!=digest
            or type(packet.get('total_pages')) is not int or not 1<=packet['total_pages']<=10000
            or not isinstance(packet.get('pages'),dict)):
        raise ValueError('Invalid PDF metadata identity')
    expected={str(number) for number in range(first,min(first+count,packet['total_pages']+1))}
    if not expected or set(packet['pages'])!=expected:
        raise ValueError('Incomplete PDF metadata range')
    for number, links in packet['pages'].items():
        if not isinstance(links,list) or len(links)>128 or any(not isinstance(link,dict)
                or link.get('source_page')!=int(number) or link.get('document_sha256')!=digest
                or not isinstance(link.get('state'),str) for link in links):
            raise ValueError('Invalid PDF metadata page')
    return {int(number):links for number,links in packet['pages'].items()},remainder


def retain_link_pages(db, digest, pages):
    """Commit metadata only with the fenced page/index checkpoint."""
    if (not isinstance(digest,str) or not re.fullmatch('[a-f0-9]{64}',digest)
            or not isinstance(pages,dict) or len(pages)>8 or any(type(number) is not int
            or not 1<=number<=10000 or not isinstance(links,list) or len(links)>128 for number,links in pages.items())):
        raise ValueError('Invalid PDF link checkpoint')
    for number,links in pages.items():
        payload=json.dumps(links,ensure_ascii=False,allow_nan=False,sort_keys=True)
        db.execute('INSERT INTO gazette_pdf_link_pages VALUES (?,?,?,?) ON CONFLICT DO NOTHING',(digest,number,VERSION,payload))
        current=db.execute('SELECT payload FROM gazette_pdf_link_pages WHERE digest=? AND page=? AND version=?',(digest,number,VERSION)).fetchone()
        if json.loads(current['payload'])!=links:
            raise ValueError('Conflicting immutable PDF metadata')
