"""Compare independently evidenced expectations with a frozen ingestion/API replay."""
import argparse
from datetime import datetime
import hashlib
import gzip
import json
from pathlib import Path

STAGES = ('unseen', 'source', 'discovery', 'documents', 'cpu_facts', 'authenticated_api')


def compare(expected, observed):
    """Report both omission and false-active errors without crediting unresolved cases."""
    if not isinstance(expected, dict) or not isinstance(observed, dict):
        raise ValueError('Coverage comparison requires manifest objects')
    if not {'as_of', 'cases', 'closed_world'} <= expected.keys() or not {'as_of', 'cases'} <= observed.keys():
        raise ValueError('Coverage manifest fields are missing')
    clock = datetime.fromisoformat(expected['as_of'])
    if clock.tzinfo is None or observed.get('as_of') != expected['as_of']:
        raise ValueError('Expected and observed results must share an aware frozen clock')
    if type(expected.get('closed_world')) is not bool:
        raise ValueError('Coverage scope must declare whether its case inventory is complete')
    temporal = {}
    if 'replay_mode' in observed:
        mode = observed['replay_mode']
        if mode not in ('historical_snapshot', 'retrospective_effective_date'):
            raise ValueError('Unknown coverage replay mode')
        if not isinstance(observed.get('knowledge_as_of'), str):
            raise ValueError('Coverage replay requires an aware knowledge time')
        knowledge = datetime.fromisoformat(observed['knowledge_as_of'])
        if (knowledge.tzinfo is None or knowledge < clock or mode == 'historical_snapshot' and knowledge != clock
                or observed.get('observations_backdated') is not False):
            raise ValueError('Coverage replay clocks or observation provenance are invalid')
        temporal = {'replay_mode': mode, 'knowledge_as_of': observed['knowledge_as_of'], 'observations_backdated': False}
    cases, results = expected['cases'], observed['cases']
    if not isinstance(cases, list) or not isinstance(results, list):
        raise ValueError('Coverage cases must be lists')
    index = {}
    for case in cases:
        if (not isinstance(case, dict) or not isinstance(case.get('id'), str) or case['id'] in index
                or case.get('disposition') not in ('active', 'excluded', 'unresolved')
                or not isinstance(case.get('evidence'), list) or not case['evidence']):
            raise ValueError('Invalid independently evidenced coverage case')
        index[case['id']] = case
    observations = {}
    for case in results:
        if (not isinstance(case, dict) or not isinstance(case.get('id'), str) or case['id'] in observations
                or type(case.get('active')) is not bool or case.get('last_successful_stage') not in STAGES):
            raise ValueError('Invalid or duplicated observed coverage case')
        observations[case['id']] = case
    missing, unexpected, mismatches, verified, unresolved, untested, missing_fields = [], [], [], [], [], [], []
    for key, case in index.items():
        actual = observations.get(key)
        if case['disposition'] == 'unresolved':
            unresolved.append(key)
            continue
        if actual is None or actual['last_successful_stage'] != 'authenticated_api':
            untested.append(key)
        should_be_active = case['disposition'] == 'active'
        if should_be_active and (actual is None or not actual['active']):
            missing.append(key)
        elif actual is not None and actual['active'] and not should_be_active:
            unexpected.append(key)
        elif actual is not None:
            required = case.get('required', {})
            absent = [field for field in required if field not in actual]
            if any(actual[field] != value for field, value in required.items() if field in actual):
                mismatches.append(key)
            elif absent:
                missing_fields.append({'id': key, 'fields': absent})
                if key not in untested:
                    untested.append(key)
            elif key not in untested:
                verified.append(key)
    outside = [key for key, case in observations.items() if key not in index and case['active']]
    if expected['closed_world']:
        unexpected.extend(outside)
        outside = []
    failed = bool(missing or unexpected or mismatches)
    return {'as_of': expected['as_of'], **temporal, 'gate': 'failed' if failed else 'incomplete' if unresolved or untested or outside else 'passed',
        'missing_expected': missing, 'unexpected_active': unexpected, 'field_mismatches': mismatches, 'missing_observation_fields': missing_fields,
        'outside_benchmark_scope': outside, 'verified_cases': verified, 'unresolved_cases': unresolved, 'not_verified_end_to_end': untested,
        'observations': results}


def verify_artifacts(expected, root):
    """Check retained artifact bytes independently of any current website response."""
    root = Path(root).resolve()
    for case in expected['cases']:
        for evidence in case['evidence']:
            path = (root / evidence['artifact']).resolve()
            if not path.is_relative_to(root) or hashlib.sha256(path.read_bytes()).hexdigest() != evidence['artifact_sha256']:
                raise ValueError('Coverage evidence artifact differs from the frozen manifest')
            if path.suffix == '.gz' and 'source_sha256' in evidence:
                raw = gzip.decompress(path.read_bytes())
                if hashlib.sha256(raw).hexdigest() != evidence['source_sha256']:
                    raise ValueError('Original official content differs from its captured checksum')


def main():
    """Print a comparison without modifying the application database or catalog."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('expected', type=Path)
    parser.add_argument('observed', type=Path)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    expected = json.loads(args.expected.read_text())
    verify_artifacts(expected, args.root)
    result = compare(expected, json.loads(args.observed.read_text()))
    print(json.dumps(result, indent=2))
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[result['gate']]


if __name__ == '__main__':
    raise SystemExit(main())
