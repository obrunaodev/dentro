CREATE TABLE public.dentro_iaia_handoff_replacement_row (
 proof_id char(64) PRIMARY KEY CHECK (proof_id ~ '^[0-9a-f]{64}$'),
 opening_proof_id char(64) NOT NULL REFERENCES public.dentro_iaia_opening_act(opening_proof_id),
 referral_proof_id char(64) NOT NULL REFERENCES public.dentro_iaia_act_scope(proof_id),
 issuer_binding_id char(64) NOT NULL REFERENCES public.dentro_iaia_handoff_canonical_issuer(binding_id),
 amendment_act_id uuid NOT NULL REFERENCES public.dentro_iaia_handoff_amendment_act(act_id),
 offering_id uuid NOT NULL REFERENCES public.dentro_iaia_handoff_offering(offering_id),
 nomination jsonb NOT NULL CHECK (jsonb_typeof(nomination)='object' AND octet_length(nomination::text)<=12288),
 evidence jsonb NOT NULL CHECK (jsonb_typeof(evidence)='object' AND octet_length(evidence::text)<=32768),
 reviewer text NOT NULL CHECK (length(reviewer) BETWEEN 1 AND 120),
 reason text NOT NULL CHECK (length(reason) BETWEEN 1 AND 500),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
)
