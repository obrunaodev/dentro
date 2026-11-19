CREATE TABLE public.dentro_iaia_dossier_evidence_generation (
 contest_id uuid REFERENCES public.dentro_iaia_dossier_queue(contest_id),
 generation bigint CHECK (generation > 0),
 act_revision bigint,
 candidate_id char(64) REFERENCES public.dentro_iaia_daily_edition_intake(candidate_id),
 edition_digest char(64) CHECK (edition_digest ~ '^[a-f0-9]{64}$'),
 PRIMARY KEY (contest_id,generation),
 FOREIGN KEY (contest_id,act_revision) REFERENCES public.dentro_iaia_official_act_snapshot(contest_id,revision),
 CHECK (act_revision IS NOT NULL OR candidate_id IS NOT NULL),
 CHECK ((candidate_id IS NULL)=(edition_digest IS NULL))
)
