CREATE TABLE public.dentro_app_transfer_lane (
 stream text PRIMARY KEY CHECK (stream = 'iaia-events'),
 cursor bigint NOT NULL CHECK (cursor >= 0), blocked_through bigint NOT NULL DEFAULT 0
)
