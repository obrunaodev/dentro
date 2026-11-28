"""Assign every rebuild and tools module a layer, and list imports that point to a higher layer.

`python -m rebuild.infra.layers --write` rewrites layer_allow.json from today's violations.
test_layers fails on a violation missing from that file and on an entry that no longer occurs,
so the file can only shrink unless someone rewrites it on purpose.
"""
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALLOW = Path(__file__).with_name('layer_allow.json')
# ops is last: it may import anything, and nothing below it may import ops.
ORDER = ['core', 'delivery', 'transport', 'registry', 'acquisition', 'extraction', 'interpretation', 'product', 'ops']
PACKAGES = {
    'core': 'core', 'delivery': 'delivery', 'transport': 'transport',
    'geography': 'registry', 'institutions': 'registry', 'publishers': 'registry', 'inventory': 'registry',
    'blind': 'acquisition', 'evidence': 'acquisition', 'listings': 'acquisition',
    'extraction': 'extraction', 'native': 'extraction', 'repair': 'extraction',
    'events': 'interpretation',
    'catalog': 'product', 'accounts': 'product',
    'infra': 'ops', 'migrations': 'ops', 'storage': 'ops', 'automation': 'ops',
}
# Modules whose layer differs from their package's, from the audit in refactor-plan.md section 3.
# catalog/wire, auth, delivery_outbox and accounts/private_{transport,delivery} stay product:
# step 2.2 found they hold catalog and account logic (phase2-foundations.md).
MODULES = {
    'rebuild.events.transport': 'acquisition',
    # The production S3 client: the evidence archive and private uploads call it.
    'rebuild.storage.sigv4': 'acquisition',
}
# catalog is product unless named here (step 3.3, phase3-layers.md). The boundary: rules that derive
# concurso facts from evidence, and the iaia tables that record them, are interpretation; publishing those
# facts (outbox, *_delivery, wire codecs, receivers, previews, consultation, the API) is product.
CATALOG = {
    # Only the configured PostgreSQL connection; no domain terms.
    'core': ('database',),
    # Which institution, gazette name or issuer identity a handoff proof belongs to.
    'registry': ('handoff_canonical_issuer', 'handoff_issuer_policy', 'handoff_opening_authority'),
    'interpretation': (
        'act_assembly', 'act_evidence', 'act_identity_policy', 'act_identity_store', 'act_scope',
        'act_scope_policy', 'contest_identity_store', 'contest_opening', 'edition_authorization_link',
        'edition_full_allocation', 'edition_opening_policy', 'handoff_amendment_source',
        'handoff_contest_identity', 'handoff_contest_policy', 'identity', 'legacy_edition_evidence',
        'legacy_edition_store', 'notice_handoff_links', 'notice_parent', 'offering_policy', 'offering_store',
        'opening_act_store', 'opening_executor', 'organizer_referral', 'organizer_update',
        'reader_ciga_rendition', 'reader_numbered_parent', 'replacement_row_policy', 'replacement_row_review',
        'replacement_row_store', 'replacement_successor_source', 'reviewed_allocation',
        'reviewed_allocation_store', 'role_matching', 'sinj_followup_delivery', 'workplace_amendments',
        'workplace_original', 'workplace_table_proofs'),
    # Operator commands, image generation and candidate drills; no host service runs them.
    'ops': ('act_identity_cli', 'act_scope_cli', 'build', 'contest_identity_cli', 'images', 'offering_cli',
            'opening_act_cli', 'replay', 'withdrawal'),
}
# listings is acquisition unless named here (step 3.2, phase3-layers.md). Each module is placed by what
# it produces, as its docstring states; a platform reader that also filters concurso wording stays
# acquisition until phase 4 removes the filter.
LISTINGS = {
    # Which publisher, route or issuer serves an institution or territory.
    'registry': (
        'amm_mg_issuer_coverage', 'archive_imprint', 'daily_registry_enrollment', 'dated_edition_links',
        'deepseek_scout', 'dioe_sibling', 'jmg_municipal_coverage', 'member_channel_publishers',
        'member_channels', 'municipal_archive_referrals', 'national_demand', 'national_registry_batch',
        'national_source_leads', 'range_department_roster', 'range_member_channels', 'range_municipal_referral',
        'range_organizer_contract', 'range_registry', 'route_proof', 'scope_onboarding', 'scope_policy',
        'shared_issuer_coverage', 'source_amm_mt', 'source_assomasul', 'source_ba_imap', 'source_ciga',
        'source_directory_edition', 'source_discovery_worker', 'source_gazette_witness', 'source_portal_html',
        'source_recheck_advice', 'source_recheck_queue', 'source_scout', 'source_sigpub', 'source_sinj_archive',
        'source_url_registry', 'supplemental_archive'),
    # Document bytes or pixels into text, regions, cells or glyphs.
    'extraction': (
        'dossier_analysis_gpu', 'dossier_cell_glyph', 'dossier_cell_independent', 'dossier_cell_line_ocr',
        'dossier_counterparts', 'dossier_embedded_number', 'dossier_extraction', 'dossier_extraction_page',
        'dossier_extraction_regions', 'dossier_extraction_store', 'dossier_extraction_vision',
        'dossier_form_marks', 'dossier_glyph_pixels', 'dossier_header_artifacts', 'dossier_table_cells',
        'dossier_table_layout', 'dossier_table_rows', 'edition_scan_screening'),
    # What an acquired act means for a concurso: opening, correction, homologação, roles, places, events.
    'interpretation': (
        'authorization_allocations', 'authorization_leads', 'collective_authority', 'collective_homologation',
        'dossier_analysis', 'dossier_campus', 'dossier_department_chain', 'dossier_event_authority',
        'dossier_event_identity', 'dossier_events', 'dossier_municipal_workplace', 'dossier_queue',
        'dossier_replay', 'dossier_role_workplaces', 'dossier_signature_scope', 'dossier_vacancy_acts',
        'edition_role_lines', 'faculty_amendment_scope', 'faculty_opening_areas', 'faculty_specialties',
        'municipal_notice_citation', 'notice_event_recheck', 'organizer_preopening', 'range_active_availability',
        'range_bcb_history', 'range_department_amendments', 'range_dou_authorizations', 'range_pbh_joint',
        'range_pbh_roles', 'range_pbh_self_run', 'range_rfb_history', 'range_trf5_acts', 'range_trf5_citations',
        'range_trf6_dou_court', 'range_trf6_staff', 'reader_ciga_final_roles', 'reader_ciga_finality',
        'reader_ciga_lifecycle', 'reader_ciga_notices', 'reader_compound_correction', 'reader_compound_opening',
        'reader_historic_opening', 'reader_issue_opening', 'reader_municipal_opening',
        'reader_numbered_correction', 'reader_running_masthead', 'reader_sp_state_opening',
        'reader_statutory_opening', 'scout_banca_intake', 'scout_consolidated_edital', 'scout_gazette_opening',
        'scout_opening_admission', 'scout_organizer', 'scout_pdf_organizer', 'scout_signed_organizer',
        'sinj_authorizations', 'sinj_followups', 'sinj_parent_opening'),
    # An operator command; nothing imports it and no host runs it.
    'ops': ('recheck_ciga_openings',),
}
for package, groups in (('catalog', CATALOG), ('listings', LISTINGS)):
    MODULES.update({f'rebuild.{package}.{name}': layer for layer, names in groups.items() for name in names})


