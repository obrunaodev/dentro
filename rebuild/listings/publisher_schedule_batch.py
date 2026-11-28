"""Enroll recent exact publisher qualifications without changing existing schedules."""

import argparse
from datetime import date, datetime, timezone
import json

from rebuild.listings import range_amm_mt, range_ciga, range_directory_edition, range_dom_es, range_sigpub
from rebuild.listings import range_ba_imap
from rebuild.listings import range_municipal_referral, range_sp_doe, source_sp_doe
from rebuild.listings.daily_store import EnrollmentWindow


READERS = {
    'municipal-edition': (range_municipal_referral.QUALIFICATION, range_municipal_referral.enroll),
    'official-edition': (range_directory_edition.QUALIFICATION, range_directory_edition.enroll),
    'amm-mt': ('amm_mt_entity_and_dated_original', range_amm_mt.enroll),
    'ba-imap': (range_ba_imap.QUALIFICATION, range_ba_imap.enroll),
    'ciga': ('ciga_entity_and_dated_original', range_ciga.enroll),
    'dom-es': ('dated_municipal_edition_and_original', range_dom_es.enroll),
    'sigpub': ('sigpub_entity_and_dated_article', range_sigpub.enroll),
    'sp-doe': (source_sp_doe.QUALIFICATION, range_sp_doe.enroll),
}


def _candidates(connection, verification, due, limit, after):
    national = verification == range_directory_edition.QUALIFICATION
    levels = ['state', 'federal'] if national else ['municipal']
    dedicated = range_directory_edition.dedicated_bindings(connection) if national else []
    return connection.execute("""
        WITH latest AS (
            SELECT DISTINCT ON (scope,route_key)
                scope,url,evidence,observed_on,recorded_at,evidence_sha256
            FROM public.dentro_iaia_official_source_history
            WHERE kind='diario'
            ORDER BY scope,route_key,observed_on DESC,recorded_at DESC,evidence_sha256 DESC
        ), urls AS (
            SELECT DISTINCT ON (scope,url) scope,url,evidence,observed_on FROM latest
            ORDER BY scope,url,observed_on DESC,recorded_at DESC,evidence_sha256 DESC
        )
        SELECT h.scope,h.url FROM urls h
        WHERE (h.scope,h.url)>(%s,%s) AND split_part(h.scope,':',1)=ANY(%s)
          AND NOT (h.scope || '|' || h.url = ANY(%s))
          AND h.evidence->>'verification'=%s
          AND (h.evidence->>'verification'<>%s OR h.evidence#>>'{daily_reader,state}'='ready')
          AND h.observed_on BETWEEN %s::date - 30 AND %s::date
          AND NOT EXISTS (SELECT 1 FROM public.dentro_iaia_source_recheck_schedule s
                          WHERE s.target#>>'{root,scope}'=h.scope AND s.target->>'url'=h.url)
        ORDER BY h.scope,h.url LIMIT %s""", (*after, levels, dedicated, verification, range_municipal_referral.QUALIFICATION, due, due, limit)).fetchall()


def enroll_batch(connection, publisher, due, limit, lookback, *, after=('', ''), window=None):
    """Enroll a bounded registry page while retaining paused and active schedules."""
    if (publisher not in READERS or type(due) is not date or type(limit) is not int or not 1 <= limit <= 16
            or type(lookback) is not int or not 1 <= lookback <= 31):
        raise ValueError('Select a publisher, 1–16 routes and a 1–31 day lookback')
    verification, enroll = READERS[publisher]
    result = []
    for scope, url in _candidates(connection, verification, due, limit, after):
        keys = enroll(connection, scope, due, lookback, only_url=url, window=window)
        if len(keys) != 1:
            raise ValueError(f'Publisher qualification changed during enrollment for {scope} {url}')
        result.append({'scope': scope, 'url': url, 'schedule_key': keys[0]})
    return result


def enroll_inventory(connection, publisher, due, lookback, window):
    """Visit each eligible route once, resuming after committed rows on a retry."""
    if not isinstance(window, EnrollmentWindow):
        raise ValueError('Bulk enrollment requires an explicit stagger window')
    count, after = 0, ('', '')
    while page := enroll_batch(connection, publisher, due, 16, lookback, after=after, window=window):
        count += len(page)
        after = (page[-1]['scope'], page[-1]['url'])
    return count


def main():
    """Enroll a bounded manual batch or stagger all ready routes from one publisher."""
    from rebuild.institutions.sync import connect

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('publisher', choices=READERS)
    parser.add_argument('--due', type=date.fromisoformat, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--limit', type=int)
    mode.add_argument('--stagger-seconds', type=int, help='Enroll all missing routes across this window')
    parser.add_argument('--lookback', type=int, default=1)
    args = parser.parse_args()
    with connect() as connection:
        if args.stagger_seconds is None:
            result = enroll_batch(connection, args.publisher, args.due, args.limit, args.lookback)
        else:
            window = EnrollmentWindow(datetime.now(timezone.utc), args.stagger_seconds)
            result = {'publisher': args.publisher,
                      'enrolled': enroll_inventory(connection, args.publisher, args.due, args.lookback, window)}
        print(json.dumps(result))


if __name__ == '__main__':
    main()
