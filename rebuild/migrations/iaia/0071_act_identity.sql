CREATE TABLE public.dentro_iaia_act_identity (
 review_proof_id char(64) PRIMARY KEY REFERENCES public.dentro_iaia_act_scope(proof_id),
 act_id uuid NOT NULL,
 canonical_proof_id char(64) NOT NULL,
 authority_key char(64) NOT NULL CHECK (authority_key ~ '^[0-9a-f]{64}$'),
 observation jsonb NOT NULL CHECK (jsonb_typeof(observation)='object' AND octet_length(observation::text)<=16384),
 observation_digest char(64) NOT NULL CHECK (observation_digest ~ '^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE (review_proof_id,act_id),
 UNIQUE (authority_key,canonical_proof_id,review_proof_id),
 FOREIGN KEY (canonical_proof_id,act_id) REFERENCES public.dentro_iaia_act_identity(review_proof_id,act_id)
)
