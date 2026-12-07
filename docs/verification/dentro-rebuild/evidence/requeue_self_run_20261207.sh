# Requeue the 28 self-run contests that release-20261207a resolves (step 6 of dossier-self-run-events.md).
# Same reset as dossier_queue._RESET plus the generation record of _SAVE_GENERATION, in one transaction.
set -euo pipefail
IDS="'0223b450-9490-4f23-adac-7c43fb424113','048f304d-6e88-495b-8620-37729e8a6d0f','18b22223-6b59-4102-ac78-349fa012e53f','1c2c011f-a2c7-481d-af97-d5862d2deb08','23d97b45-77e4-4164-a43d-2277f59e8cf4','298e5ba2-808a-47d3-bd5b-dfc82fa96948','34d94e13-e2af-46af-ac9f-0b6ed48b41d1','3b0287f7-220c-46cd-b1f8-5f32f03545b6','3f5f6bc3-35b7-4e28-b4d1-206164023e2d','562682c4-6c33-4ef1-8056-7ad21c84ad2d','68068192-fb44-404e-9428-07f8a9018011','689dfd31-72a0-4433-b5d9-c7623d4643c6','6fe33668-0bab-4fa8-b575-9543fc5a8395','a2325674-3d9d-4c3d-8157-bd10af8c23c8','a2e40948-1afa-4efb-b2b7-fc7304237f8d','a73a8c62-842b-4900-b73c-79e9b5a5d9d6','aba1fa9f-95e5-428d-9697-815e480035af','af8112ea-d671-4d7c-be35-b777ce3615a0','b019186d-3c95-4139-9084-660af835de5c','b4c7a70e-678c-4350-b422-68a930365626','b70d9bf5-77d5-4586-81c2-632f0293824e','b82e79b0-d029-47df-a218-a9174056c27b','b93f94ae-b996-4645-816c-fbc1c1540076','c210f09c-b1d2-49eb-85c7-1c9a63eb23c7','d33e943a-a41e-4e9a-b6d2-2fe48b8cfade','e8e53708-a276-43ef-bf4c-56cc72bef235','fe29946c-7871-4a9a-8324-de7df53707e5','ffa5185b-d68e-4617-bc55-288baa3f49f9'"
W="contest_id in ($IDS) and state='partial' and lease is null"
DB="docker exec -i -u postgres dentro-rebuild-b11-autopreview-live-iaia-db-1 psql -d dentro_iaia -v ON_ERROR_STOP=1 -At"
umask 077
OUT=~/dentro-requeue/dossier-selfrun-$(date -u +%Y%m%dT%H%M%S).jsonl
$DB -c "select json_build_object('queue', row_to_json(q), 'generations', (select json_agg(row_to_json(g) order by g.generation) from dentro_iaia_dossier_evidence_generation g where g.contest_id=q.contest_id)) from dentro_iaia_dossier_queue q where $W order by contest_id" < /dev/null > "$OUT"
echo "backup $OUT lines=$(wc -l < "$OUT")"
[ "$(wc -l < "$OUT")" = 28 ] || { echo 'expected 28 rows'; exit 1; }
[ "${1:-}" = apply ] || { echo 'backup only; pass apply to requeue'; exit 0; }
$DB <<SQL
begin;
with changed as (update dentro_iaia_dossier_queue q set generation=q.generation+1, attempts=0,
    next_attempt=clock_timestamp(), lease=null, leased_until=null, state='pending', issue=null, attempt_report=null
  where $W returning contest_id,generation,act_revision,candidate_id,edition_digest)
insert into dentro_iaia_dossier_evidence_generation (contest_id,generation,act_revision,candidate_id,edition_digest)
select contest_id,generation,act_revision,candidate_id,edition_digest from changed;
do \$\$ begin
  if (select count(*) from dentro_iaia_dossier_queue where contest_id in ($IDS) and state='pending' and attempts=0) <> 28
  then raise exception 'expected 28 requeued rows'; end if;
end \$\$;
commit;
SQL
echo requeued
