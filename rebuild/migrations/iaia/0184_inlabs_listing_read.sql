CREATE TABLE public.dentro_iaia_inlabs_listing_read (
 publication_day date PRIMARY KEY,
 receipt_digest char(64) NOT NULL CHECK (receipt_digest ~ '^[a-f0-9]{64}$'),
 state text NOT NULL CHECK (state IN ('read','unresolved')),
 candidates integer NOT NULL DEFAULT 0 CHECK (candidates >= 0),
 reason text,
 read_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK ((state='unresolved')=(reason IS NOT NULL))
)
