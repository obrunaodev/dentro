"""Read bounded current independent-character evidence without extraction or verification."""
from rebuild.extraction.queue import _identity,StaleWork
from rebuild.institutions.sync import boundary
from rebuild.repair.verification_store import _selection
from rebuild.repair.verification_policy import RULE_VERSION
from rebuild.repair.verification_union import combine,MAX_PROOFS


def _current(connection,run_id,page,ocr_id,region_decision_id=None):
    _identity(run_id)
    _identity(ocr_id)
    if type(page) is not int or not 1<=page<=2000:
        raise ValueError('Bounded page required')
    selected = _selection(connection,run_id,page,ocr_id,region_decision_id)
    if selected['mode'] not in ('scan_eligible','mixed_eligible'):
        raise ValueError('Current unresolved scan context required')
    return selected


def decisions(connection,run_id,page,ocr_candidate_id,*,after=None,limit=16,region_decision_id=None):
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
        current = _current(connection,run_id,page,ocr_candidate_id,region_decision_id)
        current['run_id']=run_id
        rows = connection.execute('''SELECT decision_id,verification_candidate_id,start_word,end_word,
            decision->>'state' AS alignment_state,'pixels' AS proof_kind,NULL::char(64) AS qualification_id
            FROM public.dentro_iaia_pixel_span_decision
            WHERE native_candidate_id=%s AND ocr_candidate_id=%s AND native_policy_revision=%s
              AND verification_policy_revision=%s AND rule_version=%s AND (start_word,end_word,decision_id)>(%s,%s,%s)
            UNION ALL
            SELECT n.decision_id,n.qualification_id,n.start_word,n.end_word,n.decision->>'state',
              'official_native_counterpart',n.qualification_id
            FROM public.dentro_iaia_native_copy_span_decision n JOIN public.dentro_iaia_native_copy_qualification q
              ON q.qualification_id=n.qualification_id
            WHERE n.native_candidate_id=%s AND n.ocr_candidate_id=%s AND n.native_policy_revision=%s
              AND n.verification_policy_revision=%s AND q.scan_run_id=%s AND q.revoked_at IS NULL
              AND (n.start_word,n.end_word,n.decision_id)>(%s,%s,%s)
            ORDER BY start_word,end_word,decision_id LIMIT %s''',
            (current['native_id'],ocr_candidate_id,current['context']['policy_revision'],current['policy'],RULE_VERSION,*cursor,
             current['native_id'],ocr_candidate_id,current['context']['policy_revision'],current['policy'],run_id,*cursor,limit+1)).fetchall()
        more,rows = len(rows)>limit,rows[:limit]
        next_cursor=[rows[-1][2],rows[-1][3],rows[-1][0]] if more else None
        rows=[row for row in rows if row[6] is None or _eligible_native(connection,row[6],current)]
    columns = ('decision_id','candidate_id','start_word','end_word','candidate_alignment_state','proof_kind','qualification_id')
    return {'decisions':[dict(zip(columns,row)) for row in rows],'next_cursor':next_cursor,'limit':limit,
            'support_requires_current_union':True,'page_approval':False,'fact_approval':False}


def _scope(connection,current,ocr_id,start,end):
    words = connection.execute('''SELECT value FROM public.dentro_iaia_ocr_candidate c,
        jsonb_array_elements(c.candidate->'words') WITH ORDINALITY t(value,ord)
        WHERE c.candidate_id=%s AND ord>%s AND ord<=%s ORDER BY ord LIMIT 64''',(ocr_id,start,end)).fetchall()
    proofs = connection.execute('''SELECT decision_id,start_word,end_word,decision,NULL::char(64) AS qualification_id
        FROM public.dentro_iaia_pixel_span_decision
        WHERE native_candidate_id=%s AND ocr_candidate_id=%s AND native_policy_revision=%s
          AND verification_policy_revision=%s AND rule_version=%s AND start_word<%s AND end_word>%s
        UNION ALL
        SELECT n.decision_id,n.start_word,n.end_word,n.decision,n.qualification_id
        FROM public.dentro_iaia_native_copy_span_decision n JOIN public.dentro_iaia_native_copy_qualification q
          ON q.qualification_id=n.qualification_id
        WHERE n.native_candidate_id=%s AND n.ocr_candidate_id=%s AND n.native_policy_revision=%s
          AND n.verification_policy_revision=%s AND n.start_word<%s AND n.end_word>%s AND q.revoked_at IS NULL
          AND q.scan_run_id=%s
        ORDER BY start_word,end_word,decision_id LIMIT %s''',
        (current['native_id'],ocr_id,current['context']['policy_revision'],current['policy'],RULE_VERSION,end,start,
         current['native_id'],ocr_id,current['context']['policy_revision'],current['policy'],end,start,current['run_id'],MAX_PROOFS+1)).fetchall()
    valid,identities=[],[]
    for row in proofs[:MAX_PROOFS]:
        if row[4] is None or _eligible_native(connection,row[4],current):
            valid.append(row[3])
            identities.append(row[0])
    return [row[0] for row in words],valid,len(proofs)>MAX_PROOFS,identities


