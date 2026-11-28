"""Authenticate the single local transfer lane using request-bound HMAC assertions."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import time

from rebuild.catalog.official_catalog_wire import VERSIONS as OFFICIAL_VERSIONS, validate_envelope as validate_official_envelope
from rebuild.catalog.wire import ACK, VERSION, authorize
from rebuild.delivery.contract import ContractError, check, digest, load_wire

PATH = '/transfer/v1/catalog'
OFFICIAL_PATH = '/transfer/v2/catalog'


def credential():
    """Reload the private credential at use so replacement revokes prior assertions."""
    value = json.loads(Path(os.environ['TRANSFER_TOKEN_FILE']).read_text())
    if (type(value) is not dict or set(value) != {'epoch', 'key'}
            or type(value['epoch']) is not int or not 1 <= value['epoch'] <= 2**53-1
            or type(value['key']) is not str or not re.fullmatch(r'[a-f0-9]{64}', value['key'])):
        raise ValueError('Invalid transfer credential')
    return value['epoch'], bytes.fromhex(value['key'])


def assertion(raw, operation, issued, expires, epoch, *, path=PATH, original=None):
    """Bind identity, operation, exact route, epoch, times and raw response/request bytes."""
    if operation not in ('deliver', 'ack'):
        raise ValueError('Unknown transfer operation')
    route = f'{epoch}\n{operation}\nPOST\n{path}\niaia-events\ncatalog_revision\n'
    body = f'{issued}\n{expires}\n{hashlib.sha256(raw).hexdigest()}'
    if path == PATH:
        if type(original) is dict and 'schema_version' in original and original['schema_version'] != VERSION:
            raise ContractError('Transfer path or version denied')
        return (route + body).encode('ascii')
    if path != OFFICIAL_PATH or type(original) is not dict:
        raise ContractError('Transfer path or version denied')
    version = original.get('schema_version')
    if type(version) is not str or version not in OFFICIAL_VERSIONS:
        raise ContractError('Transfer path or version denied')
    return f'{route}{version}\n{body}\n{digest(original)}'.encode('ascii')


def headers(raw, operation, *, path=PATH, original=None):
    """Sign a fresh 60-second assertion without changing durable envelope bytes."""
    now = int(time.time())
    epoch, key = credential()
    binding = assertion(raw, operation, now, now + 60, epoch, path=path, original=original)
    signed = hmac.new(key, binding, hashlib.sha256).hexdigest()
    return {'X-Transfer-Issued': str(now), 'X-Transfer-Expires': str(now + 60),
            'X-Transfer-Epoch': str(epoch), 'X-Transfer-Signature': signed}


def verify(raw, supplied, operation, message, *, path=PATH):
    """Verify signature and derive trusted claims independently of client JSON."""
    issued, expires = supplied.get('x-transfer-issued', ''), supplied.get('x-transfer-expires', '')
    signature = supplied.get('x-transfer-signature', '')
    epoch, key = credential()
    if (not re.fullmatch(r'[0-9]{1,16}', issued) or not re.fullmatch(r'[0-9]{1,16}', expires)
            or supplied.get('x-transfer-epoch') != str(epoch) or not re.fullmatch(r'[a-f0-9]{64}', signature)):
        raise ContractError('Transfer authentication denied')
    binding = assertion(raw, operation, int(issued), int(expires), epoch, path=path, original=message)
    expected = hmac.new(key, binding, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise ContractError('Transfer authentication denied')
    context = {'service': 'iaia-transfer' if operation == 'deliver' else 'vps-transfer',
               'audience': 'vps-transfer' if operation == 'deliver' else 'iaia-transfer',
               'method': operation, 'stream': 'iaia-events', 'kinds': ['catalog_revision'],
               'issued_at': int(issued), 'expires_at': int(expires),
               'credential_epoch': epoch, 'current_epoch': epoch}
    target = message if operation == 'deliver' else {**message, 'subject': 'vps-transfer', 'audience': 'iaia-transfer'}
    authorize(target, context, int(time.time()), operation)
    return context


def verify_official_ack(raw, supplied, original):
    """Authenticate and validate a v2 receipt against the original sender envelope."""
    receipt = load_wire(raw)
    validate_official_envelope(original)
    verify(raw, supplied, 'ack', original, path=OFFICIAL_PATH)
    check(receipt, {**ACK, 'schema_version': ('enum', original['schema_version'])})
    required = {'message_id': original['message_id'], 'receiver': original['audience'],
                'stream': original['stream'], 'sequence': original['sequence'],
                'envelope_digest': digest(original)}
    if any(receipt[key] != value for key, value in required.items()):
        raise ContractError('Official ACK differs from original envelope')
    return receipt
