"""Read bounded mixed-region observations and retained token gaps without running CPU producers."""
from rebuild.extraction.queue import _identity
from rebuild.institutions.sync import boundary
from rebuild.repair.mixed import selection


def read_region(connection,run_id,page,region_id,*,after=0,limit=200,held_tokens=False):
    """Return a bounded word or held-token chunk while preserving exact native/region authority."""
    boundary(connection)
    _identity(run_id)
    _identity(region_id)
    if (type(page) is not int or not 1<=page<=2000 or type(after) is not int or not 0<=after<=100000
            or type(limit) is not int or not 1<=limit<=200 or type(held_tokens) is not bool):
        raise ValueError('Bounded mixed-region cursor required')
    field='pending_token_refs' if held_tokens else 'words'
    with connection.transaction():
        current=selection(connection,run_id,page,region_id)
        result={'region_id':region_id,'region':current['region'],'native_candidate_id':current['native_id'],
                'native_policy_revision':current['context']['policy_revision'],'native_preserved':True,
                'literal_verified':False,'page_completeness':False,'fact_approval':False,'read_time_evidence':True,'write_capability':False}
        if current['region']['status']!='observations_pending':
            return result
        # Field names are two fixed program literals; values remain bound parameters.
        row=connection.execute(f'''SELECT jsonb_array_length(coalesce(candidate->'{field}','[]'::jsonb)),
            (SELECT coalesce(jsonb_agg(value ORDER BY ord),'[]'::jsonb) FROM
              (SELECT value,ord FROM jsonb_array_elements(coalesce(candidate->'{field}','[]'::jsonb)) WITH ORDINALITY t(value,ord)
               WHERE ord>%s ORDER BY ord LIMIT %s) chunk),candidate->>'original_render_sha256',candidate->>'render_sha256',
               candidate->'derivation',candidate->'word_source_orders',jsonb_array_length(coalesce(candidate->'pending_token_refs','[]'::jsonb))
            FROM public.dentro_iaia_ocr_candidate WHERE candidate_id=%s''',(after,limit,current['ocr_id'])).fetchone()
        result.update(candidate_id=current['ocr_id'],items=row[1],item_kind='held_tokens' if held_tokens else 'words',
            next_cursor=after+len(row[1]) if after+len(row[1])<row[0] else None,limit=limit,
            original_render_sha256=row[2],render_sha256=row[3],derivation=row[4],
            word_source_orders=row[5][after:after+limit] if row[5] is not None and not held_tokens else None,
            held_token_count=row[6],excluded_word_orders=current['excluded_word_orders'])
    return result
