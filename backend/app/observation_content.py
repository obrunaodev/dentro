"""Encode official observations losslessly without granting evidence or source authority."""
from dataclasses import dataclass, field, replace
import hashlib
import json
import re


_POLICY = {
    'format_version': 2, 'codec_version': 1,
    'eligible_paths': ['/documents/*/pages/*/text', '/documents/*/text', '/act_text'],
    'minimum_literal_bytes': 4096, 'maximum_record_bytes': 33554432,
    'maximum_template_bytes': 33554432, 'maximum_literal_bytes': 33554432,
    'maximum_depth': 64, 'maximum_values': 1000000, 'maximum_slots': 8192,
    'maximum_pointer_bytes': 2048, 'root_kind': 'object',
    'unicode': 'utf8-strict-no-unpaired-surrogates', 'duplicate_keys': 'reject',
    'non_finite_numbers': 'reject', 'unknown_paths': 'preserve',
    'maximum_manifest_bytes': 18874368, 'maximum_slot_batch': 128, 'maximum_blob_batch': 128,
}
_BLOB_DOMAIN = b'dentro:observation-json-string:v1\0'
_POLICY_DOMAIN = b'dentro:observation-policy:v1\0'
_SNAPSHOT_DOMAIN = b'dentro:observation-snapshot:v1\0'
_STRING_DELIMITER = re.compile(rb'["\\]')
_SCALAR_END = re.compile(rb'[ \t\r\n,\]}]')
_HASH = re.compile(r'[a-f0-9]{64}')


class StorageCodecError(ValueError):
    """Expose a stable safe error code without including document text."""
    def __init__(self, code, reason):
        self.code = code
        super().__init__(reason)


@dataclass(frozen=True)
class UnresolvedObservation:
    """Retain unsupported historical input without changing or truncating it."""
    original: bytes | str = field(repr=False)
    code: str
    reason: str


@dataclass(frozen=True)
class TextSlot:
    """Identify one exact null value in the final UTF-8 template."""
    ordinal: int
    byte_offset: int
    json_pointer: str
    blob_sha256: str


@dataclass(frozen=True)
class TextBlob:
    """Hold an original JSON string literal, including its quotes and escapes."""
    blob_sha256: str
    literal: bytes = field(repr=False)
    literal_bytes: int
    kind: str = 'json-string-v1'


@dataclass(frozen=True)
class ObservationContent:
    """Describe inline bytes or a complete immutable referenced representation."""
    storage_version: int
    codec_version: int
    policy_id: str
    original_sha256: str
    original_bytes: int
    template: bytes = field(repr=False)
    template_sha256: str
    slots: tuple[TextSlot, ...]
    blobs: tuple[TextBlob, ...]
    snapshot_id: str | None


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':'), allow_nan=False).encode()


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


_POLICY_ID = _sha(_POLICY_DOMAIN + _canonical(_POLICY))


def storage_policy():
    """Return the supported immutable policy identity and an independent descriptor."""
    return _POLICY_ID, {**_POLICY, 'eligible_paths': list(_POLICY['eligible_paths'])}


def _fail(code, reason):
    raise StorageCodecError(code, reason)


def _budget(condition, reason):
    if not condition:
        _fail('storage_budget_exceeded', reason)


def _unsupported(reason):
    _fail('storage_unsupported_input', reason)


def _eligible(path):
    return (path == ('act_text',)
            or len(path) == 3 and path[0] == 'documents' and type(path[1]) is int and path[2] == 'text'
            or len(path) == 5 and path[0] == 'documents' and type(path[1]) is int
            and path[2] == 'pages' and type(path[3]) is int and path[4] == 'text')


def _pointer(path):
    return '/' + '/'.join(str(part).replace('~', '~0').replace('/', '~1') for part in path)


def _constant(_value):
    _unsupported('Non-finite JSON number')


def _number(_token):
    # Only JSON grammar matters: coercion can overflow or round a preserved numeric lexeme.
    return None


_DECODER = json.JSONDecoder(parse_float=_number, parse_int=_number, parse_constant=_constant)


def _literal(raw):
    try:
        text = raw.decode('utf-8')
        value, end = _DECODER.raw_decode(text)
        if end != len(text):
            _unsupported('Incomplete JSON token')
        if isinstance(value, str):
            value.encode('utf-8')
    except (UnicodeError, ValueError) as exc:
        if isinstance(exc, StorageCodecError):
            raise
        _unsupported('Invalid JSON token or Unicode')
    return value


