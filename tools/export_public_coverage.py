"""Print a dated public Diário coverage snapshot inside the iaia discovery runtime."""

import gzip
import json
from collections import defaultdict
from datetime import timedelta
from zoneinfo import ZoneInfo

from rebuild.listings.national_registry_batch import scopes
from rebuild.listings.national_source_leads import INVENTORY


def _locations(inventory):
    with gzip.open(inventory, "rt", encoding="utf-8") as source:
        data = json.load(source)
    states = {row["ibge_id"]: (row["name"], row["uf"]) for row in data["states"]}
    cities = {row["ibge_id"]: (row["name"], row["uf"]) for row in data["municipalities"]}
    locations = {}
    for scope in scopes(inventory):
        level, _, state, city = scope.split(":")
        locations[scope] = cities[city] if level == "municipal" else (
            states[state] if level == "state" else ("Brasil", ""))
    return locations


def _clean(day, as_of, state, same_target, result):
    if not (same_target and state == "complete" and day and result
            and as_of.date() - timedelta(days=1) <= day <= as_of.date()):
        return False
    states = result.get("states", {})
    return bool(result.get("checkpoint_file") and result.get("run_id") and states
                # A verified no-edition or no-publications response has a dated checkpoint
                # and is counted as checked. A bare empty result proves only that the reader ran.
                and states.keys() == {"checked"}
                and all(type(n) is int and n > 0 for n in states.values())
                and sum(states.values()) == result.get("task_count")
                and result.get("retries_pending") == 0 and result.get("failed_retries") == 0)


def public_snapshot(as_of, locations, current_routes, enabled_schedules):
    """Expose territory and strongest current archive status without internal receipts or URLs."""
    if as_of.utcoffset() is None or not locations:
        raise ValueError("A timestamp with timezone and a populated scope inventory are required")
    as_of = as_of.astimezone(ZoneInfo("America/Sao_Paulo"))
    by_url = defaultdict(set)
    evidence = defaultdict(set)
    ranks = dict.fromkeys(locations, 0)
    for scope, url, run_id in current_routes:
        if scope in locations:
            by_url[url].add(scope)
            if run_id:
                evidence[scope, url].add(run_id)
            ranks[scope] = 1
    for root_scope, url, day, state, same_target, result in enabled_schedules:
        if not root_scope:
            continue
        exact = ":" in root_scope
        associated = by_url[url] & {root_scope} if exact else by_url[url]
        clean = _clean(day, as_of, state, same_target, result)
        for scope in associated:
            # Shared archive receipts establish a schedule, but cannot prove each issuer was checked.
            bound = exact or (len(associated) == 1 and clean
                              and result["run_id"] in evidence[scope, url])
            ranks[scope] = max(ranks[scope], 3 if clean and bound else 2)
    labels = ("missing", "registered", "enrolled", "checked")
    rows = [[scope, *location, labels[ranks[scope]]] for scope, location in sorted(locations.items())]
    return {"as_of": as_of.isoformat(timespec="seconds"), "rows": rows}


def export(connection, inventory=INVENTORY):
    """Read the current registry and enabled range schedules at a single PostgreSQL snapshot."""
    from rebuild.listings.shared_issuer_coverage import shared_observations

    locations = _locations(inventory)
    with connection.transaction():
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        as_of, = connection.execute("SELECT transaction_timestamp()").fetchone()
        routes = connection.execute("""
            SELECT scope, url, evidence->>'run_id' FROM (
                SELECT DISTINCT ON(scope,route_key) scope,url,evidence
                FROM public.dentro_iaia_official_source_history WHERE kind='diario'
                ORDER BY scope,route_key,observed_on DESC,recorded_at DESC,evidence_sha256 DESC
            ) AS current""").fetchall()
        scheduled = connection.execute("""
            SELECT s.target#>>'{root,scope}', s.target->>'url',
                o.observation_day, o.state, o.target=s.target, o.result
            FROM public.dentro_iaia_source_recheck_schedule s LEFT JOIN LATERAL (
                SELECT observation_day,state,target,result
                FROM public.dentro_iaia_source_recheck_observation
                WHERE schedule_key=s.schedule_key ORDER BY observation_day DESC LIMIT 1
            ) o ON true WHERE s.enabled AND s.kind='range'""").fetchall()
        scheduled.extend(shared_observations(connection, as_of.astimezone(ZoneInfo("America/Sao_Paulo")), locations))
    return public_snapshot(as_of, locations, routes, scheduled)


if __name__ == "__main__":
    from rebuild.institutions.sync import connect

    with connect() as connection:
        print(json.dumps(export(connection), ensure_ascii=False, separators=(",", ":")))
