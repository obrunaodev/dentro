# Requeue the 9 act-only contests whose live act pages drifted (approved_act_body_changed or a timeout),
# so release-20261207b resolves them from their retained originals (dossier-d02.md, 2026-12-07).
# Same reset as dossier_queue._RESET plus the generation record of _SAVE_GENERATION, in one transaction.
set -euo pipefail
IDS="'18bd6842-4a03-404a-80a2-356f2223047d','25a07e22-2285-4ec4-ac60-63f9246c0fe7','3639d512-e8af-454e-aa6e-b4544a711aff','52944886-1d34-4bad-b817-d007353b35a9','71ed7c63-5557-44d8-a7c9-d5e7b1106d06','8ff002f8-edd5-4039-b4ef-59e4a38c021e','cc861f65-022c-45c6-b484-bd3ed3e2ac75','de38408a-326f-4a36-a09f-baac1581f709','e504c0ac-1f1a-4861-810c-95d0508b32fe'"
W="contest_id in ($IDS) and state='partial' and lease is null"
DB="docker exec -i -u postgres dentro-rebuild-b11-autopreview-live-iaia-db-1 psql -d dentro_iaia -v ON_ERROR_STOP=1 -At"
umask 077
OUT=~/dentro-requeue/dossier-retained-act-$(date -u +%Y%m%dT%H%M%S).jsonl
$DB -c "select json_build_object('queue', row_to_json(q), 'generations', (select json_agg(row_to_json(g) order by g.generation) from dentro_iaia_dossier_evidence_generation g where g.contest_id=q.contest_id)) from dentro_iaia_dossier_queue q where $W order by contest_id" < /dev/null > "$OUT"
echo "backup $OUT lines=$(wc -l < "$OUT")"
[ "$(wc -l < "$OUT")" = 9 ] || { echo 'expected 9 rows'; exit 1; }
[ "${1:-}" = apply ] || { echo 'backup only; pass apply to requeue'; exit 0; }
$DB <<SQL
begin;
with changed as (update dentro_iaia_dossier_queue q set generation=q.generation+1, attempts=0,
    next_attempt=clock_timestamp(), lease=null, leased_until=null, state='pending', issue=null, attempt_report=null
  where $W returning contest_id,generation,act_revision,candidate_id,edition_digest)
insert into dentro_iaia_dossier_evidence_generation (contest_id,generation,act_revision,candidate_id,edition_digest)
select contest_id,generation,act_revision,candidate_id,edition_digest from changed;
do \$\$ begin
  if (select count(*) from dentro_iaia_dossier_queue where contest_id in ($IDS) and state='pending' and attempts=0) <> 9
  then raise exception 'expected 9 requeued rows'; end if;
end \$\$;
commit;
SQL
echo requeued
