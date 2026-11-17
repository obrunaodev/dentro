CREATE TABLE public.dentro_app_account (
 owner_id uuid PRIMARY KEY, login varchar(64) NOT NULL UNIQUE CHECK (login ~ '^[a-z][a-z0-9_.-]{2,63}$'),
 password_hash text NOT NULL, display_name varchar(100) NOT NULL,
 profile_text text NOT NULL DEFAULT '' CHECK (length(profile_text) <= 8000),
 preferences jsonb NOT NULL DEFAULT '{"scopes":[],"states":[],"careers":[]}' CHECK (jsonb_typeof(preferences) = 'object'),
 revision bigint NOT NULL DEFAULT 0 CHECK (revision >= 0),
 disabled_at timestamptz, created_at timestamptz NOT NULL DEFAULT clock_timestamp()
)
