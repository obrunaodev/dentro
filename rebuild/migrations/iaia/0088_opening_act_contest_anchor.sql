CREATE UNIQUE INDEX dentro_iaia_opening_act_contest_anchor
 ON public.dentro_iaia_act_identity ((observation#>>'{identity,contest_id}'))
 WHERE review_proof_id=canonical_proof_id AND observation#>>'{identity,kind}'='opening'
