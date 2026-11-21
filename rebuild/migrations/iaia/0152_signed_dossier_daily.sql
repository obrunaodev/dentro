CREATE TABLE public.dentro_iaia_signed_dossier_daily (
 contest_id uuid NOT NULL,
 generation bigint NOT NULL,
 attempts smallint NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 4),
 next_attempt timestamptz NOT NULL DEFAULT clock_timestamp(),
 state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','extracting','complete','held')),
 issue text,
 PRIMARY KEY (contest_id,generation),
 FOREIGN KEY (contest_id,generation)
 REFERENCES public.dentro_iaia_dossier_evidence_generation(contest_id,generation)
)
