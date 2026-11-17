"""Read bounded current independent-character evidence without extraction or verification."""
from rebuild.extraction.queue import _identity
from rebuild.listings.store import boundary
from .verification_store import _selection
from .verification_policy import RULE_VERSION
from .verification_union import combine,MAX_PROOFS


def _current(connection,run_id,page,ocr_id):
    _identity(run_id)
    _identity(ocr_id)
    if type(page) is not int or not 1<=page<=2000:
        raise ValueError('Bounded page required')
    selected = _selection(connection,run_id,page,ocr_id)
    if selected['mode']!='scan_eligible':
        raise ValueError('Current unresolved scan context required')
    return selected


def decisions(connection,run_id,page,ocr_candidate_id,*,after=None,limit=16):
    """List bounded audit summaries with a composite cursor; alignment alone is never current approval."""
    boundary(connection)
    if type(limit) is not int or not 1<=limit<=64:
        raise ValueError('Bounded verification decision limit required')
    if after is not None:
        if (type(after) is not tuple or len(after)!=3 or any(type(n) is not int for n in after[:2])
                or not 0<=after[0]<after[1]<=100000):
            raise ValueError('Composite start/end/decision cursor required')
        _identity(after[2])
    cursor = (-1,-1,'0'*64) if after is None else after
    with connection.transaction():
        current = _current(connection,run_id,page,ocr_candidate_id)
        rows = connection.execute('''SELECT decision_id,verification_candidate_id,start_word,end_word,
            decision->>'state' FROM public.dentro_iaia_pixel_span_decision
            WHERE native_candidate_id=%s AND ocr_candidate_id=%s AND native_policy_revision=%s
              AND verification_policy_revision=%s AND rule_version=%s AND (start_word,end_word,decision_id)>(%s,%s,%s)
            ORDER BY start_word,end_word,decision_id LIMIT %s''',
            (current['native_id'],ocr_candidate_id,current['context']['policy_revision'],current['policy'],RULE_VERSION,*cursor,limit+1)).fetchall()
    more,rows = len(rows)>limit,rows[:limit]
    columns = ('decision_id','candidate_id','start_word','end_word','candidate_alignment_state')
    return {'decisions':[dict(zip(columns,row)) for row in rows],
            'next_cursor':[rows[-1][2],rows[-1][3],rows[-1][0]] if more else None,'limit':limit,
            'support_requires_current_union':True,'page_approval':False,'fact_approval':False}


def _scope(connection,current,ocr_id,start,end):
    words = connection.execute('''SELECT value FROM public.dentro_iaia_ocr_candidate c,
        jsonb_array_elements(c.candidate->'words') WITH ORDINALITY t(value,ord)
        WHERE c.candidate_id=%s AND ord>%s AND ord<=%s ORDER BY ord LIMIT 64''',(ocr_id,start,end)).fetchall()
    proofs = connection.execute('''SELECT decision FROM public.dentro_iaia_pixel_span_decision
        WHERE native_candidate_id=%s AND ocr_candidate_id=%s AND native_policy_revision=%s
          AND verification_policy_revision=%s AND rule_version=%s AND start_word<%s AND end_word>%s
        ORDER BY start_word,end_word,decision_id LIMIT %s''',
        (current['native_id'],ocr_id,current['context']['policy_revision'],current['policy'],RULE_VERSION,end,start,MAX_PROOFS+1)).fetchall()
    return [row[0] for row in words],[row[0] for row in proofs[:MAX_PROOFS]],len(proofs)>MAX_PROOFS


def evidence(connection,run_id,page,ocr_candidate_id,decision_id):
    """Read one receipt plus the bounded union of all current overlapping proof ranges."""
    boundary(connection)
    _identity(decision_id)
    with connection.transaction():
        current = _current(connection,run_id,page,ocr_candidate_id)
        row = connection.execute('''SELECT d.decision,c.candidate,c.profile,d.start_word,d.end_word
            FROM public.dentro_iaia_pixel_span_decision d JOIN public.dentro_iaia_pixel_verification_candidate c
              ON c.candidate_id=d.verification_candidate_id
            WHERE d.decision_id=%s AND d.native_candidate_id=%s AND d.ocr_candidate_id=%s
              AND d.native_policy_revision=%s AND d.verification_policy_revision=%s AND d.rule_version=%s''',
            (decision_id,current['native_id'],ocr_candidate_id,current['context']['policy_revision'],current['policy'],RULE_VERSION)).fetchone()
        if row is None:
            raise ValueError('No current independently supported/pending decision selects this evidence')
        words,proofs,exhausted = _scope(connection,current,ocr_candidate_id,row[3],row[4])
        # The bounded range union shares the writer's existing policy lock, so
        # an opposed proof cannot commit between this snapshot and its union.
        selected = combine(words,proofs,exhausted=exhausted)
    return {'decision_id':decision_id,'candidate_alignment':row[0],'current':selected,'candidate':row[1],
            'profile':row[2],'ocr_words':words,'start_word':row[3],'end_word':row[4],
            'native_policy_revision':current['context']['policy_revision'],'verification_policy_revision':current['policy'],
            'read_time_evidence':True,'write_capability':False,'page_approval':False,'fact_approval':False}
