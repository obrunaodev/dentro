"""Assemble persisted current-policy page evidence without extraction on reads."""
from rebuild.institutions.sync import boundary
from rebuild.extraction.queue import _authorize, _context, _identity


def assemble(connection, run_id, *, after_page=0, limit=20):
    """Read a bounded ordered metadata page; never load whole-document candidate JSON."""
    boundary(connection)
    _identity(run_id)
    if type(after_page) is not int or not 0<=after_page<=2000 or type(limit) is not int or not 1<=limit<=100:
        raise ValueError('Bounded checkpoint cursor and limit required')
    with connection.transaction():
        context = _context(connection,run_id)
        _authorize(connection,context)
        totals = connection.execute('''SELECT count(*),count(*) FILTER(WHERE w.state='done'),
            count(*) FILTER(WHERE w.state IN ('done','failed','blocked','exhausted')),
            count(*) FILTER(WHERE d.decision->>'state'='native_evidence')
            FROM public.dentro_iaia_native_page_work w LEFT JOIN public.dentro_iaia_native_decision d ON d.decision_id=w.decision_id
            WHERE w.run_id=%s''', (run_id,)).fetchone()
        rows = connection.execute('''SELECT w.page,w.state,w.attempts,w.failure,d.decision,d.policy_revision,
            d.candidate_id FROM public.dentro_iaia_native_page_work w
            LEFT JOIN public.dentro_iaia_native_decision d ON d.decision_id=w.decision_id
            WHERE w.run_id=%s AND w.page>%s ORDER BY w.page LIMIT %s''', (run_id,after_page,limit+1)).fetchall()
    pages = [{'page':row[0],'checkpoint':row[1],'attempts':row[2],'failure':row[3],
              'decision':row[4],'policy_revision':row[5],'candidate_id':row[6]} for row in rows[:limit]]
    complete = totals[0]==context['page_count']
    status = 'native_evidence' if complete and totals[3]==context['page_count'] else 'needs_repair' if complete and totals[2]==context['page_count'] else 'pending'
    return {'run_id':run_id,'content_digest':context['content_digest'],'scan_id':context['scan_id'],
            'route_generation':context['route_generation'],'policy_revision':context['policy_revision'],
            'page_count':context['page_count'],'status':status,'fact_approval':False,'pages':pages,
            'next_cursor':rows[limit-1][0] if len(rows)>limit else None,'limit':limit}


def read_words(connection, run_id, page, *, after_word=0, limit=200):
    """Read at most one bounded word chunk from a persisted, current-policy page."""
    boundary(connection)
    _identity(run_id)
    if (type(page) is not int or not 1<=page<=2000 or type(after_word) is not int or not 0<=after_word<=100000
            or type(limit) is not int or not 1<=limit<=1000):
        raise ValueError('Bounded page/word cursor and limit required')
    with connection.transaction():
        context = _context(connection,run_id)
        _authorize(connection,context)
        row = connection.execute('''SELECT c.candidate_id,c.candidate->'width',c.candidate->'height',c.candidate->'method',
            jsonb_array_length(c.candidate->'words'),
            (SELECT coalesce(jsonb_agg(value ORDER BY ord),'[]'::jsonb) FROM
              (SELECT value,ord FROM jsonb_array_elements(c.candidate->'words') WITH ORDINALITY t(value,ord)
               WHERE ord>%s ORDER BY ord LIMIT %s) chunk)
            FROM public.dentro_iaia_native_page_work w JOIN public.dentro_iaia_native_decision d ON d.decision_id=w.decision_id
            JOIN public.dentro_iaia_native_candidate c ON c.candidate_id=d.candidate_id WHERE w.run_id=%s AND w.page=%s''',
            (after_word,limit,run_id,page)).fetchone()
    if row is None:
        raise ValueError('No persisted page candidate')
    return {'page':page,'candidate_id':row[0],'width':row[1],'height':row[2],'method':row[3],
            'words':row[5],'next_cursor':after_word+len(row[5]) if after_word+len(row[5])<row[4] else None,'limit':limit}
