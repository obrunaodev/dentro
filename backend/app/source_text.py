"""Normalize extracted Unicode for PostgreSQL JSON while leaving original archives intact."""


def _normalized_string(value):
    output, nul, unpaired, pairs = [], 0, 0, 0
    index = 0
    while index < len(value):
        code = ord(value[index])
        if code == 0:
            output.append('\ufffd')
            nul += 1
        elif 0xD800 <= code <= 0xDBFF and index + 1 < len(value) and 0xDC00 <= ord(value[index + 1]) <= 0xDFFF:
            output.append(chr(0x10000 + ((code - 0xD800) << 10) + ord(value[index + 1]) - 0xDC00))
            pairs += 1
            index += 1
        elif 0xD800 <= code <= 0xDFFF:
            output.append('\ufffd')
            unpaired += 1
        else:
            output.append(value[index])
        index += 1
    return ''.join(output), (nul, unpaired, pairs)


def _warning(counts):
    return {'code': 'unicode_normalized', 'nul_replacements': counts[0],
            'unpaired_surrogate_replacements': counts[1], 'surrogate_pairs_decoded': counts[2]}


def _normalized_value(value):
    if isinstance(value, str):
        return _normalized_string(value)
    if not isinstance(value, (dict, list)):
        return value, (0, 0, 0)
    cleaned, totals = {} if isinstance(value, dict) else [], []
    entries = value.items() if isinstance(value, dict) else enumerate(value)
    for key, entry in entries:
        normalized, counts = _normalized_value(entry)
        totals.append(counts)
        if isinstance(value, dict):
            clean_key, key_counts = _normalized_string(key)
            if clean_key in cleaned:
                raise ValueError('Unicode normalization would collide source field names')
            cleaned[clean_key] = normalized
            totals.append(key_counts)
        else:
            cleaned.append(normalized)
    counts = tuple(sum(total[index] for total in totals) for index in range(3))
    if isinstance(cleaned, dict) and 'url' in cleaned and any(counts):
        cleaned['text_normalization'] = _warning(counts)
    return cleaned, counts


def normalize_source_result(result):
    """Replace invalid extracted code points and disclose every affected source/document."""
    if not isinstance(result, dict):
        raise ValueError('Source result must be a JSON object')
    cleaned, counts = _normalized_value(result)
    if any(counts):
        cleaned['text_normalization'] = _warning(counts)
    return cleaned
