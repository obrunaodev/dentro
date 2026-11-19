CREATE TABLE public.dentro_iaia_contest_dossier (
 candidate_id char(64) PRIMARY KEY REFERENCES public.dentro_iaia_daily_edition_intake(candidate_id),
 contest_id uuid NOT NULL,
 expected_digest char(64) NOT NULL,
 attempts integer NOT NULL DEFAULT 0,
 next_attempt timestamptz NOT NULL DEFAULT clock_timestamp(),
 lease uuid,
 state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','complete','partial')),
 issue text,
 report jsonb
)
