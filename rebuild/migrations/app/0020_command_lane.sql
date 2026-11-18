CREATE TABLE public.dentro_app_command_lane (
 stream text PRIMARY KEY CHECK (stream = 'vps-commands'),
 allocated bigint NOT NULL CHECK (allocated BETWEEN 0 AND 9007199254740991)
)
