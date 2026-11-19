CREATE TABLE public.dentro_iaia_dossier_inventory_manifest (
 contest_id uuid,
 generation bigint,
 observation bigint,
 tab text,
 page smallint CHECK (page BETWEEN 1 AND 12),
 receipt jsonb NOT NULL CHECK (jsonb_typeof(receipt) = 'object'),
 observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (contest_id,generation,observation,tab,page),
 FOREIGN KEY (contest_id,generation,observation)
   REFERENCES public.dentro_iaia_dossier_inventory_scan(contest_id,generation,observation)
)
