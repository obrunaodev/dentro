CREATE TABLE public.dentro_app_official_availability (
 contest_id uuid PRIMARY KEY,
 observed_on date NOT NULL,
 state text NOT NULL CHECK (state IN ('ongoing','withheld')),
 message_id uuid NOT NULL UNIQUE REFERENCES public.dentro_app_transfer_inbox(message_id) DEFERRABLE INITIALLY DEFERRED,
 observation jsonb NOT NULL CHECK (jsonb_typeof(observation)='object')
)