def modules():
    """Module name -> file, for every .py file under rebuild/ and tools/."""
    found = {}
    for base in ('rebuild', 'tools'):
        for path in sorted((ROOT / base).rglob('*.py')):
            parts = path.relative_to(ROOT).with_suffix('').parts
            if '__pycache__' not in parts:
                found['.'.join(parts[:-1] if parts[-1] == '__init__' else parts)] = path
    return found


def layer(module):
    parts = module.split('.')
    if parts[0] == 'tools' or parts[-1] in ('run', 'verify') or parts[-1].startswith(('test_', 'verify_')):
        return 'ops'
    return MODULES.get(module) or PACKAGES[parts[1]]


def _imports(path, known):
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names if alias.name in known)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            # `from rebuild.catalog import wire` names modules; `from rebuild.catalog.wire import check` does not.
            submodules = [f'{node.module}.{alias.name}' for alias in node.names]
            submodules = [name for name in submodules if name in known]
            yield from submodules or ([node.module] if node.module in known else [])


def violations():
    known = modules()
    found = set()
    for module, path in known.items():
        for target in _imports(path, known):
            if ORDER.index(layer(target)) > ORDER.index(layer(module)):
                found.add((module, target))
    return sorted(found)


if __name__ == '__main__':
    if sys.argv[1:] != ['--write']:
        raise SystemExit('usage: python -m rebuild.infra.layers --write')
    ALLOW.write_text('[\n' + ',\n'.join(json.dumps(list(pair)) for pair in violations()) + '\n]\n')
    print('wrote', ALLOW)
