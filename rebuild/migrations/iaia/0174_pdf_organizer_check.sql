CREATE TABLE public.dentro_iaia_pdf_organizer_check (
    contest_id uuid NOT NULL,
    revision bigint NOT NULL,
    token uuid NOT NULL,
    checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    next_check timestamptz NOT NULL,
    state text NOT NULL CHECK (state IN ('running','linked','held')),
    retry_host text CHECK (length(retry_host) BETWEEN 1 AND 253),
    retry_after timestamptz,
    CHECK ((retry_host IS NULL) = (retry_after IS NULL)),
    reason text CHECK (length(reason) BETWEEN 1 AND 240),
    PRIMARY KEY (contest_id,revision),
    FOREIGN KEY (contest_id,revision) REFERENCES public.dentro_iaia_official_act_snapshot(contest_id,revision)
)
