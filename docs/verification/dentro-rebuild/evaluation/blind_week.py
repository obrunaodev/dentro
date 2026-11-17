"""Offline comparison of a sealed acquisition with the frozen A1 publication key."""

from collections import Counter, defaultdict
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
KEYS = HERE.parent / "answer-key"
sys.path.insert(0, str(KEYS))
from a1_score import KEY, read_json, score, validate_frozen


def json_lines(path):
    """Read retained rows in their original order; line numbers identify observations."""
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def publication_days(publications, key_dir, days):
    """Assign each expected act once, retaining alternative official publication dates."""
    sources, assigned = {}, {}
    for act in publications:
        source = act["source"]
        name = source["file"]
        if name not in sources:
            sources[name] = read_json(key_dir / name)
        group, index = source["pointer"].strip("/").split("/")
        record = sources[name][group][int(index)]
        primary = record.get("publication_date")
        dates = {v["publication_date"] for v in record.get("origins", []) if "publication_date" in v}
        if primary:
            dates.add(primary)
        within = sorted(dates.intersection(days))
        if not within:
            raise ValueError(f'No frozen in-window publication date for {act["id"]}')
        assigned[act["id"]] = (primary if primary in within else within[0], within)
    return assigned


def source_evidence(candidate):
    """Offer only public evidence actually emitted by the blind reader to the oracle."""
    item = {"evidence_url": candidate["official_url"]}
    if candidate.get("evidence_locator"):
        item["evidence_locator"] = candidate["evidence_locator"]
    return item


def translated_items(line, row, overrides):
    """One page can prove multiple distinct acts only through separate saved passages."""
    original = source_evidence(row)
    if not overrides:
        return [original]
    if len(overrides) > 1:
        anchors = {v.get("passage") for v in overrides}
        if row.get("candidate_kind") != "page_locator" or None in anchors or len(anchors) != len(overrides):
            raise ValueError("Multiple mappings require distinct page passages")
    items = []
    for override in overrides:
        if override["original"] != original or override["evidence_sha256"] != row["evidence_sha256"]:
            raise ValueError(f"Translation no longer identifies acquisition line {line}")
        if override.get("passage") and not any(override["passage"] in s for s in row.get("matching_passages", [])):
            raise ValueError(f"Mapped passage absent from candidate line {line}")
        items.append(override["submitted"])
    return items


def match_alias(aliases, item, row, dates):
    """Compare identity within the observation's jurisdiction and official dates."""
    matches = {act["id"]: act for act, alias in aliases if not alias["locator_required"]
               or item.get("evidence_locator") == alias["locator"]}
    if len(matches) > 1:
        return "ambiguous", None
    if not matches:
        return ("locator_unresolved" if aliases else "unmapped"), None
    identity, act = next(iter(matches.items()))
    if row["lane"].replace("_", "-") != act["geography"] or row["publication_date"] not in dates[identity][1]:
        return "wrong_day_or_scope", None
    return "found", identity


def compare_candidates(publications, dates, candidates, equivalents):
    """Map saved public evidence; a shared edition or a similar title is insufficient."""
    by_url = defaultdict(list)
    for act in publications:
        for alias in act["identifiers"]:
            by_url[alias["url"]].append((act, alias))
    submission, ledger = [], []
    for line, row in enumerate(candidates, 1):
        for item in translated_items(line, row, equivalents.get(line, [])):
            status, matched = match_alias(by_url[item["evidence_url"]], item, row, dates)
            # The frozen scorer has no lane/date inputs; quarantine conflicting observations.
            if status != "wrong_day_or_scope":
                submission.append(item)
            ledger.append({"candidate_line": line, "source_id": row["source_id"],
                           "publication_id": row["publication_id"], "publication_date": row["publication_date"],
                           "lane": row["lane"], "evidence_sha256": row["evidence_sha256"],
                           "submitted": item, "status": status, "frozen_id": matched})
    if set(equivalents) - set(range(1, len(candidates) + 1)):
        raise ValueError("Translation refers to a nonexistent acquisition line")
    return submission, ledger


