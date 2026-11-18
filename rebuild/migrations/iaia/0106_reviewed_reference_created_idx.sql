CREATE INDEX dentro_iaia_reviewed_reference_created_idx
 ON public.dentro_iaia_offering(created_at,association_id) WHERE regime_proof_id IS NULL;
