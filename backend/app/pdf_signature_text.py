"""Preserve visible signature-widget text omitted by PDF layout exporters."""
import copy
import hashlib
import math

from pypdf import PdfReader
from .pdf_internal_links import _geometry,_words,_literal
from .positional_url_evidence import pinned_pdf


def preserve_signature_text(path,pages):
    """Append bounded original appearance text as an untrusted extraction candidate."""
    if not isinstance(path,str) or not isinstance(pages,list) or not 1<=len(pages)<=16 or any(
            not isinstance(page,dict) or type(page.get('page')) is not int or page['page']<1 or not isinstance(page.get('text'),str) for page in pages):
        raise ValueError('Invalid signature appearance extraction batch')
    with open(path,'rb') as source:body=source.read(25*1024*1024+1)
    if len(body)>25*1024*1024:raise ValueError('Signature appearance PDF exceeds size bound')
    digest=hashlib.sha256(body).hexdigest()
    result=copy.deepcopy(pages)
    with pinned_pdf(path,digest) as pinned:
        reader=PdfReader(pinned)
        if reader.is_encrypted or any(page['page']>len(reader.pages) for page in result):
            raise ValueError('Signature appearance page is outside the PDF')
        for content in result:
            physical=reader.pages[content['page']-1]
            annotations=physical.get('/Annots',[])
            if len(annotations)>128:raise ValueError('Too many signature annotations')
            if not any(ref.get_object().get('/Subtype')=='/Widget' and ref.get_object().get('/FT')=='/Sig' for ref in annotations):continue
            try:width,height=_geometry(physical)
            except ValueError:
                content['signature_appearance_issue']='unsupported_geometry'
                continue
            words=None
            for ordinal,ref in enumerate(annotations):
                annotation=ref.get_object()
                if annotation.get('/Subtype')!='/Widget' or annotation.get('/FT')!='/Sig' or '/N' not in annotation.get('/AP',{}):continue
                rect=[float(value) for value in annotation.get('/Rect',[])]
                if len(rect)!=4 or not all(math.isfinite(value) for value in rect):continue
                left,bottom,right,top=max(0,rect[0]),max(0,rect[1]),min(width,rect[2]),min(height,rect[3])
                # A small visible signature appearance is separate from document body ownership.
                if not (left<right and bottom<top and (right-left)*(top-bottom)<=width*height*.1):continue
                if words is None:words=_words(pinned,content['page'])
                text=_literal(words,[left,bottom,right,top],height)
                if not text or len(text)>1000 or ' '.join(text.split()) in ' '.join(content['text'].split()):continue
                content['text']+='\n'+text
                content.setdefault('signature_appearance_evidence',[]).append({'digest':digest,'page':content['page'],
                    'annotation':ordinal,'rect':[left,bottom,right,top],'text_sha256':hashlib.sha256(text.encode()).hexdigest()})
    return result