class _Walk:
    # Container states own structure; regexes locate only lexical delimiters.
    def __init__(self, raw, targets=()):
        self.raw = raw
        self.pos = 0
        self.values = 0
        self.spans = []
        self.targets = {slot.byte_offset: slot for slot in targets}
        self.matched = 0

    def run(self):
        self._space()
        if self.pos == len(self.raw) or self.raw[self.pos] != 123:
            _unsupported('Observation root must be an object')
        self._value((), 0)
        self._space()
        if self.pos != len(self.raw) or self.matched != len(self.targets):
            _unsupported('Trailing input or unmatched string slot')
        return self.spans

    def _space(self):
        while self.pos < len(self.raw) and self.raw[self.pos] in b' \t\r\n':
            self.pos += 1

    def _take(self, char):
        self._space()
        if self.pos >= len(self.raw) or self.raw[self.pos] != char:
            _unsupported('Invalid JSON container structure')
        self.pos += 1

    def _string(self):
        start = self.pos
        self.pos += 1
        while True:
            match = _STRING_DELIMITER.search(self.raw, self.pos)
            if match is None:
                _unsupported('Unterminated JSON string')
            self.pos = match.end()
            if match.group() == b'"':
                return _literal(self.raw[start:self.pos])
            self.pos += 1  # An escaped quote is data; the decoder validates the escape.

    def _value(self, path, depth):
        self._space()
        self.values += 1
        _budget(self.values <= _POLICY['maximum_values'], 'JSON value limit exceeded')
        if self.pos >= len(self.raw):
            _unsupported('Missing JSON value')
        start = self.pos
        target = self.targets.get(start)
        if target is not None:
            if not _eligible(path) or target.json_pointer != _pointer(path) or self.raw[start:start+4] != b'null':
                _unsupported('Slot does not identify an eligible null value')
            self.matched += 1
        char = self.raw[start]
        if char in (123, 91):
            _budget(depth < _POLICY['maximum_depth'], 'JSON depth limit exceeded')
            (self._object if char == 123 else self._array)(path, depth + 1)
        elif char == 34:
            self._string()
            if _eligible(path) and self.pos - start >= _POLICY['minimum_literal_bytes']:
                _budget(len(self.spans) < _POLICY['maximum_slots'], 'String slot limit exceeded')
                pointer = _pointer(path)
                _budget(len(pointer.encode()) <= _POLICY['maximum_pointer_bytes'], 'JSON pointer limit exceeded')
                self.spans.append((start, self.pos, pointer))
        else:
            self._scalar()

    def _object(self, path, depth):
        self._take(123)
        self._space()
        keys = set()
        if self.pos < len(self.raw) and self.raw[self.pos] == 125:
            self.pos += 1
            return
        while True:
            self._space()
            if self.pos >= len(self.raw) or self.raw[self.pos] != 34:
                _unsupported('Object key must be a string')
            key = self._string()
            if key in keys:
                _unsupported('Duplicate JSON object key')
            keys.add(key)
            self._take(58)
            self._value((*path, key), depth)
            self._space()
            if self.pos < len(self.raw) and self.raw[self.pos] == 125:
                self.pos += 1
                return
            self._take(44)

    def _array(self, path, depth):
        self._take(91)
        self._space()
        index = 0
        if self.pos < len(self.raw) and self.raw[self.pos] == 93:
            self.pos += 1
            return
        while True:
            self._value((*path, index), depth)
            index += 1
            self._space()
            if self.pos < len(self.raw) and self.raw[self.pos] == 93:
                self.pos += 1
                return
            self._take(44)

    def _scalar(self):
        match = _SCALAR_END.search(self.raw, self.pos)
        end = match.start() if match is not None else len(self.raw)
        value = _literal(self.raw[self.pos:end])
        if isinstance(value, (str, list, dict)):
            _unsupported('Invalid scalar token')
        self.pos = end


def _raw_input(raw):
    if not isinstance(raw, (bytes, str)):
        _unsupported('Observation input must be bytes or text')
    _budget(len(raw) <= _POLICY['maximum_record_bytes'], 'Observation byte limit exceeded')
    try:
        data = raw.encode('utf-8') if isinstance(raw, str) else raw
        _budget(len(data) <= _POLICY['maximum_record_bytes'], 'Observation byte limit exceeded')
        data.decode('utf-8')
    except UnicodeError:
        _unsupported('Invalid UTF-8 observation')
    return data


def _slot_dict(slot):
    return {'ordinal': slot.ordinal, 'byte_offset': slot.byte_offset,
            'json_pointer': slot.json_pointer, 'blob_sha256': slot.blob_sha256}


def _descriptor(content, slots):
    return {'format_version': content.storage_version, 'codec_version': content.codec_version,
            'policy_id': content.policy_id, 'original_sha256': content.original_sha256,
            'original_bytes': content.original_bytes, 'template_sha256': content.template_sha256,
            'template_bytes': len(content.template), 'slots': [_slot_dict(slot) for slot in slots]}


