CREATE TABLE public.dentro_iaia_contest_opening (
 review_proof_id char(64) PRIMARY KEY REFERENCES public.dentro_iaia_act_scope(proof_id),
 contest_id uuid NOT NULL,
 anchor_proof_id char(64) NOT NULL,
 opening_key char(64) NOT NULL CHECK (opening_key ~ '^[0-9a-f]{64}$'),
 anchor_key char(64) GENERATED ALWAYS AS (CASE WHEN review_proof_id=anchor_proof_id THEN opening_key END) STORED UNIQUE,
 observation jsonb NOT NULL CHECK (jsonb_typeof(observation)='object' AND octet_length(observation::text)<=16384),
 observation_digest char(64) NOT NULL CHECK (observation_digest ~ '^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE (review_proof_id,contest_id,anchor_key),
 FOREIGN KEY (anchor_proof_id,contest_id,opening_key)
     REFERENCES public.dentro_iaia_contest_opening(review_proof_id,contest_id,anchor_key)
)
