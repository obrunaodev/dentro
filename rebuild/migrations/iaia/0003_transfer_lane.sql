CREATE TABLE public.dentro_iaia_transfer_lane (
 stream text PRIMARY KEY CHECK (stream = 'iaia-events'),
 allocated bigint NOT NULL CHECK (allocated >= 0)
)