def _pack(raw):
    spans = _Walk(raw).run()
    pieces, slots, blobs = [], [], {}
    cursor = offset = 0
    for start, end, pointer in spans:
        prefix, literal = raw[cursor:start], raw[start:end]
        key = _sha(_BLOB_DOMAIN + literal)
        if key in blobs and blobs[key].literal != literal:
            _fail('storage_integrity_error', 'String blob identity has different bytes')
        slots.append(TextSlot(len(slots), offset + len(prefix), pointer, key))
        blobs[key] = TextBlob(key, literal, len(literal))
        pieces.extend((prefix, b'null'))
        offset += len(prefix) + 4
        cursor = end
    pieces.append(raw[cursor:])
    template = b''.join(pieces)
    content = ObservationContent(2 if slots else 1, 1, _POLICY_ID, _sha(raw), len(raw),
                                 template, _sha(template), tuple(slots), tuple(blobs.values()), None)
    _budget(len(_canonical([_slot_dict(slot) for slot in slots])) <= _POLICY['maximum_manifest_bytes'],
            'String manifest limit exceeded')
    if not slots:
        return content
    return replace(content, snapshot_id=_sha(_SNAPSHOT_DOMAIN + _canonical(_descriptor(content, slots))))


def prepare_observation(raw):
    """Prepare exact bytes or preserve unsupported historical input as an unresolved result."""
    if not isinstance(raw, (bytes, str)):
        raise ValueError('Observation input must be bytes or text')
    try:
        data = _raw_input(raw)
        content = _pack(data)
    except StorageCodecError as exc:
        return UnresolvedObservation(raw, exc.code, str(exc))
    if reconstruct_observation(content) != data:
        _fail('storage_integrity_error', 'Preparation did not reconstruct its input')
    return content


def _digest(value):
    if not isinstance(value, str) or _HASH.fullmatch(value) is None:
        _fail('storage_integrity_error', 'Invalid SHA-256 identity')


