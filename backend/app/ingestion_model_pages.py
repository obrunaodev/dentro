"""Run current-policy gazette model repair without treating model claims as acceptance."""
import json
import os

from .document_quality import POLICY_VERSION
from .ingestion_storage import transaction
from .job_queue import Acknowledged,JobQueue
from .page_validation_ingress import prepare_cpu_validation,pin_cpu_policy
from .page_validation_model import handoff_model_page
from .page_validation_readers import required_policy,selected_pages
from .pdf_text import ExtractionError


def current_gazette_model(repo, job, cached_only=False):
    """Revalidate retained text first and use inference only for an eligible fresh attempt."""
    from .ingestion_gazette_repair import _repair_context
    runtime=prepare_cpu_validation()
    with transaction(repo) as db:
        index,edition,number=_repair_context(db,job)
        runtime=pin_cpu_policy(db,edition['document']['sha256'],runtime)
        rows=db.execute('''SELECT stage,payload,validation FROM document_page_versions
            WHERE digest=? AND policy_version=? AND page=? ORDER BY stage''',
            (edition['document']['sha256'],POLICY_VERSION,number)).fetchall()
        pinned=[dict(row) for row in rows]
        cached=next((json.loads(row['payload']) for row in rows if row['stage']=='vision'),None)
        explicit=job['payload'].get('explicit_vision_retry') is True
        if cached is not None and not explicit:
            return handoff_model_page(db,repo,job,edition['document'],edition,cached,runtime)
        if cached_only and not explicit:
            raise ExtractionError('Cached model transcription is unavailable')
        _require_cpu_failure(db,edition['document']['sha256'],number,rows)
    if not _vision_available(repo,job):
        return Acknowledged('waiting_vision_dependency')
    from .document_stages import transcribe_vision_page
    from .ingestion_pdf import archived_pdf_path
    page=transcribe_vision_page(archived_pdf_path(edition['document']),number,
        parts=job['payload'].get('vision_parts',{}).get(str(number),1))
    with transaction(repo) as db:
        current_index,current_edition,_=_repair_context(db,job)
        if current_edition['document']!=edition['document'] or current_index['raw_revision']!=index['raw_revision']:
            raise ExtractionError('Model source bytes changed during transcription')
        current=db.execute('''SELECT stage,payload,validation FROM document_page_versions
            WHERE digest=? AND policy_version=? AND page=? ORDER BY stage''',
            (edition['document']['sha256'],POLICY_VERSION,number)).fetchall()
        if [dict(row) for row in current]!=pinned:
            raise ExtractionError('Page evidence changed during transcription')
        return handoff_model_page(db,repo,job,edition['document'],current_edition,page,runtime)


def _require_cpu_failure(db, digest, number, rows):
    if not {'native','layout','ocr'}.issubset({row['stage'] for row in rows}):
        raise ExtractionError('Vision requires all preceding CPU stages')
    policy=required_policy(db,digest)
    selected=selected_pages(db,digest,policy,number,1).get(number) if policy is not None else None
    if selected is None or selected['state']=='accepted' or selected['stage'] not in ('ocr','vision'):
        raise ExtractionError('Vision requires a completed current CPU failure')
    if selected['state']=='unresolved' and selected['reason']!='independent_ocr_not_verified':
        raise ExtractionError('Vision cannot bypass unresolved evidence dependencies')


def _vision_available(repo, job):
    reason=('vision_disabled' if os.environ.get('DENTRO_AGENT_ENABLED','1')!='1'
            else 'vision_url_missing' if not os.environ.get('DENTRO_VISION_URL')
            else 'vision_model_missing' if not os.environ.get('DENTRO_VISION_MODEL') else None)
    if reason is None:
        return True
    JobQueue(repo).defer(job,reason,delay=120)
    return False
