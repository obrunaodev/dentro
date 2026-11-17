CREATE TABLE public.dentro_iaia_opening_act (
 opening_proof_id char(64) PRIMARY KEY REFERENCES public.dentro_iaia_contest_opening(review_proof_id),
 act_id uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 FOREIGN KEY (opening_proof_id,act_id)
     REFERENCES public.dentro_iaia_act_identity(review_proof_id,act_id)
)
