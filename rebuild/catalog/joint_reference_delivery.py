"""Project replayed joint openings without making a current availability claim."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.catalog import joint_reference_wire, wire
from rebuild.catalog.official_publisher import _lane
from rebuild.catalog.official_wire import _REFERENCE_VIEW


_OTHER_REFERENCES = '''SELECT 1 FROM public.dentro_iaia_joint_reference_outbox
    WHERE envelope#>>'{payload,source,source_url}'=%(gazette)s
       OR envelope#>>'{payload,source,original_url}'=%(original)s
       OR envelope#>>'{payload,source,document_digest}'=%(document)s
UNION ALL SELECT 1 FROM public.dentro_iaia_daily_edition_outbox
    WHERE envelope#>>'{payload,source,source_url}'=%(gazette)s
       OR envelope#>>'{payload,source,document_digest}'=%(document)s
UNION ALL SELECT 1 FROM public.dentro_iaia_official_outbox
    WHERE envelope#>>'{payload,source,source_url}'=%(gazette)s
       OR envelope#>>'{payload,source,source_url}'=%(original)s OR envelope#>>'{payload,source,document_digest}'=%(document)s
UNION ALL SELECT 1 FROM public.dentro_iaia_official_act_snapshot AS history
    CROSS JOIN LATERAL jsonb_array_elements(history.snapshot->'acts') AS act
    WHERE act#>>'{facts,official_gazette_url}'=%(gazette)s OR act#>>'{source,url}'=%(original)s
       OR act#>>'{source,url}'=%(gazette)s OR act#>>'{source,document_digest}'=%(document)s
LIMIT 1'''


def _reference_payload(proof):
    number, year = map(int, proof['identifier'].split('/'))
    source = {'kind': 'dom_belo_horizonte', 'publication_id': proof['gazette_url'].rsplit('/', 1)[-1],
              'source_url': proof['gazette_url'], 'publisher': {'name': proof['publisher'],
                                                                'acronym': proof['publisher_acronym']},
              'original_url': proof['pdf_url'], 'document_digest': proof['pdf_digest'],
              'published_on': proof['published_on'], 'gazette_body_digest': proof['gazette_body_digest'],
              'received_at': proof['source_checked_at']}
    opening = {'kind': 'opening', 'jurisdiction': proof['jurisdiction'], 'issuers': proof['issuers'],
               'number': number, 'edition_year': year, 'signed_on': proof['signed_on']}
    role = {'code': None, 'title': proof['role_in_opening'], 'area': None, 'specialty': None}
    contest, act_id, offering_id = (str(uuid4()) for _ in range(3))
    return joint_reference_wire.validate_payload({
        'variant': 'reference', 'contest_id': contest, 'revision': 1,
        'source_checked_at': proof['source_checked_at'], 'source': source, 'opening': opening,
        'offering': role, 'view': {**_REFERENCE_VIEW, 'it_status': proof['it_status']},
        'effective_scope': {'kind': 'offering', 'act_id': act_id, 'offering_id': offering_id}})


def publish_joint_reference(connection, proof):
    """Queue one reference per issuer group and edital number/year or replay its durable identity."""
    payload = _reference_payload(proof)
    source, opening, offering = (payload[key] for key in ('source', 'opening', 'offering'))
    key = wire.digest([opening['jurisdiction'], sorted(body['acronym'] for body in opening['issuers']),
                       opening['number'], opening['edition_year']])
    # A new capture time or cosmetic gazette HTML change does not produce another contest.
    material = {field: value for field, value in source.items() if field not in ('received_at', 'gazette_body_digest')}
    evidence = wire.digest([material, opening, offering, payload['view']['it_status']])
    with connection.transaction():
        # Inspect the other catalog families under the same lock used to allocate their sequences.
        sequence = _lane(connection) + 1
        prior = connection.execute('''SELECT sequence,contest_id,evidence_digest
            FROM public.dentro_iaia_joint_reference_outbox WHERE opening_key=%s''', (key,)).fetchone()
        if prior is not None:
            if prior[2] != evidence:
                return {'status': 'pending', 'reason': 'joint_opening_requires_reconciliation'}
            return {'status': 'replayed', 'sequence': prior[0], 'contest_id': str(prior[1])}
        locators = {'gazette': source['source_url'], 'original': source['original_url'], 'document': source['document_digest']}
        if connection.execute(_OTHER_REFERENCES, locators).fetchone() is not None:
            return {'status': 'pending', 'reason': 'joint_opening_requires_reconciliation'}
        contest = payload['contest_id']
        envelope = joint_reference_wire.validate_envelope({
            'schema_version': joint_reference_wire.VERSION, 'message_id': str(uuid4()), 'kind': 'catalog_revision',
            'subject': 'iaia-transfer', 'audience': 'vps-transfer', 'stream': 'iaia-events',
            'sequence': sequence, 'payload_digest': wire.digest(payload), 'payload': payload})
        connection.execute('''INSERT INTO public.dentro_iaia_joint_reference_outbox
            (sequence,message_id,contest_id,opening_key,evidence_digest,envelope,envelope_digest)
            VALUES (%s,%s,%s,%s,%s,%s,%s)''',
            (sequence, envelope['message_id'], contest, key, evidence, Jsonb(envelope), wire.digest(envelope)))
        connection.execute("UPDATE public.dentro_iaia_transfer_lane SET allocated=%s WHERE stream='iaia-events'", (sequence,))
        return {'status': 'queued', 'sequence': sequence, 'contest_id': contest}
