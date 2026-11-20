CREATE TABLE public.dentro_iaia_member_route_observation (
 root_id varchar(96) NOT NULL,
 window_start date NOT NULL,
 roster_run char(64) NOT NULL CHECK (roster_run ~ '^[0-9a-f]{64}$'),
 roster_attempt smallint NOT NULL CHECK (roster_attempt BETWEEN 1 AND 2),
 source_key varchar(120) NOT NULL CHECK (source_key ~ '^[a-z0-9][a-z0-9_.-]*$'),
 roster_receipt char(64) NOT NULL CHECK (roster_receipt ~ '^[0-9a-f]{64}$'),
 snapshot jsonb NOT NULL CHECK ((
   jsonb_typeof(snapshot)='object' AND octet_length(snapshot::text)<=262144
   AND snapshot->'version'='1'::jsonb
   AND jsonb_typeof(snapshot->'protocol')='string'
   AND jsonb_typeof(snapshot->'publisher_url')='string'
   AND jsonb_typeof(snapshot->'evidence')='object'
   AND jsonb_typeof(snapshot->'routes')='array'
   AND NOT jsonb_path_exists(snapshot->'routes', '$[*] ? (
     @.type() != "object" || !exists(@.institution_id) || @.institution_id.type() != "string"
     || !exists(@.selector)
   )')
   AND (snapshot->>'state'='verified'
        OR (snapshot->>'state'='unavailable' AND snapshot->'routes'='[]'::jsonb))
 ) IS TRUE),
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (root_id, window_start, roster_run, roster_attempt, source_key),
 FOREIGN KEY (roster_run, root_id, window_start, roster_attempt)
 REFERENCES public.dentro_iaia_date_range_checkpoint (run_id, root_id, publication_day, attempt)
)
