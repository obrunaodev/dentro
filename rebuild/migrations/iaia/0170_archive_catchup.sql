CREATE TABLE public.dentro_iaia_archive_catchup (
    schedule_key char(64) NOT NULL REFERENCES public.dentro_iaia_source_recheck_schedule(schedule_key),
    revision char(64) NOT NULL,
    publication_day date NOT NULL,
    attempt smallint NOT NULL CHECK (attempt BETWEEN 0 AND 2),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    outcome text NOT NULL CHECK (outcome IN ('running','checked','no_edition','no_publications','empty_unconfirmed','partial','blocked','failed')),
    terminal boolean NOT NULL DEFAULT false,
    run_id char(64),
    receipt_digest char(64),
    reason varchar(240),
    PRIMARY KEY (schedule_key,revision,publication_day,attempt)
)
