CREATE TABLE public.dentro_iaia_scope_activation (
 sequence bigint PRIMARY KEY CHECK (sequence>0),
 scope text NOT NULL UNIQUE CHECK (length(scope) BETWEEN 5 AND 64),
 outcome jsonb NOT NULL CHECK (jsonb_typeof(outcome)='object')
)
