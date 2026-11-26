CREATE TABLE public.dentro_iaia_original_cursor (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    after_sequence bigint NOT NULL DEFAULT 0 CHECK (after_sequence >= 0)
)
