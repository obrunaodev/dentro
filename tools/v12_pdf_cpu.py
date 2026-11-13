"""Emit pending layout/OCR page packets for the bounded V12 CPU subprocess."""
import json
import os
import sys
from contextlib import redirect_stdout


def main():
    """Extract one physical page without loading a GPU or accepting its contents."""
    if len(sys.argv)!=4 or sys.argv[2] not in ('layout','ocr'):
        raise ValueError('Expected PDF path, CPU stage and page')
    path,stage,number=sys.argv[1],sys.argv[2],int(sys.argv[3])
    os.environ.update(CUDA_VISIBLE_DEVICES='',DENTRO_LAYOUT_DEVICE='cpu',DENTRO_AGENT_ENABLED='0',HF_HUB_OFFLINE='1')
    from pypdf import PdfReader
    from app.document_stages import layout_batch,ocr_stage
    total=len(PdfReader(path).pages)
    if not 1<=number<=total:raise ValueError('Invalid physical PDF page')
    with redirect_stdout(sys.stderr):
        page=layout_batch(path,number,number)[0] if stage=='layout' else ocr_stage(path,number)
    print(json.dumps({'total_pages':total,'first_page':number}),flush=True)
    print(json.dumps({**page,'validation':{'accepted':False,'reason':'worker_decision_required'}},allow_nan=False),flush=True)


if __name__=='__main__':main()
