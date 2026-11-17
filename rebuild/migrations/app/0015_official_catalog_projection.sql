CREATE TABLE public.dentro_app_official_catalog_projection (
 contest_id uuid NOT NULL,
 act_id uuid NOT NULL,
 offering_id uuid NOT NULL UNIQUE,
 reference_revision bigint NOT NULL,
 withdrawal_revision bigint,
 synchronized_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (contest_id, offering_id),
 FOREIGN KEY (contest_id, reference_revision) REFERENCES public.dentro_app_official_catalog_revision(contest_id, revision),
 FOREIGN KEY (contest_id, withdrawal_revision) REFERENCES public.dentro_app_official_catalog_revision(contest_id, revision),
 CHECK (withdrawal_revision IS NULL OR withdrawal_revision <> reference_revision)
)
