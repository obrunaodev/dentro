"""Authenticate an immutable lifecycle message's independently checked correction witness."""

import base64
import binascii
import hashlib
import hmac
import re

from rebuild.catalog.auth import credential
from rebuild.catalog.lifecycle_wire import VERSION
from rebuild.delivery.contract import ContractError, DIGEST, canonical, check, digest, load_wire


HEADER = 'X-Transfer-Act-Correction'
_SIGNATURE = 'X-Transfer-Act-Correction-Signature'
_DATE = ('str', 10, 10, r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
_FIELDS = {'previous_payload_digest': DIGEST, 'act_key': DIGEST, 'before_document': DIGEST,
           'after_document': DIGEST, 'before_publication': _DATE, 'after_publication': _DATE}


def _signature(message, payload):
    epoch, key = credential()
    encoded = f'dentro-act-correction-v1\n{epoch}\n{digest(message)}\n{payload}'.encode('ascii')
    return hmac.new(key, encoded, hashlib.sha256).hexdigest()


def correction_headers(message, proof):
    """Sign only small exact witnesses and bind them to the existing envelope bytes."""
    if message['schema_version'] != VERSION or message['payload']['revision'] <= 1:
        raise ContractError('An existing lifecycle revision is required for a correction')
    check(proof, _FIELDS)
    payload = base64.urlsafe_b64encode(canonical(proof)).decode('ascii')
    return {HEADER: payload, _SIGNATURE: _signature(message, payload)}


def read_correction_headers(message, headers):
    """Reject missing, duplicate, malformed or tampered detached witness fields."""
    encoded, signatures = headers.getlist(HEADER), headers.getlist(_SIGNATURE)
    if not encoded and not signatures:
        return None
    if (message['schema_version'] != VERSION or message['payload']['revision'] <= 1
            or len(encoded) != 1 or len(signatures) != 1
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,2000}={0,2}', encoded[0])
            or not re.fullmatch(r'[0-9a-f]{64}', signatures[0])
            or not hmac.compare_digest(signatures[0], _signature(message, encoded[0]))):
        raise ContractError('Correction witness authentication denied')
    try:
        proof = load_wire(base64.b64decode(encoded[0], altchars=b'-_', validate=True))
    except binascii.Error as error:
        raise ContractError('Invalid correction witness encoding') from error
    check(proof, _FIELDS)
    return proof
