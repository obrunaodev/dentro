"""Store and serve isolated private objects on iaia under live VPS authorization."""
from contextlib import contextmanager
from functools import partial
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryFile
import time

from rebuild.catalog.wire import OBJECT
from rebuild.delivery.contract import UUID, check

from rebuild.accounts import private_authority as authority, private_transport, upload_capability as protocol
from rebuild.accounts.private_delivery import reference
from rebuild.accounts.private_uploads import _find
from rebuild.accounts.quarantine_pdf import validate_spooled_pdf
from rebuild.accounts.store import Denied
from rebuild.accounts.upload_quarantine import QuarantineAbsent, QuarantineError, put_and_verify, s3_request
from rebuild.accounts.upload_staging import DurableStageStore, MAX_ATTEMPT_SECONDS, Stage

UPLOAD_PATH = private_transport.PDF_UPLOAD_PATH
DOWNLOAD_PATH = '/transfer/v1/private-pdf/download'
PURGE_PATH = '/transfer/v1/private-pdf/purge'
GATE_PATH = '/transfer/v1/private-pdf/authorize'
UPLOAD_REQUEST = {'capability': protocol.SIGNED_CAPABILITY, 'sha256': OBJECT['content_digest'],
                  'byte_count': OBJECT['byte_count']}
UPLOAD_RESULT = {'status': ('enum', 'quarantined', 'invalid_pdf')}
OBJECT_REQUEST = {**OBJECT, 'owner_id': UUID, 'command_id': UUID}
GATE_REQUEST = {'method': ('enum', 'download', 'purge'), 'object': OBJECT_REQUEST}
GATE_RESULT = {'status': ('enum', 'authorized')}
PURGE_RESULT = {'status': ('enum', 'purged')}


def reference_tuple(ref):
    """Return the stage key parts in the order used by its primary key."""
    return str(ref.owner_id), ref.object_id, ref.generation, ref.authorization_revision


def object_request(upload):
    """Build the exact wire scope of a browser download or purge request."""
    owner, object_id, generation, revision = reference_tuple(upload.ref)
    return {'owner_id': owner, 'object_id': object_id, 'generation': generation,
            'authorization_revision': revision, 'command_id': str(upload.command_id),
            'byte_count': upload.byte_count, 'content_digest': upload.sha256}


def vps_gate(connect, transport, raw):
    """Authorize the exact live download or non-live purge scope under the VPS owner lock."""
    verify = partial(private_transport.verify, GATE_PATH, raw, GATE_REQUEST, transport.key('iaia-gateway'))
    request = verify()
    data, method = request['object'], request['method']
    ref = reference(data)
    with connect() as connection, connection.transaction():
        owner = connection.execute('''SELECT authorization_revision,disabled_at FROM dentro_app_account
            WHERE owner_id=%s FOR UPDATE''', (ref.owner_id,)).fetchone()
        candidate = _find(connection, ref.owner_id, ref.object_id)
        if owner is None or candidate is None or object_request(candidate) != data:
            raise Denied
        if method == 'download':
            authority.authorize_use(connection, ref, 'download')
        elif not (candidate.withdrawn or owner != (ref.authorization_revision, None)):
            raise Denied
        verify()
    return private_transport.sign(GATE_PATH, {'status': 'authorized'}, GATE_RESULT,
                                  transport.key('vps-reply'), request=raw)


def _storage_settings():
    value = json.loads(Path(os.environ['PRIVATE_UPLOAD_STORAGE_FILE']).read_text())
    if type(value) is not dict or set(value) != {'address', 'port', 'bucket', 'credential'}:
        raise ValueError('Invalid private storage configuration')
    address = IPv4Address(value['address'])
    if (not address.is_private or address.is_unspecified or type(value['port']) is not int
            or not 1 <= value['port'] <= 65535 or type(value['bucket']) is not str
            or not re.fullmatch(r'private-[a-z0-9-]{2,45}[a-z0-9]', value['bucket'])):
        raise ValueError('Private storage endpoint and bucket required')
    credential = value['credential']
    if (type(credential) is not dict or set(credential) != {'accessKey', 'secretKey'}
            or any(type(key) is not str or not re.fullmatch(r'[0-9a-f]{24,64}', key) for key in credential.values())):
        raise ValueError('Invalid private storage credential')
    return (str(address), value['port']), (value['bucket'], credential)