def daily_matrix(days, lanes, publications, dates, ledger, coverage):
    """Count each act once and keep route-level reading separate from territorial coverage."""
    expected = defaultdict(set)
    for act in publications:
        expected[act["geography"].replace("-", "_"), dates[act["id"]][0]].add(act["id"])
    found = {r["frozen_id"] for r in ledger if r["status"] == "found"}
    matrix = []
    for day in days:
        for lane in lanes:
            ids = expected[lane, day]
            sources = [r for r in coverage if (r["publication_date"], r["lane"]) == (day, lane)]
            matrix.append({"date": day, "lane": lane, "expected": sorted(ids),
                           "found": sorted(ids & found), "missed": sorted(ids - found),
                           "candidate_rows": len({r["candidate_line"] for r in ledger
                                                  if (r["publication_date"], r["lane"]) == (day, lane)}),
                           "coverage_rows": len(sources),
                           "source_status_counts": dict(Counter(r["status"] for r in sources)),
                           "complete_listings": sorted(r["source_id"] for r in sources
                                                       if r["listing_complete"]),
                           "territorial_coverage": "unproven"})
    return matrix


def check_coverage(days, lanes, rows):
    """Require a measured outcome per lane/day, including explicitly failed attempts."""
    expected = {(lane, day) for lane in lanes for day in days}
    observed = set()
    for row in rows:
        if type(row.get("listing_complete")) is not bool or not row.get("status"):
            raise ValueError("Coverage requires an explicit listing outcome")
        observed.add((row["lane"], row["publication_date"]))
    if observed != expected:
        raise ValueError(f"Coverage cells differ: {sorted(expected ^ observed)}")


def window(manifest):
    """Expand the signed local dates; the exclusive end is not an eighth reporting day."""
    limits = manifest["publication_window"]
    start = date.fromisoformat(limits["start_inclusive"][:10])
    end = date.fromisoformat(limits["end_exclusive"][:10])
    return [(start + timedelta(days=i)).isoformat() for i in range((end - start).days)]


def acquisition_hashes(directory):
    """Bind the evaluation to every saved file, including the acquisition manifest."""
    hashes = {}
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"External evidence link not allowed: {path}")
        if path.is_file():
            digest = sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            hashes[path.relative_to(directory).as_posix()] = digest.hexdigest()
    required = {"freeze.json", "requests.jsonl", "coverage.jsonl", "candidates.jsonl"}
    if not required.issubset(hashes):
        raise ValueError(f"Incomplete acquisition: {sorted(required - hashes.keys())}")
    return hashes


def request_cost(rows):
    """Account for retry bodies and redirects without treating HTTP success as relevance."""
    statuses = Counter()
    sources = defaultdict(lambda: {"requests": 0, "body_bytes": 0, "http_2xx_complete": 0})
    for row in rows:
        status, nbytes = row.get("status") or 0, row.get("bytes", 0)
        statuses[str(status) if status else "no_http_status"] += 1
        source = sources[row["source_id"]]
        source["requests"] += 1
        source["body_bytes"] += nbytes
        source["http_2xx_complete"] += int(200 <= status < 300 and not row.get("curl_exit"))
    return {"requests": len(rows), "status_counts": dict(sorted(statuses.items())),
            "body_bytes": sum(s["body_bytes"] for s in sources.values()),
            "by_source": dict(sorted(sources.items())),
            "unrelated_bytes": None, "unrelated_downloads": None}


def expected_receipts(publications, dates, ledger, requests):
    """Show which exact labelled URLs were requested, even if no act was identified."""
    hits = defaultdict(list)
    for row in ledger:
        if row["frozen_id"]:
            hits[row["frozen_id"]].append(row["candidate_line"])
    fetched = defaultdict(list)
    for line, row in enumerate(requests, 1):
        for url in {row.get("url"), row.get("final_url")} - {None}:
            fetched[url].append({"request_line": line, "status": row.get("status")})
    report = []
    for act in publications:
        identity = act["id"]
        aliases = sorted({a["url"] for a in act["identifiers"]})
        report.append({"id": identity, "lane": act["geography"], "date": dates[identity][0],
                       "frozen_source": act["source"], "matched_lines": hits[identity],
                       "status": "found" if hits[identity] else "missed",
                       "exact_alias_requests": {u: fetched[u] for u in aliases if u in fetched}})
    return report


