"""Identify the exact native interpretation input without consuming its network budgets."""
import hashlib

from .ingestion_opening_header import NATIVE_IDENTITY_POLICY
from .ingestion_storage import identity


def native_identity_input(context, payload, issuer):
    """Bind one policy interpretation to its original bytes, physical receipt and current legal issuer."""
    if (not isinstance(context, dict) or not isinstance(payload, dict)
            or issuer is not None and (not isinstance(issuer, str) or not issuer.strip())
            or not {'source_id', 'record_key', 'record_revision', 'reader_revision', 'definition', 'publisher'} <= context.keys()
            or not {'url', 'sha256', 'archive_key', 'selector', 'encoding_evidence', 'lead_pdf'} <= payload.keys()
            or not isinstance(payload['lead_pdf'], dict) or not isinstance(payload['lead_pdf'].get('document'), dict)):
        raise ValueError('Invalid native identity interpretation input')
    lead = payload['lead_pdf']
    native = lead.get('native')
    if native is not None and (not isinstance(native, dict) or not isinstance(native.get('output'), str)
                               or len(native['output']) > 250000 or not isinstance(native.get('turn_id'), str)):
        raise ValueError('Invalid retained native output token')
    review = context['publisher'].get('authority_review', {})
    return identity({'policy': NATIVE_IDENTITY_POLICY, 'source': context['source_id'],
        'record': context['record_key'], 'revision': context['record_revision'], 'reader': context['reader_revision'],
        'definition': identity(context['definition']), 'issuer': issuer,
        'institution_id': context['publisher'].get('institution_id'),
        'authority': {key: review.get(key) for key in ('verified_scope', 'verified_namespace', 'verified_institution', 'evidence_url')},
        'html': {key: payload[key] for key in ('url', 'sha256', 'archive_key', 'selector', 'encoding_evidence')},
        'link': lead.get('link'), 'document': {key: lead['document'].get(key) for key in ('url', 'sha256', 'archive_key')},
        'native': None if native is None else {'turn_id': native['turn_id'],
            'output_sha256': hashlib.sha256(native['output'].encode()).hexdigest()}})
