CREATE TABLE public.dentro_iaia_vision_review_event (
 case_id char(64) NOT NULL CHECK (case_id ~ '^[0-9a-f]{64}$'),
 revision bigint NOT NULL CHECK (revision>=1),
 assessment_id char(64) NOT NULL REFERENCES public.dentro_iaia_vision_gap_assessment(assessment_id),
 lease_token uuid REFERENCES public.dentro_iaia_vision_dispatch_record(lease_token),
 event jsonb NOT NULL CHECK (jsonb_typeof(event)='object' AND octet_length(event::text)<=32768),
 event_digest char(64) NOT NULL CHECK (event_digest ~ '^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (case_id,revision)
)
