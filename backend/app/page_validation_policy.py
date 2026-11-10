"""Identify the installed validation rules and independent extraction toolchain."""
import hashlib
from importlib.metadata import version
import os
from pathlib import Path
import subprocess

from .ingestion_storage import identity


def runtime_policy_fields():
    """Fingerprint validation code and tool options before entering database transactions."""
    root = Path(__file__).parent
    names = ('page_validation_cpu.py','page_validation_proposal.py','document_quality.py',
             'document_stages.py','pdf_ocr.py','pdf_text.py','positional_url_evidence.py','vision_evidence.py')
    revision = identity({name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in names})
    tools = {}
    for name, flag in (('tesseract','--version'),('pdftotext','-v')):
        output = subprocess.run([name,flag],capture_output=True,timeout=3,check=True)
        tools[name] = (output.stdout+output.stderr).decode('utf-8').splitlines()[0]
    options = identity({'tools':tools,'pypdf':version('pypdf'),
                        'languages':os.environ.get('DENTRO_OCR_LANGUAGES','por+eng')})
    return revision, options, 'deps-ocr-proof-v1'
