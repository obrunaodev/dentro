CREATE TABLE public.dentro_iaia_dossier_inventory_scan (
 contest_id uuid,
 generation bigint,
 observation bigint CHECK (observation > 0),
 resolution_attempt smallint NOT NULL,
 proof_digest char(64) NOT NULL CHECK (proof_digest ~ '^[a-f0-9]{64}$'),
 state text NOT NULL DEFAULT 'inventorying' CHECK (state IN ('inventorying','complete','partial')),
 frontier jsonb NOT NULL CHECK (jsonb_typeof(frontier) = 'array'),
 lease uuid,
 leased_until timestamptz,
 next_attempt timestamptz NOT NULL DEFAULT clock_timestamp(),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 finished_at timestamptz,
 CHECK ((lease IS NULL) = (leased_until IS NULL)),
 CHECK ((state = 'inventorying') = (finished_at IS NULL)),
 PRIMARY KEY (contest_id,generation,observation),
 FOREIGN KEY (contest_id,generation,resolution_attempt)
   REFERENCES public.dentro_iaia_dossier_event_resolution(contest_id,generation,attempt)
)
