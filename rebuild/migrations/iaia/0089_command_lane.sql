CREATE TABLE public.dentro_iaia_command_lane (
 stream text PRIMARY KEY CHECK (stream = 'vps-commands'),
 cursor bigint NOT NULL CHECK (cursor BETWEEN 0 AND 9007199254740991),
 blocked_through bigint NOT NULL DEFAULT 0 CHECK (blocked_through BETWEEN 0 AND 9007199254740991)
)
