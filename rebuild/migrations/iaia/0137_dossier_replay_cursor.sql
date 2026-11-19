CREATE TABLE public.dentro_iaia_dossier_replay_cursor (
 kind text PRIMARY KEY CHECK (kind IN ('act','edition','legacy','prior')),
 after_key text NOT NULL
)