def _eligible_native(connection,qualification_id,current):
    from rebuild.repair.native_copy_store import _active
    try:
        value,selection = _active(connection,qualification_id)
    except StaleWork:
        return False
    return value['scan_run']==current['run_id'] and selection['scan']['context']==current['context']


def _native_evidence(connection,current,decision_id):
    from rebuild.repair.native_copy_store import _active
    row = connection.execute('''SELECT d.decision,d.qualification_id,d.start_word,d.end_word
        FROM public.dentro_iaia_native_copy_span_decision d
        WHERE d.decision_id=%s AND d.native_candidate_id=%s AND d.ocr_candidate_id=%s
          AND d.native_policy_revision=%s AND d.verification_policy_revision=%s''',
        (decision_id,current['native_id'],current['ocr_id'],current['context']['policy_revision'],current['policy'])).fetchone()
    if row is None:
        return None
    value,selected = _active(connection,row[1])
    if value['scan_run']!=current['run_id'] or selected['scan']['context']!=current['context']:
        raise ValueError('Native-copy proof belongs to another reviewed source qualification')
    words = connection.execute('''SELECT word FROM public.dentro_iaia_native_candidate c,
        jsonb_array_elements(c.candidate->'words') WITH ORDINALITY t(word,ord)
        WHERE c.candidate_id=%s AND ord-1=ANY(%s::int[]) ORDER BY ord LIMIT 64''',
        (value['copy_native_id'],row[0]['preferred_native_word_orders'])).fetchall()
    literal = {'proof_kind':'official_native_counterpart','qualification_id':row[1],
               'document_sha256':value['copy_digest'],'native_candidate_id':value['copy_native_id'],
               'page':value['copy_page'],'words':[word[0] for word in words]}
    return row[0],literal,None,row[2],row[3]


def evidence(connection,run_id,page,ocr_candidate_id,decision_id,*,region_decision_id=None):
    """Read one receipt plus the bounded union of all current overlapping proof ranges."""
    boundary(connection)
    _identity(decision_id)
    with connection.transaction():
        current = _current(connection,run_id,page,ocr_candidate_id,region_decision_id)
        current['run_id']=run_id
        row = connection.execute('''SELECT d.decision,c.candidate,c.profile,d.start_word,d.end_word
            FROM public.dentro_iaia_pixel_span_decision d JOIN public.dentro_iaia_pixel_verification_candidate c
              ON c.candidate_id=d.verification_candidate_id
            WHERE d.decision_id=%s AND d.native_candidate_id=%s AND d.ocr_candidate_id=%s
              AND d.native_policy_revision=%s AND d.verification_policy_revision=%s AND d.rule_version=%s''',
            (decision_id,current['native_id'],ocr_candidate_id,current['context']['policy_revision'],current['policy'],RULE_VERSION)).fetchone()
        if row is None:
            row = _native_evidence(connection,current,decision_id)
            if row is None:
                raise ValueError('No current independently supported/pending decision selects this evidence')
        words,proofs,exhausted,_ = _scope(connection,current,ocr_candidate_id,row[3],row[4])
        # The bounded range union shares the writer's existing policy lock, so
        # an opposed proof cannot commit between this snapshot and its union.
        selected = combine(words,proofs,exhausted=exhausted,excluded_word_orders=current.get('excluded_word_orders',[]))
    return {'decision_id':decision_id,'candidate_alignment':row[0],'current':selected,'candidate':row[1],
            'profile':row[2],'ocr_words':words,'start_word':row[3],'end_word':row[4],
            'native_policy_revision':current['context']['policy_revision'],'verification_policy_revision':current['policy'],
            'read_time_evidence':True,'write_capability':False,'page_approval':False,'fact_approval':False}
