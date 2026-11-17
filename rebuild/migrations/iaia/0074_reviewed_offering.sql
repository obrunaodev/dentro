CREATE TABLE public.dentro_iaia_offering (
 association_id char(64) PRIMARY KEY CHECK (association_id ~ '^[0-9a-f]{64}$'),
 offering_id uuid NOT NULL,
 anchor_association_id char(64) NOT NULL,
 contest_id uuid NOT NULL,
 role_code smallint NOT NULL CHECK (role_code BETWEEN 1 AND 9999),
 opening_proof_id char(64) NOT NULL REFERENCES public.dentro_iaia_contest_opening(review_proof_id),
 role_proof_id char(64) NOT NULL REFERENCES public.dentro_iaia_act_scope(proof_id),
 regime_proof_id char(64) REFERENCES public.dentro_iaia_act_scope(proof_id),
 anchor_role_code smallint GENERATED ALWAYS AS (CASE WHEN association_id=anchor_association_id THEN role_code END) STORED,
 observation jsonb NOT NULL CHECK (jsonb_typeof(observation)='object' AND octet_length(observation::text)<=16384),
 observation_digest char(64) NOT NULL CHECK (observation_digest ~ '^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK (opening_proof_id<>role_proof_id AND regime_proof_id IS DISTINCT FROM opening_proof_id
     AND regime_proof_id IS DISTINCT FROM role_proof_id),
 UNIQUE (contest_id,anchor_role_code),
 UNIQUE (association_id,offering_id,contest_id,anchor_role_code),
 UNIQUE NULLS NOT DISTINCT (opening_proof_id,role_proof_id,regime_proof_id),
 FOREIGN KEY (anchor_association_id,offering_id,contest_id,role_code)
     REFERENCES public.dentro_iaia_offering(association_id,offering_id,contest_id,anchor_role_code)
)
