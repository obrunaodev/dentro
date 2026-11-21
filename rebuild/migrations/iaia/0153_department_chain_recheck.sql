CREATE TABLE public.dentro_iaia_department_chain_recheck (
    contest_id uuid PRIMARY KEY,
    next_attempt timestamptz NOT NULL DEFAULT clock_timestamp(),
    checked_at timestamptz,
    outcome text NOT NULL DEFAULT 'pending'
        CHECK (outcome IN ('pending','verified','held')),
    issue text,
    amendment_count smallint CHECK (amendment_count BETWEEN 0 AND 18)
)
