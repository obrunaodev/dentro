"""Revalidate a typed opening-PDF preview separately from immutable publisher records."""
import hashlib
import json

from collectors.archive import read_public_archive
from collectors.banks import normalized
from collectors.sources import LIMIT, PDF_LIMIT
from .ingestion_encoding_context import current_inspection
from .ingestion_lead_links import opening_pdf_link, section_lead_scope
from .ingestion_opening_header import opening_preview_identity
from .ingestion_pdf import _page_result
from .ingestion_routes import RouteChanged
from .ingestion_storage import identity

PROOF_KIND = 'explicit_opening_pdf'
POLICY = 1


def expected_issuer(db, publisher):
    """Use the current approved legal institution identity, never a publisher label or hostname."""
    institution = publisher.get('institution_id')
    row = db.execute('SELECT payload FROM ingestion_organizations WHERE id=?', (institution,)).fetchone() if institution else None
    name = json.loads(row['payload']).get('name') if row is not None else publisher.get('authority_review', {}).get('verified_institution')
    return name if isinstance(name, str) and name.strip() else None


def verified_lead(db, context, workspace=None):
    """Reparse current row, supervised native pages and exact operative identity before consuming a lead proof."""
    if (context['publisher'].get('kind') != 'institution'
            or context['definition']['config'].get('record_reader', {}).get('mode') not in ('institution_hierarchy', 'institution_sections', 'institution_menu')):
        raise RouteChanged('Opening PDF proof requires its qualified institutional scoped reader')
    inspection = context.get('inspection')
    if inspection is None or not current_inspection(inspection):
        raise RouteChanged('Opening PDF requires current archived HTML interpretation')
    proof = inspection.get('lead_pdf')
    if (not isinstance(proof, dict) or proof.get('proof_kind') != PROOF_KIND
            or type(proof.get('policy')) is not int or proof['policy'] != POLICY
            or proof.get('stage') != 'verified'):
        raise RouteChanged('Opening PDF proof subtype is unsupported or incomplete')
    _, html = read_public_archive(inspection['archive_key'], inspection['sha256'], LIMIT)
    if context['definition']['config'].get('record_reader', {}).get('mode') == 'institution_menu':
        from .ingestion_menu_detail import qualify_menu_detail
        selector = qualify_menu_detail(html, inspection['url'], context['record']['title'], inspection['encoding_evidence'])
        if selector is None or selector != inspection['selector']:
            raise RouteChanged('Menu opening proof requires its observed exact edition detail scope')
    section = section_lead_scope(context)
    if section is not None and inspection.get('section_proof') != section['proof']:
        raise RouteChanged('Opening PDF requires its exact original section proof')
    selected = opening_pdf_link(html, inspection['url'], inspection['selector'], inspection['encoding_evidence'], section)
    if selected.get('state') != 'pending' or selected['link'] != proof['link']:
        raise RouteChanged('Opening PDF link no longer matches its exact archived row')
    document = proof['document']
    if document.get('url') != proof['link']['url'] or document.get('media_type') != 'application/pdf':
        raise RouteChanged('Opening PDF receipt belongs to another literal link')
    _, body = read_public_archive(document['archive_key'], document['sha256'], PDF_LIMIT)
    if not body.startswith(b'%PDF-') or b'%%EOF' not in body[-16384:]:
        raise RouteChanged('Opening PDF bytes failed integrity validation')
    pages = native_preview_pages(db, proof, context)
    issuer = expected_issuer(db, context['publisher'])
    if issuer is None:
        raise RouteChanged('Opening PDF has no current verified institution identity')
    parsed = opening_preview_identity(pages, issuer)
    if parsed.get('state') != 'verified' or parsed != proof['identity']:
        raise RouteChanged('Opening PDF header or operative issuer requires revalidation')
    if not matching_row_header(proof['link'], parsed):
        raise RouteChanged('Opening PDF header disagrees with its explicit official publication row')
    row_date = proof['link']['published_on']
    if parsed['published_on'] is not None and row_date is not None and parsed['published_on'] != row_date:
        raise RouteChanged('Opening PDF and its official row disagree on publication date')
    if workspace is not None:
        if workspace.get('notice_id') != parsed['notice_id'] or workspace.get('institution') != issuer:
            raise RouteChanged('Opening PDF belongs to a different canonical concurso identity')
    return proof


def matching_row_header(link, parsed):
    """A numbered official row cannot lend its opening link to a different dated act."""
    row = link['dated_header']
    if row is None:
        return True
    return (all(row[key] == parsed[key] for key in ('notice_id', 'issued_on'))
            and (row['header_issuer'] is None or normalized(row['header_issuer']) == normalized(parsed['header']['header_issuer'] or '')))


def native_preview_pages(db, proof, context):
    """Bind no more than two accepted native pages to their real supervised input and exit receipt."""
    native = proof.get('native')
    if (not isinstance(native, dict) or not isinstance(native.get('output'), str)
            or len(native['output']) > 250000 or not isinstance(native.get('turn_id'), str)):
        raise ValueError('Invalid bounded native opening preview')
    turn = db.execute('SELECT payload,process_receipt FROM processing_turns WHERE id=?', (native['turn_id'],)).fetchone()
    if turn is None or turn['process_receipt'] is None:
        raise RouteChanged('Opening PDF has no confirmed native process receipt')
    pinned, receipt = json.loads(turn['payload']), json.loads(turn['process_receipt'])
    expected = {'source_id': context['source_id'], 'record_key': context['record_key'],
                'revision': context['record_revision'], 'reader_revision': context['reader_revision'],
                'definition_hash': identity(context['definition']), 'phase': 'pdf',
                'sha256': proof['document']['sha256']}
    if (receipt.get('confirmed_exit') is not True or receipt.get('reason') != 'finished'
            or pinned.get('stage') != 'inspection' or pinned.get('subject_payload') != expected
            or receipt.get('output_sha256') != hashlib.sha256(native['output'].encode()).hexdigest()
            or pinned['input'].get('sha256') != proof['document']['sha256']
            or pinned['input'].get('first') != 1 or pinned['input'].get('count') != 2):
        raise RouteChanged('Opening PDF native output does not match its pinned supervised preview')
    packets = [json.loads(line) for line in native['output'].splitlines()]
    result = _page_result(packets, False)
    if (not 1 <= len(result['pages']) <= 2 or any(page['validation']['accepted'] is not True for page in result['pages'])
            or sum(len(page['text']) for page in result['pages']) > 150000):
        raise ValueError('Opening PDF preview has no accepted bounded native text')
    from .page_validation_readers import required_policy, selected_pages, resolved_page
    policy=required_policy(db,proof['document']['sha256'])
    if policy is not None:
        decisions=selected_pages(db,proof['document']['sha256'],policy,1,len(result['pages']))
        if len(decisions)!=len(result['pages']) or any(value['state']!='accepted' for value in decisions.values()):
            raise RouteChanged('Opening PDF preview requires current validation decisions')
        return [resolved_page(value) for value in decisions.values()]
    return result['pages']


def lead_fingerprint(proof):
    """Pin exact typed proof identity without treating processing time as fresh publisher evidence."""
    return identity({key: proof[key] for key in ('proof_kind', 'policy', 'link', 'document', 'identity', 'native')})