def _integer(value, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        _fail('storage_integrity_error', 'Invalid storage integer or bound')


def _header(content):
    if not isinstance(content, ObservationContent):
        raise ValueError('An observation content descriptor is required')
    if type(content.storage_version) is not int or content.storage_version not in (1, 2):
        _fail('storage_unsupported_format', 'Unsupported observation format')
    if type(content.codec_version) is not int or content.codec_version != 1 or content.policy_id != _POLICY_ID:
        _fail('storage_unsupported_format', 'Unsupported observation codec or policy')
    _integer(content.original_bytes, 1, _POLICY['maximum_record_bytes'])
    if not isinstance(content.template, bytes):
        _fail('storage_integrity_error', 'Template must contain UTF-8 bytes')
    _integer(len(content.template), 1, _POLICY['maximum_template_bytes'])
    for digest in (content.original_sha256, content.template_sha256):
        _digest(digest)
    if _sha(content.template) != content.template_sha256:
        _fail('storage_integrity_error', 'Template checksum mismatch')
    if not isinstance(content.slots, tuple) or not isinstance(content.blobs, tuple):
        _fail('storage_integrity_error', 'Immutable slot and blob sequences required')
    _budget(len(content.slots) <= _POLICY['maximum_slots'], 'String slot limit exceeded')
    _integer(len(content.blobs), 0, len(content.slots))


def _slots(content):
    for slot in content.slots:
        if not isinstance(slot, TextSlot):
            _fail('storage_integrity_error', 'Invalid string slot')
        _integer(slot.ordinal, 0, _POLICY['maximum_slots'] - 1)
        _integer(slot.byte_offset, 0, len(content.template) - 4)
        _digest(slot.blob_sha256)
        if not isinstance(slot.json_pointer, str):
            _fail('storage_integrity_error', 'Invalid JSON pointer')
        try:
            _budget(len(slot.json_pointer.encode('utf-8')) <= _POLICY['maximum_pointer_bytes'], 'JSON pointer limit exceeded')
        except UnicodeError:
            _fail('storage_integrity_error', 'Invalid JSON pointer Unicode')
    ordered = tuple(sorted(content.slots, key=lambda slot: slot.ordinal))
    previous = -4
    for ordinal, slot in enumerate(ordered):
        if slot.ordinal != ordinal or slot.byte_offset < previous + 4:
            _fail('storage_integrity_error', 'Nonconsecutive, overlapping or reordered string slots')
        if content.template[slot.byte_offset:slot.byte_offset+4] != b'null':
            _fail('storage_integrity_error', 'String slot does not point to null')
        previous = slot.byte_offset
    _budget(len(_canonical([_slot_dict(slot) for slot in ordered])) <= _POLICY['maximum_manifest_bytes'],
            'String manifest limit exceeded')
    return ordered


def verify_text_blob(blob):
    """Verify one string literal without treating its availability as source approval."""
    if not isinstance(blob, TextBlob) or not isinstance(blob.literal, bytes) or blob.kind != 'json-string-v1':
        _fail('storage_integrity_error', 'Invalid string blob kind or bytes')
    if not blob.literal.startswith(b'"') or not blob.literal.endswith(b'"'):
        _fail('storage_integrity_error', 'Blob is not a JSON string literal')
    _digest(blob.blob_sha256)
    _integer(blob.literal_bytes, _POLICY['minimum_literal_bytes'], _POLICY['maximum_literal_bytes'])
    if blob.literal_bytes != len(blob.literal) or _sha(_BLOB_DOMAIN + blob.literal) != blob.blob_sha256:
        _fail('storage_integrity_error', 'String blob checksum or length mismatch')
    value = _literal(blob.literal)
    if not isinstance(value,str):
        _fail('storage_integrity_error', 'Blob is not a JSON string literal')
    return value


def _blobs(content, slots):
    result, total = {}, 0
    for blob in content.blobs:
        verify_text_blob(blob)
        total += len(blob.literal)
        _budget(total <= _POLICY['maximum_record_bytes'], 'Blob body budget exceeded')
        if blob.blob_sha256 in result:
            _fail('storage_integrity_error', 'Duplicate blob row')
        result[blob.blob_sha256] = blob.literal
    needed = {slot.blob_sha256 for slot in slots}
    if needed - result.keys():
        _fail('storage_unavailable', 'Required string blob is missing')
    if result.keys() - needed:
        _fail('storage_integrity_error', 'Unexpected string blob')
    return result


def verify_snapshot_manifest(content):
    """Verify template and slot identity only; this does not verify omitted blob bodies or original bytes."""
    _header(content)
    if content.storage_version != 2:
        _fail('storage_unsupported_format','A referenced manifest is required')
    slots = _slots(content)
    _digest(content.snapshot_id)
    if not slots or _sha(_SNAPSHOT_DOMAIN + _canonical(_descriptor(content,slots))) != content.snapshot_id:
        _fail('storage_integrity_error','Snapshot identity or manifest mismatch')
    if _Walk(content.template,slots).run():
        _fail('storage_integrity_error','Eligible template string was not externalized')
    return slots


def _restore_referenced(content, slots):
    _digest(content.snapshot_id)
    if not slots or _sha(_SNAPSHOT_DOMAIN + _canonical(_descriptor(content, slots))) != content.snapshot_id:
        _fail('storage_integrity_error', 'Snapshot identity or manifest mismatch')
    blobs = _blobs(content, slots)
    if _Walk(content.template, slots).run():
        _fail('storage_integrity_error', 'Eligible template string was not externalized')
    pieces, cursor, size = [], 0, len(content.template)
    for slot in slots:
        literal = blobs[slot.blob_sha256]
        size += len(literal) - 4
        _budget(size <= content.original_bytes, 'Reconstructed body exceeds declared bound')
        pieces.extend((content.template[cursor:slot.byte_offset], literal))
        cursor = slot.byte_offset + 4
    pieces.append(content.template[cursor:])
    return b''.join(pieces)


def _verify_original(raw, content, slots):
    if len(raw) != content.original_bytes or _sha(raw) != content.original_sha256:
        _fail('storage_integrity_error', 'Original payload checksum or length mismatch')
    spans = _Walk(raw).run()
    if content.storage_version == 1:
        return
    if len(spans) != len(slots):
        _fail('storage_integrity_error', 'Incomplete eligible string manifest')
    removed = 0
    for (start, end, pointer), slot in zip(spans, slots):
        if (slot.byte_offset != start - removed or slot.json_pointer != pointer
                or slot.blob_sha256 != _sha(_BLOB_DOMAIN + raw[start:end])):
            _fail('storage_integrity_error', 'String manifest does not reproduce its policy')
        removed += end - start - 4


def reconstruct_observation(content):
    """Verify an isolated representation and return its exact original UTF-8 JSON bytes."""
    _header(content)
    slots = _slots(content)
    try:
        if content.storage_version == 1:
            if slots or content.blobs or content.snapshot_id is not None:
                _fail('storage_integrity_error', 'Inline observation has a referenced binding')
            raw = content.template
        else:
            raw = _restore_referenced(content, slots)
        _verify_original(raw, content, slots)
    except StorageCodecError as exc:
        if exc.code == 'storage_unsupported_input':
            _fail('storage_integrity_error', 'Stored observation has invalid JSON or slot structure')
        raise
    return raw
