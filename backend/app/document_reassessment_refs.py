"""Read bounded exact-reference pages without loading observation payloads."""
import re

# Keep the digest in the ordered key range; ordering only by observation can scan unrelated digests.
QUERY = '''SELECT digest,observation_id,source_id,document_url FROM source_document_references
    WHERE (digest,observation_id,document_url)>(?,?,?) AND digest<=? AND observation_id<=?
    ORDER BY digest,observation_id,document_url LIMIT ?'''


def reference_page(repo, digest, cursor=None, limit=100):
    """Capture a fixed ceiling and resume by observation/URL identity, never offset or payload search."""
    if not isinstance(digest,str) or not re.fullmatch('[a-f0-9]{64}',digest) or type(limit) is not int or not 1<=limit<=100:
        raise ValueError('Invalid exact-reference page request')
    if cursor is not None and (not isinstance(cursor,dict) or set(cursor)!={'upper','after_id','after_url'}
            or type(cursor['upper']) is not int or type(cursor['after_id']) is not int
            or cursor['after_id']>cursor['upper'] or not isinstance(cursor['after_url'],str)):
        raise ValueError('Invalid exact-reference cursor')
    with repo.connection() as db:
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ' if hasattr(db,'raw') else 'BEGIN')
        if cursor is None:
            first=db.execute('SELECT observation_id FROM source_document_references WHERE digest=? ORDER BY observation_id LIMIT 1',(digest,)).fetchone()
            if first is None:
                return {'references':[],'cursor':None,'exhausted':True}
            last=db.execute('SELECT observation_id FROM source_document_references WHERE digest=? ORDER BY observation_id DESC LIMIT 1',(digest,)).fetchone()
            cursor={'upper':last[0],'after_id':first[0]-1,'after_url':''}
        rows=[dict(row) for row in db.execute(QUERY,(digest,cursor['after_id'],cursor['after_url'],digest,cursor['upper'],limit))]
    after=({'after_id':rows[-1]['observation_id'],'after_url':rows[-1]['document_url']} if rows else {})
    return {'references':rows,'cursor':{**cursor,**after},'exhausted':len(rows)<limit}
