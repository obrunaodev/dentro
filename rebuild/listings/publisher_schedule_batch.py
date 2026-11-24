"""Enroll a bounded batch of independently verified publisher routes."""

import argparse
from datetime import date
import json

from rebuild.listings import range_amm_mt, range_ciga, range_sigpub
from rebuild.listings.source_url_registry import current


READERS = {
    'amm-mt': ('amm_mt_entity_and_dated_original', range_amm_mt.enroll),
    'ciga': ('ciga_entity_and_dated_original', range_ciga.enroll),
    'sigpub': ('sigpub_entity_and_dated_article', range_sigpub.enroll),
}


def enroll_batch(connection, publisher, due, limit, lookback):
    """Use recent registry records and leave existing or paused schedules untouched."""
    if (publisher not in READERS or type(due) is not date or type(limit) is not int or not 1 <= limit <= 16
            or type(lookback) is not int or not 1 <= lookback <= 31):
        raise ValueError('Select a publisher, 1–16 routes and a 1–31 day lookback')
    verification, enroll = READERS[publisher]
    candidates = connection.execute("""
        WITH latest AS (
            SELECT DISTINCT ON (scope,kind,route_key) scope,kind,url,evidence,observed_on
            FROM public.dentro_iaia_official_source_history
            WHERE kind='diario'
            ORDER BY scope,kind,route_key,observed_on DESC,recorded_at DESC,evidence_sha256 DESC
        )
        SELECT DISTINCT h.scope,h.url FROM latest h
        WHERE split_part(h.scope,':',1)='municipal' AND h.evidence->>'verification'=%s
          AND h.observed_on BETWEEN %s::date - 30 AND %s::date
          AND NOT EXISTS (SELECT 1 FROM public.dentro_iaia_source_recheck_schedule s
                          WHERE s.target#>>'{root,scope}'=h.scope AND s.target->>'url'=h.url)
        ORDER BY h.scope,h.url LIMIT %s""", (verification, due, due, limit)).fetchall()
    result = []
    for scope, url in candidates:
        if any(kind == 'diario' and live_url == url and proof.get('verification') == verification
               for kind, live_url, proof in current(connection, scope)):
            keys = enroll(connection, scope, due, lookback, only_url=url)
            result.extend({'scope': scope, 'url': url, 'schedule_key': key} for key in keys)
    return result


def main():
    """Enroll a small publisher wave on the configured scheduler database."""
    from rebuild.listings.runner import connect

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('publisher', choices=READERS)
    parser.add_argument('--due', type=date.fromisoformat, required=True)
    parser.add_argument('--limit', type=int, required=True)
    parser.add_argument('--lookback', type=int, default=1)
    args = parser.parse_args()
    with connect() as connection:
        print(json.dumps(enroll_batch(connection, args.publisher, args.due, args.limit, args.lookback)))


if __name__ == '__main__':
    main()
