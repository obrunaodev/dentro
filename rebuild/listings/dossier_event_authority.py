"""Load only current accepted act and full-edital evidence for event resolution."""

from io import BytesIO
from pypdf import PdfReader

from rebuild.catalog import legacy_edition_store, lifecycle_wire
from rebuild.delivery.contract import digest as envelope_digest
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.listings import daily_dou_article, daily_edition, dossier_act_pages as act_pages
from rebuild.listings.contest_dossier import _article, _current_edition
from rebuild.listings.dossier_event_identity import opening
from rebuild.transport.http import SourceFailure


def current(connection, job):
    """Read the claimed approval and signed act snapshot inside the authority transaction."""
    work = _current_edition(connection, job)
    if job.act_revision is None:
        if work is None:
            raise SourceFailure('edition_approval_inactive')
        return work, None
    row = connection.execute('''SELECT s.snapshot,o.envelope,o.envelope_digest
        FROM public.dentro_iaia_official_act_snapshot s
        JOIN public.dentro_iaia_official_act_outbox o USING (contest_id,revision)
        WHERE s.contest_id=%s AND s.revision=%s AND NOT EXISTS (
            SELECT 1 FROM public.dentro_iaia_official_act_outbox newer
            WHERE newer.contest_id=s.contest_id AND newer.revision>s.revision)''',
        (job.contest_id, job.act_revision)).fetchone()
    if row is None:
        raise SourceFailure('current_act_authority_unavailable')
    snapshot, envelope, fingerprint = row
    lifecycle_wire.validate_envelope(envelope)
    if (envelope_digest(envelope) != fingerprint
            or lifecycle_wire.public_snapshot(snapshot) != envelope['payload']
            or (snapshot['contest_id'], snapshot['revision']) != (str(job.contest_id), job.act_revision)):
        raise SourceFailure('current_act_authority_invalid')
    return work, snapshot


def opening_act(snapshot):
    """Find the sole accepted opening or explicit republication in the cited act history."""
    if snapshot is None:
        return None
    acts = [act for act in snapshot['acts'] if act['identity']['kind'] == 'edital'
            and act['lifecycle'] in ('edital_published', 'registration_open', 'registration_closed')]
    corrections = [act for act in acts if 'corrects_dou_locator' in act['facts']]
    if len(corrections) == 1:
        return corrections[0]
    if len(acts) > 1:
        raise SourceFailure('opening_act_ambiguous')
    return acts[0] if acts else None


def linked_appointment(snapshot, opening_act):
    """Select a single later banca appointment explicitly related to this opening."""
    if opening_act is None:
        return None
    chain = {act_key(ref) for ref in [opening_act['identity'], *opening_act['references']]}
    opening_refs = {act_key(ref) for ref in opening_act['references']}
    matches = [act for act in snapshot['acts'] if act['lifecycle'] == 'banca_selected'
               and act['published_on'] >= opening_act['published_on']
               and (act_key(act['identity']) in opening_refs
                    or any(act_key(ref) in chain for ref in act['references']))]
    if len(matches) > 1:
        raise SourceFailure('organizer_appointments_ambiguous')
    return matches[0] if matches else None


def _edition_identity(connection, work, snapshot, act):
    approval, candidate = work['approval'], work['candidate']
    if 'legacy_recovery' in approval:
        row = connection.execute(legacy_edition_store._REFERENCE + ' AND o.sequence=%s',
                                 (work['manifest']['reference_sequence'],)).fetchone()
        reference = legacy_edition_store._reference(row, candidate) if row else None
        if reference is None:
            raise SourceFailure('edition_approval_inactive')
        _, reference, issuer, _, _ = reference
        accepted = reference['opening']
        role = reference['offering']['title']
        year = accepted.get('edition_year') or int(accepted['signed_on'][:4])
    else:
        accepted, issuer = approval['decision'], approval['authority'][0]
        role = accepted['role']['title']
        year = accepted['edition_year']
    if act is not None:
        issuer = snapshot['beneficiary']['name']
    gazette = act['facts'].get('official_gazette_url', candidate['gazette_url']) if act else candidate['gazette_url']
    return opening(issuer, f"{accepted['number']}/{year}", candidate['date'], gazette, role=role)


def _edition_source(work, artifacts, storage):
    manifest = work['manifest']
    capture = manifest.get('capture')
    article = manifest['evidence']['receipts'][0] if 'evidence' in manifest else capture.get('article')
    text = _article(work, artifacts, storage)
    if article:
        key = article['sha256']
        kind, size = manifest['artifacts'][key]
        raw = daily_edition._restore_artifacts(storage, artifacts, {'artifacts': {key: [kind, size]}})[key]
        hrefs = daily_dou_article.article_hrefs(raw)
        return {'url': article['url'], 'sha256': key, 'text': text, 'hrefs': hrefs}
    return {'url': work['candidate']['source_url'], 'sha256': manifest['document_digest'], 'text': text, 'hrefs': []}


def prepare(connection, work, snapshot):
    """Prepare one exact opening identity and its accepted source descriptor."""
    act = opening_act(snapshot)
    if work is not None:
        return _edition_identity(connection, work, snapshot, act), act
    if act is None:
        raise SourceFailure('official_opening_pending')
    gazette = act['facts'].get('official_gazette_url', act['source']['url'])
    return opening(snapshot['beneficiary']['name'], act['identity']['identifier'], act['published_on'], gazette), act


def _act_pdf(raw):
    if not raw.startswith(b'%PDF-'):
        raise SourceFailure('approved_act_referral_representation_unsupported')
    document = PdfReader(BytesIO(raw))
    if document.is_encrypted or not 1 <= len(document.pages) <= 200:
        raise SourceFailure('approved_act_pdf_page_scope_unverified')
    # Authority clauses normally appear near the declaration. The rest belongs to acquisition.
    sampled = document.pages[:8]
    return '\n'.join(page.extract_text() for page in sampled), [1, len(sampled), len(document.pages)]


def act_source(act, storage, fetch):
    """Read an approved act's retained original, verified by its accepted digest, for referral evidence."""
    source = act['source']
    # Live pages drift with their templates, and some are script shells over the accepted API record.
    raw = storage.read(source['document_digest'])
    if raw is None:
        raise SourceFailure('approved_act_original_unavailable')
    # Links read from the original are requested with it as their parent.
    fetch.grant(source['url'])
    fetch.seen.add(source['url'])
    found = {'url': source['url'], 'sha256': source['document_digest']}
    if raw.startswith(b'%PDF-'):
        text, scanned = _act_pdf(raw)
        return {**found, 'text': text, 'hrefs': [], 'scanned_pages': scanned}
    if source['url'].startswith('https://www.in.gov.br/web/dou/-/'):
        article = daily_dou_article._Article(raw)
        _, text, _ = article.read()
        return {**found, 'text': text, 'hrefs': article.hrefs}
    text, hrefs = act_pages.read(source['url'], raw)
    return {**found, 'text': text, 'hrefs': hrefs}


def source_for(work, act, artifacts, storage, fetch):
    """Recover the approved referral text and only its original HTML hrefs."""
    if work is not None:
        return _edition_source(work, artifacts, storage)
    return act_source(act, storage, fetch)
