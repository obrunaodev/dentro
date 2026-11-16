"""Evaluation-only A1.3 comparison; never an acquisition input or classifier."""
import argparse
import hashlib
import json
from pathlib import Path

KEY = Path(__file__).with_name('a1-scoring-20261109-15.json')


def read_json(path):
    """Read external JSON, rejecting duplicate object keys and non-JSON numbers."""
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f'duplicate JSON key: {key}')
            result[key] = value
        return result
    def constant(value):
        raise ValueError(f'non-JSON number: {value}')
    return json.loads(Path(path).read_text(), object_pairs_hook=pairs,
                      parse_constant=constant)


def validate_frozen(key, root):
    """Verify every inherited key, source seed and vocabulary before scoring."""
    for item in key['frozen_files']:
        if hashlib.sha256((root / item['path']).read_bytes()).hexdigest() != item['sha256']:
            raise ValueError(f'frozen file changed: {item["path"]}')
    if len(key['publications']) != key['denominators']['publication_presence']:
        raise ValueError('publication denominator differs')


def exact(left, right):
    """Compare JSON with type sensitivity, including nested booleans and integers."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(exact(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(exact(a, b) for a, b in zip(left, right))
    return left == right


def score_cases(key, rows):
    """Report each frozen decision field independently; missing is always a failure."""
    expected = {case['id']: case for case in key['cases']}
    actual = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'case_id', 'outcome'}:
            raise ValueError('case result requires case_id and outcome')
        if not isinstance(row['case_id'], str) or not isinstance(row['outcome'], dict):
            raise ValueError('case_id must be string; outcome must be object')
        if row['case_id'] in actual:
            raise ValueError(f'duplicate case: {row["case_id"]}')
        actual[row['case_id']] = row['outcome']
    decisions = []
    for case_id, case in sorted(expected.items()):
        for field, value in sorted(case['expected'].items()):
            supplied = actual.get(case_id, {})
            status = 'missing' if field not in supplied else 'pass' if exact(value, supplied[field]) else 'mismatch'
            decisions.append({'case_id': case_id, 'kind': case['kind'], 'field': field, 'status': status})
    return {'decisions': decisions, 'unmapped_cases': sorted(set(actual) - set(expected)),
            'unscored_fields': {k: sorted(set(v) - set(expected[k]['expected']))
                                for k, v in actual.items() if k in expected and set(v) - set(expected[k]['expected'])}}


def score_publications(key, rows):
    """Map public evidence identifiers without requiring private fixture IDs."""
    found = set()
    duplicates, unmapped, ambiguous = [], [], []
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or not isinstance(row.get('evidence_url'), str):
            raise ValueError('publication requires string evidence_url')
        if 'evidence_locator' in row and not isinstance(row['evidence_locator'], str):
            raise ValueError('evidence_locator must be string')
        matches = {p['id'] for p in key['publications'] for a in p['identifiers']
                   if row['evidence_url'] == a['url'] and
                   (not a['locator_required'] or row.get('evidence_locator') == a['locator'])}
        if len(matches) == 1:
            identity = matches.pop()
            if identity in found:
                duplicates.append(index)
            found.add(identity)
        elif len(matches) > 1 or ('evidence_locator' not in row and any(
                row['evidence_url'] == a['url'] for p in key['publications'] for a in p['identifiers'])):
            ambiguous.append(index)
        else:
            unmapped.append({'index': index, 'evidence_url': row['evidence_url'],
                             'evidence_locator': row.get('evidence_locator')})
    expected = {p['id'] for p in key['publications']}
    return {'found': sorted(found), 'missed': sorted(expected - found),
            'duplicate_observations': duplicates, 'ambiguous_observations': ambiguous,
            'unmapped_observations_needing_adjudication': unmapped}


def score(key, candidate):
    """Compare a validated evaluation submission against the bounded frozen key."""
    if not isinstance(candidate, dict) or set(candidate) != {'schema_version', 'publications', 'results'}:
        raise ValueError('submission requires schema_version, publications, results only')
    if type(candidate['schema_version']) is not int or candidate['schema_version'] != 1:
        raise ValueError('unsupported schema_version')
    if not isinstance(candidate['publications'], list) or not isinstance(candidate['results'], list):
        raise ValueError('publications and results must be lists')
    report = {'publications': score_publications(key, candidate['publications']),
              'controls': score_cases(key, candidate['results'])}
    report['all_decidable_pass'] = (not report['publications']['missed'] and
        not report['publications']['ambiguous_observations'] and
        all(d['status'] == 'pass' for d in report['controls']['decisions']))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('submission', type=Path)
    args = parser.parse_args()
    key = read_json(KEY)
    validate_frozen(key, KEY.parents[4])
    report = score(key, read_json(args.submission))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['all_decidable_pass'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
