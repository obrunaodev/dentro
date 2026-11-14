"""Exercise the frozen storage policy without a database, collectors or model calls."""
from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path
import random
import unittest

from app.observation_content import (
    ObservationContent, StorageCodecError, TextBlob, TextSlot, UnresolvedObservation,
    prepare_observation, reconstruct_observation, storage_policy,
)


FIXTURES = Path(__file__).resolve().parents[2] / 'docs/specs/observation-storage-v1-fixtures.json'


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':'), allow_nan=False).encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def fixture_bytes(fixture):
    parts = []
    for segment in fixture['segments']:
        recipe = segment['parts'] if segment['kind'] == 'raw' else segment['literal_parts']
        parts.extend(part if isinstance(part, str) else part['repeat'] * part['count'] for part in recipe)
    return ''.join(parts).encode()


def resign(content):
    descriptor = {'format_version': content.storage_version, 'codec_version': content.codec_version,
                  'policy_id': content.policy_id, 'original_sha256': content.original_sha256,
                  'original_bytes': content.original_bytes, 'template_sha256': content.template_sha256,
                  'template_bytes': len(content.template),
                  'slots': [asdict(slot) for slot in sorted(content.slots, key=lambda item: item.ordinal)]}
    return replace(content, snapshot_id=sha(b'dentro:observation-snapshot:v1\0' + canonical(descriptor)))


class ObservationContentTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = json.loads(FIXTURES.read_text())
        cls.originals = {f['name']: fixture_bytes(f) for f in cls.manifest['fixtures']}

    def prepared(self, raw):
        content = prepare_observation(raw)
        self.assertIsInstance(content, ObservationContent, repr(content))
        self.assertEqual(reconstruct_observation(content), raw.encode() if isinstance(raw, str) else raw)
        return content

    def fails(self, content, code='storage_integrity_error'):
        with self.assertRaises(StorageCodecError) as caught:
            reconstruct_observation(content)
        self.assertEqual(caught.exception.code, code)

    def test_golden_hashes_templates_slots_and_policy(self):
        policy_id, policy = storage_policy()
        self.assertEqual((policy_id, policy), (self.manifest['policy_id'], self.manifest['policy']))
        for fixture in self.manifest['fixtures']:
            with self.subTest(fixture=fixture['name']):
                raw = fixture_bytes(fixture)
                content = self.prepared(raw)
                expected = fixture['expected']
                self.assertEqual(content, prepare_observation(raw))
                self.assertEqual(content.storage_version, expected['storage_version'])
                self.assertEqual(content.original_sha256, expected['original_sha256'])
                self.assertEqual(content.original_bytes, expected['original_bytes'])
                self.assertEqual(content.template_sha256, expected['template_sha256'])
                self.assertEqual(len(content.template), expected['template_bytes'])
                self.assertEqual([asdict(slot) for slot in content.slots], expected['slots'])
                self.assertEqual(content.snapshot_id, expected['snapshot_id'])
                if content.storage_version == 2:
                    self.assertEqual(content.template.decode(), expected['template_text'])
                self.assertEqual([{'blob_sha256': b.blob_sha256, 'literal_bytes': b.literal_bytes,
                                   'literal_sha256_without_domain': sha(b.literal)} for b in content.blobs], expected['blobs'])

    def test_policy_descriptor_cannot_mutate_runtime_policy(self):
        policy_id, policy = storage_policy()
        policy['eligible_paths'].clear()
        policy['minimum_literal_bytes'] = 1
        self.assertEqual(storage_policy()[0], policy_id)
        self.assertEqual(storage_policy()[1], self.manifest['policy'])

    def test_unicode_escaping_and_nested_unknown_structure(self):
        values = ['', None, '😀é文', 'line\r\nline\tend', '\\u00e9', '"quoted"\\path', 'x' * 5000]
        raw = json.dumps({'documents': [{'pages': [{'text': value, 'page': i} for i, value in enumerate(values)],
                                         'text': 'document text ' * 400}],
                          'unknown': {'a/b~c': values, 'nested': [[None, True, False, {'text': values[-1]}]]}},
                         ensure_ascii=False, indent=2).replace('\n', '\r\n').encode()
        content = self.prepared(raw)
        self.assertEqual([s.json_pointer for s in content.slots],
                         ['/documents/0/pages/6/text', '/documents/0/text'])
        self.assertEqual(json.loads(content.template)['unknown'], json.loads(raw)['unknown'])

    def test_null_missing_nonstring_and_array_index_lookalikes_stay_inline(self):
        for document in ({}, {'text': None}, {'text': 123}, {'pages': [{'text': []}]},
                         {'pages': {'0': {'text': 'x' * 5000}}}):
            with self.subTest(document=document):
                content = self.prepared(json.dumps({'documents': [document]}).encode())
                self.assertEqual(content.storage_version, 1)
        self.prepared(self.originals['below-threshold-unknown-preserved'])

    def test_escaped_keys_select_by_decoded_schema_path(self):
        raw = b'{"docu\\u006dents":[{"pa\\u0067es":[{"te\\u0078t":"' + b'x' * 4094 + b'"}]}]}'
        content = self.prepared(raw)
        self.assertEqual(content.slots[0].json_pointer, '/documents/0/pages/0/text')
        self.assertIn(b'"te\\u0078t":null', content.template)

    def test_alternate_legal_escapes_have_distinct_byte_identities(self):
        prefix = b'{"act_text":"' + b'x' * 4094
        a, b = self.prepared(prefix + b'\\u00e9"}'), self.prepared(prefix + 'é"}'.encode())
        self.assertEqual(json.loads(reconstruct_observation(a)), json.loads(reconstruct_observation(b)))
        self.assertNotEqual(a.blobs[0].blob_sha256, b.blobs[0].blob_sha256)
        self.assertNotEqual(a.original_sha256, b.original_sha256)

    def test_key_order_and_whitespace_change_snapshot_but_not_shared_literal(self):
        text = b'"' + b'x' * 4094 + b'"'
        a = self.prepared(b'{"act_text":' + text + b',"id":1}')
        b = self.prepared(b'{ "id" : 1, "act_text" : ' + text + b' }\r\n')
        self.assertEqual(a.blobs, b.blobs)
        self.assertNotEqual(a.snapshot_id, b.snapshot_id)
        self.assertNotEqual(a.original_sha256, b.original_sha256)

    def test_numbers_are_validated_without_rounding_or_conversion_limits(self):
        for number in (b'-0', b'1.2300e+0002', b'1e999999999999999999999999', b'9'*10000):
            with self.subTest(number=number[:40]):
                self.prepared(b'{"number":' + number + b'}')

    def test_equal_literals_share_bytes_not_sources_or_validation(self):
        text = 'same official text ' * 400
        documents = [{'url': 'https://one.invalid/a.pdf', 'sha256': 'a' * 64,
                      'pages': [{'text': text, 'validation': {'accepted': True, 'decision_id': 'one'}}]},
                     {'url': 'https://two.invalid/b.pdf', 'sha256': 'b' * 64,
                      'pages': [{'text': text, 'validation': {'accepted': False, 'decision_id': 'two'}}]}]
        raw = json.dumps({'documents': documents, 'source_id': 'independent-origin'}).encode()
        content = self.prepared(raw)
        self.assertEqual(len(content.slots), 2)
        self.assertEqual(len(content.blobs), 1)
        projection = json.loads(content.template)
        for actual, expected in zip(projection['documents'], documents):
            self.assertEqual(actual['url'], expected['url'])
            self.assertEqual(actual['sha256'], expected['sha256'])
            self.assertEqual(actual['pages'][0]['validation'], expected['pages'][0]['validation'])

    def test_only_approved_values_move_and_markers_remain_data(self):
        long = 'x' * 5000
        data = {'act_text': long, '$ref': {'snapshot_id': long}, 'snapshot_id': long, 'storage_format': 2,
                'url': long, 'title': long, 'unknown': long, 'assessment': {'text': long},
                'documents': [{'url': long, 'sha256': long, 'archive_key': long, 'validation_policy': long,
                               'pages': [{'text': long, 'policy_id': long, 'decision_id': long}]}]}
        content = self.prepared(json.dumps(data).encode())
        self.assertEqual([s.json_pointer for s in content.slots], ['/act_text', '/documents/0/pages/0/text'])
        projection = json.loads(content.template)
        projection['act_text'] = long
        projection['documents'][0]['pages'][0]['text'] = long
        self.assertEqual(projection, data)

    def test_reordered_query_rows_are_allowed_but_changed_ordinals_are_not(self):
        content = self.prepared(self.originals['two-slots'])
        self.assertEqual(reconstruct_observation(replace(content, slots=tuple(reversed(content.slots)),
                                                        blobs=tuple(reversed(content.blobs)))), self.originals['two-slots'])
        a, b = content.slots
        self.fails(resign(replace(content, slots=(replace(a, ordinal=1), replace(b, ordinal=0)))))

    def test_repeated_ordinal_overlap_out_of_range_and_invalid_pointer(self):
        content = self.prepared(self.originals['two-slots'])
        a, b = content.slots
        mutations = [replace(b, ordinal=a.ordinal), replace(b, ordinal=3),
                     replace(b, byte_offset=a.byte_offset), replace(b, byte_offset=a.byte_offset+1),
                     replace(b, byte_offset=len(content.template)), replace(b, byte_offset=-1),
                     replace(b, json_pointer='/documents/0/pages/01/text'),
                     replace(b, json_pointer='/unknown'), replace(b, json_pointer=b'/act_text')]
        for mutation in mutations:
            with self.subTest(slot=mutation):
                # Invalid pointers need not be hash-serializable to be rejected.
                changed = replace(content, slots=(a, mutation))
                self.fails(changed)
        for pointer in ('/documents/0/pages/01/text', '/unknown', '/documents/0/url'):
            self.fails(resign(replace(content, slots=(a, replace(b, json_pointer=pointer)))))

    def test_missing_slots_and_wrong_null_targets_fail_even_with_resigned_root(self):
        content = self.prepared(self.originals['two-slots'])
        self.fails(resign(replace(content, slots=content.slots[:1], blobs=content.blobs[:1])))
        raw = b'{"unknown":null,"act_text":"' + b'x' * 4094 + b'"}'
        content = self.prepared(raw)
        slot = replace(content.slots[0], byte_offset=raw.index(b'null'), json_pointer='/unknown')
        self.fails(resign(replace(content, slots=(slot,))))

    def test_missing_blob_is_unavailable_without_template_fallback(self):
        content = self.prepared(self.originals['at-threshold'])
        self.fails(replace(content, blobs=()), 'storage_unavailable')

    def test_changed_blob_body_length_kind_or_digest_is_rejected(self):
        content = self.prepared(self.originals['at-threshold'])
        blob = content.blobs[0]
        for mutation in (replace(blob, literal=blob.literal[:-1]+b'!'), replace(blob, literal_bytes=4097),
                         replace(blob, literal_bytes=True), replace(blob, blob_sha256='f'*64),
                         replace(blob, blob_sha256='invalid'), replace(blob, kind='plain-text'),
                         replace(blob, literal='not bytes')):
            with self.subTest(mutation=mutation):
                self.fails(replace(content, blobs=(mutation,)))

    def test_self_consistent_non_string_blob_is_rejected(self):
        content = self.prepared(self.originals['at-threshold'])
        for literal in (b'[' + b'0,' * 2047 + b'0]', b'[' * 5000 + b'0' + b']' * 5000):
            key = sha(b'dentro:observation-json-string:v1\0'+literal)
            blob = TextBlob(key, literal, len(literal))
            changed = replace(content, blobs=(blob,), slots=(replace(content.slots[0], blob_sha256=key),))
            self.fails(resign(changed))

    def test_duplicate_or_unreferenced_blob_rows_are_rejected(self):
        raw = json.dumps({'act_text': 'x'*4094, 'documents': [{'text': 'x'*4094}]}).encode()
        content = self.prepared(raw)
        self.assertEqual(len(content.slots), 2)
        self.fails(replace(content, blobs=content.blobs*2))
        literal = b'"'+b'y'*4094+b'"'
        extra = TextBlob(sha(b'dentro:observation-json-string:v1\0'+literal), literal, len(literal))
        self.fails(replace(content, blobs=(*content.blobs, extra)))

    def test_changed_template_or_original_identity_is_rejected(self):
        content = self.prepared(self.originals['two-slots'])
        for changes in ({'template': content.template+b' '}, {'template_sha256': 'a'*64},
                        {'original_sha256': 'a'*64}, {'original_sha256': 'A'*64},
                        {'original_bytes': content.original_bytes+1}, {'original_bytes': True},
                        {'snapshot_id': None}, {'template': 'not bytes'}, {'slots': list(content.slots)}):
            with self.subTest(changes=list(changes)):
                self.fails(replace(content, **changes))

    def test_unknown_format_codec_policy_and_boolean_versions_fail(self):
        content = self.prepared(self.originals['at-threshold'])
        for changes in ({'storage_version': 3}, {'storage_version': True}, {'codec_version': 2},
                        {'codec_version': True}, {'policy_id': 'other-policy'}):
            with self.subTest(changes=changes):
                self.fails(replace(content, **changes), 'storage_unsupported_format')

    def test_inline_explicit_mode_is_valid_but_cannot_hide_reference_rows(self):
        content = self.prepared(self.originals['at-threshold'])
        raw = self.originals['at-threshold']
        inline = replace(content, storage_version=1, template=raw, template_sha256=sha(raw), slots=(), blobs=(), snapshot_id=None)
        self.assertEqual(reconstruct_observation(inline), raw)
        self.fails(replace(content, storage_version=1))

    def test_unsupported_input_preserves_original_object_and_has_safe_reason(self):
        inputs = [b'{"a":1,"a":2}', b'{"a":1,"\\u0061":2}', b'{"x":"\xff"}', b'{"x":"\\ud800"}',
                  b'{"x":"\\udfff"}', b'\xef\xbb\xbf{}', b'{"x":NaN}', b'{"x":Infinity}',
                  b'{"x":-Infinity}', b'[]', b'null', b'{} trailing', b'{"a":01}', b'{"a":1.}',
                  b'{"a":true,}', b'{"a":[1,]}', b'{"a":}', b'{', b'{"secret":"unfinished',
                  b'{"x":"\\q"}', b'{"x":"actual\x00NUL"}', '{"x":"\ud800"}', b'']
        for raw in inputs:
            with self.subTest(raw=repr(raw)):
                result = prepare_observation(raw)
                self.assertIsInstance(result, UnresolvedObservation)
                self.assertIs(result.original, raw)
                self.assertEqual(result.code, 'storage_unsupported_input')
                self.assertNotIn('secret', result.reason)
                self.assertNotIn('unfinished', repr(result))

    def test_descriptor_representations_do_not_dump_document_bodies(self):
        content = self.prepared(self.originals['at-threshold'])
        self.assertNotIn('x'*100, repr(content))
        self.assertNotIn('x'*100, repr(content.blobs[0]))

    def test_untyped_external_metadata_is_rejected_with_typed_errors(self):
        content = self.prepared(self.originals['at-threshold'])
        slot = content.slots[0]
        blob = content.blobs[0]
        for changes in ({'slots': (None,)}, {'blobs': (None,)}, {'snapshot_id': []},
                        {'original_sha256': b'x'}, {'original_bytes': 1.5}, {'template_sha256': None},
                        {'slots': (replace(slot, ordinal=True),)}, {'slots': (replace(slot, byte_offset=1.5),)},
                        {'slots': (replace(slot, json_pointer='\ud800'),)},
                        {'blobs': (replace(blob, literal_bytes=4096.0),)}):
            with self.subTest(fields=tuple(changes)):
                self.fails(replace(content, **changes))

    def test_legal_surrogate_pair_is_preserved_as_original_escapes(self):
        raw = b'{"act_text":"' + b'x' * 4094 + b'\\ud83d\\ude00"}'
        self.prepared(raw)

    def test_oversized_record_and_multibyte_input_remain_unmodified(self):
        raw = b' ' * (33554432 + 1)
        result = prepare_observation(raw)
        self.assertIsInstance(result, UnresolvedObservation)
        self.assertIs(result.original, raw)
        self.assertEqual(result.code, 'storage_budget_exceeded')
        text = '{"unknown":"' + '文' * (33554432 // 3) + '"}'
        result = prepare_observation(text)
        self.assertIs(result.original, text)
        self.assertEqual(result.code, 'storage_budget_exceeded')

    def test_exact_maximum_record_is_accepted_without_truncation(self):
        prefix, suffix = b'{"act_text":"', b'"}'
        maximum = self.manifest['policy']['maximum_record_bytes']
        raw = prefix + b'x'*(maximum-len(prefix)-len(suffix)) + suffix
        content = self.prepared(raw)
        self.assertEqual(content.original_bytes, maximum)
        self.assertEqual(len(content.slots), 1)
        self.assertEqual(content.blobs[0].literal_bytes, maximum-len(prefix)-len(suffix)+2)

    def test_depth_and_value_budget_boundaries(self):
        raw = b'{"x":' + b'[' * 63 + b'0' + b']' * 63 + b'}'
        self.prepared(raw)
        result = prepare_observation(b'{"x":' + b'[' * 64 + b'0' + b']' * 64 + b'}')
        self.assertEqual(result.code, 'storage_budget_exceeded')
        self.prepared(b'{"x":[' + b'0,' * 999997 + b'0]}')
        raw = b'{"x":[' + b'0,' * 999998 + b'0]}'
        result = prepare_observation(raw)
        self.assertEqual(result.code, 'storage_budget_exceeded')

    def test_manifest_slot_and_pointer_budgets_reject_without_large_bodies(self):
        content = self.prepared(self.originals['at-threshold'])
        self.fails(replace(content, slots=content.slots*8193), 'storage_budget_exceeded')
        self.fails(replace(content, slots=(replace(content.slots[0], json_pointer='/'+'x'*2048),)), 'storage_budget_exceeded')
        slots = tuple(TextSlot(i, i*5, '/'+'文'*682, content.slots[0].blob_sha256) for i in range(8192))
        template = b'null,'*8192
        oversized = replace(content, template=template, template_sha256=sha(template), slots=slots)
        self.fails(oversized, 'storage_budget_exceeded')

    def test_invalid_public_api_inputs_are_rejected(self):
        for value in (None, {}, [], 1, bytearray(b'{}')):
            with self.subTest(value=value), self.assertRaises(ValueError):
                prepare_observation(value)
        with self.assertRaises(ValueError):
            reconstruct_observation({})

    def test_randomized_legal_unicode_roundtrips_without_semantic_reencoding(self):
        rng = random.Random(94731)
        alphabet = ['é', '😀', '文', '\\', '"', '\n', '\r', '\t', '/', 'a']
        for index in range(30):
            text = ''.join(rng.choice(alphabet) for _ in range(4500))
            data = {'documents': [{'pages': [{'text': text, 'page': index}]}],
                    'unknown': {'a/b~c': [index, None, {'valid': True}]}}
            raw = json.dumps(data, ensure_ascii=bool(index % 2), indent=index % 3).encode()
            with self.subTest(case=index):
                self.prepared(raw)


if __name__ == '__main__':
    unittest.main()
