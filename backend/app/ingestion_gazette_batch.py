"""Collect metadata and optional native pages inside a single supervised CPU child."""
import json
import os
import sys


def extract_batch(path, digest, first, count, native):
    """Emit one complete metadata packet before an optional finite native extraction."""
    if (not isinstance(path,str) or not isinstance(digest,str) or type(first) is not int or first<1
            or type(count) is not int or not 1<=count<=8 or not isinstance(native,list)
            or len(native) not in (0,2) or any(type(value) is not int for value in native)):
        raise ValueError('Invalid supervised gazette metadata request')
    if native and not (first<=native[0]<first+count and 1<=native[1]<=first+count-native[0]):
        raise ValueError('Native range exceeds metadata turn')
    os.environ['CUDA_VISIBLE_DEVICES']=''
    os.environ['DENTRO_AGENT_ENABLED']='0'
    from pypdf import PdfReader
    from .positional_url_evidence import pinned_pdf
    from .pdf_internal_links import internal_links
    from .ingestion_gazette_link_cache import VERSION
    with pinned_pdf(path,digest) as pinned:
        total=len(PdfReader(pinned).pages)
        numbers=list(range(first,min(first+count,total+1)))
        links=internal_links(pinned,digest,numbers)
        packet={'kind':'pdf_internal_links','version':VERSION,'digest':digest,'total_pages':total,
                'pages':{str(number):[link for link in links if link['source_page']==number] for number in numbers}}
        print(json.dumps(packet,ensure_ascii=False,allow_nan=False),flush=True)
        if native:
            from .ingestion_pdf import _extract
            _extract(pinned,*native)


if __name__=='__main__':
    extract_batch(sys.argv[1],sys.argv[2],int(sys.argv[3]),int(sys.argv[4]),json.loads(sys.argv[5]))
