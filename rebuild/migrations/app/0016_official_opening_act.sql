CREATE TABLE public.dentro_app_official_opening_act (
 act_id uuid PRIMARY KEY,
 contest_id uuid NOT NULL CHECK (contest_id <> act_id),
 UNIQUE (act_id, contest_id)
)
