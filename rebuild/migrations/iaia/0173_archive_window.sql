CREATE TABLE public.dentro_iaia_archive_window (
    schedule_key char(64) NOT NULL REFERENCES public.dentro_iaia_source_recheck_schedule(schedule_key),
    revision char(64) NOT NULL,
    first_day date NOT NULL,
    last_day date NOT NULL CHECK (last_day BETWEEN first_day AND first_day + 30),
    attempt smallint NOT NULL CHECK (attempt BETWEEN 1 AND 2),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    state text NOT NULL CHECK (state IN ('running','held','ready','complete')),
    evidence_sha256 char(64) CHECK (evidence_sha256 ~ '^[a-f0-9]{64}$'),
    reason varchar(240),
    PRIMARY KEY (schedule_key, revision, first_day, last_day, attempt)
)
