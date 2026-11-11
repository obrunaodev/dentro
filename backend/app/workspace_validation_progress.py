"""Keep processing failures visible without reopening evidence during replay."""
import json
from .workspace_views import workspace_documents,workspace_matches


def workspace_validation_progress(repo,identity,preferences,saved):
    """Return account-scoped public file status, excluding previews, facts and chat content."""
    if not isinstance(identity,str) or not isinstance(preferences,dict) or not isinstance(saved,(list,tuple,set)):
        raise ValueError('Invalid workspace progress request')
    with repo.connection() as db:
        row=db.execute('SELECT payload FROM contest_workspaces WHERE id=?',(identity,)).fetchone()
    if row is None:return None
    workspace=json.loads(row['payload'])
    if identity not in saved and (not preferences['configured'] or not workspace_matches(workspace,preferences)):
        return None
    documents=[]
    for document in workspace_documents(repo,identity,include_preview=False):
        if 'validation_progress' in document:
            documents.append({'url':document['url'],'validation_progress':document['validation_progress']})
    # This allowlist deliberately excludes every extracted-text field and catalog fact.
    return {'id':identity,'source_url':workspace['source_url'],'documents':documents,
            'content_available':False,'profile_analysis_allowed':False}
