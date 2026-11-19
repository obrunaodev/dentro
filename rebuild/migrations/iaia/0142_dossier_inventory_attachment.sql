CREATE TABLE public.dentro_iaia_dossier_inventory_attachment (
 contest_id uuid,
 generation bigint,
 observation bigint,
 tab text,
 page smallint,
 ordinal smallint CHECK (ordinal BETWEEN 1 AND 500),
 source_url text,
 listing jsonb NOT NULL CHECK (jsonb_typeof(listing) = 'object'),
 content_digest char(64) REFERENCES public.dentro_iaia_dossier_body(content_digest),
 result jsonb CHECK (jsonb_typeof(result) = 'object'),
 tries smallint NOT NULL DEFAULT 0 CHECK (tries BETWEEN 0 AND 3),
 next_attempt timestamptz NOT NULL DEFAULT clock_timestamp(),
 state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','acquired','gap')),
 CHECK ((state = 'acquired') = (content_digest IS NOT NULL)),
 CHECK (state = 'gap' OR source_url IS NOT NULL),
 PRIMARY KEY (contest_id,generation,observation,tab,page,ordinal),
 FOREIGN KEY (contest_id,generation,observation,tab,page)
   REFERENCES public.dentro_iaia_dossier_inventory_manifest(contest_id,generation,observation,tab,page)
)