def require_command_lane(connection):
    """Hold new private use during a known ordered command gap."""
    blocked = connection.execute('''SELECT 1 FROM public.dentro_iaia_command_lane
        WHERE stream='vps-commands' AND blocked_through>cursor''').fetchone()
    if blocked is not None:
        raise protocol.AuthorityUnavailable


class Gateway:
    """Coordinate private byte writes, processing reads and deletion for one iaia authority."""

    def __init__(self, connect, transport):
        self.connect, self.transport = connect, transport
        self.stages = DurableStageStore(connect)
        self.address, self.scope = _storage_settings()

    @contextmanager
    def lock_owner(self, ref):
        """Exclude a concurrent private read, write or purge for this owner across workers."""
        with self.connect() as connection:
            connection.autocommit = True
            locked, = connection.execute('SELECT pg_try_advisory_lock(hashtextextended(%s,512))',
                                         (str(ref.owner_id),)).fetchone()
            if not locked:
                raise protocol.AuthorityUnavailable
            yield connection

    def _authorize_upload(self, capability, deadline):
        path = protocol.VPS[0]
        request = protocol.make_request(protocol.VPS, capability, self.transport.key('upload-preflight'))
        raw = self.transport.peer.post(path, request)
        receipt = protocol.verify_receipt(protocol.VPS, request, raw, self.transport.key('upload-preflight'))
        return min(deadline, time.monotonic() + (receipt['expires_at'] - time.time()))

    def _authorize_object(self, method, data):
        request = private_transport.sign(GATE_PATH, {'method': method, 'object': data}, GATE_REQUEST,
                                         self.transport.key('iaia-gateway'))
        raw = self.transport.peer.post(GATE_PATH, request)
        private_transport.verify(GATE_PATH, raw, GATE_RESULT, self.transport.key('vps-reply'), request=request)

    def request(self, ref):
        """Bind storage operations to this owner's independent private key space."""
        return partial(s3_request, self.address, prefix=f'owners/{ref.owner_id}/')

    def _store(self, ref, capability, data, file, deadline):
        scope, request = reference_tuple(ref), self.request(ref)
        checked = self._authorize_upload(capability, deadline)
        stage, initial = self.stages.claim(scope, self.scope[0], data['byte_count'], data['sha256'], checked)
        try:
            put_and_verify(request, self.scope, stage, initial, file, checked)
            lease = False
        except QuarantineAbsent:
            if initial or not stage.can_retry:
                raise
            stage = self.stages.claim_retry(scope, self.scope[0], stage, checked)
            if stage is None:
                raise
            renewed = self._authorize_upload(capability, deadline)
            deadline = self.stages.current_retry_deadline(scope, self.scope[0], stage, renewed)
            put_and_verify(request, self.scope, stage, True, file, deadline)
            lease = True
        checked = self._authorize_upload(capability, deadline)
        self.stages.mark_quarantined(scope, self.scope[0], stage, checked, retry_holder=lease)

    def upload(self, raw, data, file):
        """Validate and commit a complete private PDF received by the authenticated byte route."""
        capability = data['capability']
        ref = reference(capability['claims'])
        deadline = time.monotonic() + MAX_ATTEMPT_SECONDS
        with self.lock_owner(ref) as connection:
            require_command_lane(connection)
            private_transport.verify(UPLOAD_PATH, raw, UPLOAD_REQUEST, self.transport.key('vps-gateway'))
            self._authorize_upload(capability, deadline)
            try:
                validate_spooled_pdf(file, deadline)
            except ValueError:
                status = 'invalid_pdf'
            else:
                self._store(ref, capability, data, file, deadline)
                status = 'quarantined'
        return private_transport.sign(UPLOAD_PATH, {'status': status}, UPLOAD_RESULT,
                                      self.transport.key('iaia-reply'), request=raw)

    def admit_upload(self, data):
        """Check the scoped upload capability before accepting any request body."""
        check(data, UPLOAD_REQUEST)
        capability = data['capability']
        if data['byte_count'] > capability['claims']['max_bytes']:
            raise Denied
        self._authorize_upload(capability, time.monotonic() + protocol.VPS_TIMEOUT)

    def stage(self, connection, data, *, verified=False):
        """Resolve a nonpurged exact private S3 pin for this authorized generation."""
        row = connection.execute('''SELECT storage_scope,storage_key,byte_count,content_digest,state
            FROM public.dentro_iaia_upload_stage WHERE (owner_id,object_id,generation,authorization_revision)
              =(%s,%s,%s,%s) AND purged_at IS NULL''', reference_tuple(reference(data))).fetchone()
        if row is None:
            return None
        if row[0] != self.scope[0] or row[2:4] != (data['byte_count'], data['content_digest']):
            raise QuarantineError('The private pin differs from the exact authorized object')
        if verified and row[4] != 'quarantined':
            raise QuarantineError('Private object has no verified quarantine')
        return Stage(row[1], row[2], row[3])

    def _download_into(self, connection, data, file):
        require_command_lane(connection)
        ready = connection.execute('''SELECT 1 FROM public.dentro_iaia_private_document_result r
            JOIN public.dentro_iaia_private_ingest_intent i USING(command_id)
            WHERE r.command_id=%s AND r.state='ready'
              AND (i.owner_id,i.object_id,i.generation,i.authorization_revision)=(%s,%s,%s,%s)''',
            (data['command_id'], *reference_tuple(reference(data)))).fetchone()
        stage = self.stage(connection, data, verified=True)
        if ready is None or stage is None:
            raise Denied
        self._authorize_object('download', data)
        self.request(reference(data))('GET', self.scope, stage, time.monotonic() + MAX_ATTEMPT_SECONDS, target=file)
        require_command_lane(connection)
        self._authorize_object('download', data)
        file.seek(0)

    def download(self, data):
        """Read complete verified bytes only between fresh bound download observations."""
        file = TemporaryFile()
        try:
            with self.lock_owner(reference(data)) as connection:
                self._download_into(connection, data, file)
            return file
        except BaseException:
            file.close()
            raise

    def discard(self, ref, stage):
        """Require storage to prove the exact private object absent after deletion."""
        deadline = time.monotonic() + MAX_ATTEMPT_SECONDS
        request = self.request(ref)
        if request('DELETE', self.scope, stage, deadline) not in (200, 204, 404):
            raise QuarantineError('Private object deletion was rejected')
        try:
            request('GET', self.scope, stage, deadline)
        except QuarantineAbsent:
            return
        raise QuarantineError('Private object remains present after deletion')

    def purge(self, data):
        """Delete one revoked private pin and its derived pages under the owner exclusion lock."""
        ref = reference(data)
        with self.lock_owner(ref) as connection:
            self._authorize_object('purge', data)
            stage = self.stage(connection, data)
            if stage is not None:
                self.discard(ref, stage)
            with connection.transaction():
                connection.execute('DELETE FROM public.dentro_iaia_private_document_page WHERE command_id=%s',
                                   (data['command_id'],))
                connection.execute('''UPDATE public.dentro_iaia_private_document_result SET state='purged'
                    WHERE command_id=%s''', (data['command_id'],))
                connection.execute('''UPDATE public.dentro_iaia_upload_stage SET purged_at=clock_timestamp()
                    WHERE (owner_id,object_id,generation,authorization_revision)=(%s,%s,%s,%s) AND purged_at IS NULL''',
                    reference_tuple(ref))
