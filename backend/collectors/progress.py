"""Distinguish a completed source check from unfinished publication work."""


def collection_complete(result):
    """Require finished pagination and no outstanding document work before reporting completion."""
    if not isinstance(result, dict):
        raise ValueError('Invalid collection result')
    if result.get('status') == 'failed' or result.get('listing_status') == 'failed':
        return False
    if result.get('sweep_complete') is not True:
        return False
    if (result.get('document_batch', {}).get('next_offset', 0)
            or result.get('outstanding_documents', 0)
            or result.get('search_batch', {}).get('next_cursor') is not None
            or result.get('retained_pending_batch', {}).get('remaining', 0)):
        return False
    return not any(item.get('document_errors') or item.get('document_deferred')
                   or item.get('discovery_cursor') or item.get('linked_document_batch', {}).get('next_offset', 0)
                   for item in result.get('observations', []))