def review_presence(expected, dates, candidates, exceptions):
    """Report evidenced acts the unchanged oracle cannot credit without a false locator."""
    by_id = {r["id"]: {**r, "reviewed_status": r["status"]} for r in expected}
    for v in exceptions:
        identity, line = v["frozen_id"], v["candidate_line"]
        if identity not in by_id or by_id[identity]["reviewed_status"] != "missed":
            raise ValueError("Unrecognized or already credited review exception")
        if type(line) is not int or not 1 <= line <= len(candidates):
            raise ValueError("Review exception does not identify a saved candidate")
        row = candidates[line - 1]
        evidence = [row.get("excerpt", ""), *row.get("matching_passages", [])]
        if (v["evidence_sha256"] != row["evidence_sha256"] or
                row["lane"].replace("_", "-") != by_id[identity]["lane"] or
                row["publication_date"] not in dates[identity][1] or
                not v["passage"] or not any(v["passage"] in s for s in evidence)):
            raise ValueError("Evidence mismatch for review exception: " + identity)
        by_id[identity].update(reviewed_status="found_outside_oracle", review_line=line,
                               reason=v["basis"])
    return list(by_id.values())


def root_chains(roots, requests):
    """Trace request-parent edges per source without accepting a disconnected loop."""
    seeds = {root["id"]: root["url"] for root in roots}
    reachable = defaultdict(set)
    pending = list(enumerate(requests, 1))
    while pending:
        remain = []
        for line, row in pending:
            source = row["source_id"]
            is_seed = source in seeds and row["url"] == seeds[source] and not row.get("parent")
            if is_seed or row.get("parent") in reachable[source]:
                reachable[source].update(v for v in (row["url"], row.get("final_url")) if v)
            else:
                remain.append((line, row))
        if len(remain) == len(pending):
            break
        pending = remain
    return {"seed_count": len(seeds),
            "seed_requests": sorted(s for s, u in seeds.items() if u in reachable[s]),
            "unrooted_request_lines": [line for line, _ in pending]}


def evaluate(acquisition, evaluation):
    """Reproduce the scored submission without network access or production services."""
    seal = read_json(evaluation / "seal.json")
    if acquisition_hashes(acquisition) != seal["files"]:
        raise ValueError("Acquisition bytes changed after independent sealing")
    key = read_json(KEY)
    validate_frozen(key, KEY.parents[4])
    manifest = read_json(KEY.parents[4] / "docs/specs/dentro-rebuild/fixtures/a1-pilot-roots.json")
    days = window(manifest)
    lanes = sorted({p["geography"].replace("-", "_") for p in key["publications"]})
    dates = publication_days(key["publications"], KEYS, days)
    candidates = json_lines(acquisition / "candidates.jsonl")
    coverage = json_lines(acquisition / "coverage.jsonl")
    check_coverage(days, lanes, coverage)
    mapped = read_json(evaluation / "translations.json")
    equivalents = defaultdict(list)
    for v in mapped:
        equivalents[v["candidate_line"]].append(v)
    for row in [*candidates, *coverage]:
        if row["lane"] not in lanes or row["publication_date"] not in days:
            raise ValueError("Out-of-window or unrecognized lane in acquisition")
    items, ledger = compare_candidates(key["publications"], dates, candidates, equivalents)
    submission = {"schema_version": 1, "publications": items, "results": []}
    scored = score(key, submission)
    matrix = daily_matrix(days, lanes, key["publications"], dates, ledger, coverage)
    reported = {i for r in matrix for i in r["found"]}
    if reported != set(scored["publications"]["found"]):
        raise ValueError("Daily results disagree with the frozen A1 scorer")
    requests = json_lines(acquisition / "requests.jsonl")
    expected = expected_receipts(key["publications"], dates, ledger, requests)
    reviewed = review_presence(expected, dates, candidates, read_json(evaluation / "exceptions.json"))
    reviewed_ids = {r["id"] for r in reviewed if r["reviewed_status"] != "missed"}
    for cell in matrix:
        cell["reviewed_found"] = sorted(set(cell["expected"]) & reviewed_ids)
        cell["reviewed_missed"] = sorted(set(cell["expected"]) - reviewed_ids)
    return {"submission": submission, "mapping": ledger, "daily": matrix, "score": scored,
            "requests": request_cost(requests),
            "root_chains": root_chains(manifest["roots"], requests),
            "expected": reviewed}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("acquisition", type=Path)
    parser.add_argument("evaluation", type=Path)
    args = parser.parse_args()
    for filename, result in evaluate(args.acquisition, args.evaluation).items():
        (args.evaluation / f"{filename}.json").write_text(
            json.dumps(result, indent=2, ensure_ascii=False) + "\n")
