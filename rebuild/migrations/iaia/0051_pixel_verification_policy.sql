CREATE TABLE public.dentro_iaia_pixel_verification_policy (
 revision bigint PRIMARY KEY CHECK (revision>0),
 rule_version integer NOT NULL CHECK (rule_version=1),
 reason varchar(500) NOT NULL CHECK (length(reason)>0),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
)
