"""Read bounded unverified OCR observations after current source/native-policy checks."""
from rebuild.extraction.queue import _identity
from rebuild.institutions.sync import boundary
from rebuild.repair.scan import _page
from rebuild.repair.scan_policy import RULE_VERSION


def words(connection,run_id,page,candidate_id,*,after_word=0,limit=200):
    """Read raw OCR words as pending observations only; this never invokes OCR or literal review."""
    boundary(connection)
    _identity(run_id)
    _identity(candidate_id)
    if (type(page) is not int or not 1<=page<=2000 or type(after_word) is not int or not 0<=after_word<=100000
            or type(limit) is not int or not 1<=limit<=1000):
        raise ValueError('Bounded OCR page/word cursor required')
    with connection.transaction():
        context,native_id,mode,_ = _page(connection,run_id,page)
        if mode!='scan_eligible':
            raise ValueError('Current empty-native scan context required')
        row = connection.execute('''SELECT c.candidate->>'render_sha256',c.candidate->'requested_crop',
            c.candidate->'rendering',c.runtime_digest,jsonb_array_length(c.candidate->'words'),
            (SELECT coalesce(jsonb_agg(value ORDER BY ord),'[]'::jsonb) FROM
              (SELECT value,ord FROM jsonb_array_elements(c.candidate->'words') WITH ORDINALITY t(value,ord)
               WHERE ord>%s ORDER BY ord LIMIT %s) chunk)
            FROM public.dentro_iaia_ocr_candidate c JOIN public.dentro_iaia_ocr_observation_decision d ON d.ocr_candidate_id=c.candidate_id
            WHERE c.candidate_id=%s AND c.content_digest=%s AND c.page=%s AND d.native_candidate_id=%s
              AND d.native_policy_revision=%s AND d.rule_version=%s''',
            (after_word,limit,candidate_id,context['content_digest'],page,native_id,context['policy_revision'],RULE_VERSION)).fetchone()
    if row is None:
        raise ValueError('No current OCR observation decision selects this candidate')
    return {'candidate_id':candidate_id,'native_candidate_id':native_id,'document_sha256':context['content_digest'],
            'page':page,'native_policy_revision':context['policy_revision'],'render_sha256':row[0],
            'requested_crop':row[1],'rendering':row[2],'runtime_digest':row[3],'words':row[5],
            'literal_verified':False,'fact_approval':False,'word_state':'pending_independent_literal_support',
            'next_cursor':after_word+len(row[5]) if after_word+len(row[5])<row[4] else None,'limit':limit}
