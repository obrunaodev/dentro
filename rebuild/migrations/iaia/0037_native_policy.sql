CREATE TABLE public.dentro_iaia_native_policy (
 revision bigint PRIMARY KEY CHECK (revision BETWEEN 1 AND 9007199254740991),
 rule_version integer NOT NULL CHECK (rule_version=1),
 reason varchar(500) NOT NULL CHECK (length(reason)>0),
 activated_at timestamptz NOT NULL DEFAULT clock_timestamp()
)
