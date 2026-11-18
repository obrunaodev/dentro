CREATE INDEX dentro_iaia_daily_edition_ready ON public.dentro_iaia_daily_edition_intake (next_attempt,candidate_id)
 WHERE state IN ('discovered','approved') AND conflict_at IS NULL
